"""Tools: functions the model may ask the harness to run.

How tool calling works (the heart of any agent):

  1. We send the model a list of tool definitions (name, description, JSON
     schema of the arguments) next to the messages.
  2. Instead of answering, the model may reply with tool_calls:
     "call web_search with {"query": "..."}".
  3. The harness runs the function and appends a {"role": "tool"} message
     with the result.
  4. We call the model again; it now sees the result. Repeat until it
     answers in plain text (engine.py caps the number of rounds).

Each chat picks a tool LEVEL, so you decide how much the model may do:

  off       no tools: a plain chat (cheapest, no surprises)
  research  web_search, fetch_url, list_files, read_file      (reads only)
  sandbox   research + write_file, run_python, run_pytest     (inside the workspace)

The workspace is one folder (Desktop\\harness by default). File tools can't
leave it. Code runs with the workspace as its working folder, a time limit,
and WITHOUT your API keys in its environment.

Be clear on what "sandbox" means here: it's a working folder, not a locked
box. Python code the model writes can still open any file your Windows user
can. That's fine for code review and tests you watch; for code you don't
trust, the next step is running it inside Windows Sandbox or a container
(see ARCHITECTURE.md).
"""
from __future__ import annotations

import ipaddress
import json
import re
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

LEVELS = ("auto", "off", "research", "sandbox")
RUN_TOOLS = ("run_python", "run_pytest")
# In "auto" the model picks its own tools. Searching, reading and writing files in
# the workspace are always offered. Running code is offered only when your own
# message asks for it, so a web page the model just read can't talk it into
# running something you never asked for.
_RUN_ASK = re.compile(r"\b(run|runs|running|execute|exec|test|tests|testing|pytest|benchmark|try it)\b", re.I)


def wants_to_run(text: str) -> bool:
    """True when the user's message asks for code to be run or tested."""
    return bool(_RUN_ASK.search(text or ""))


AUTO_GUIDANCE = (
    "Tools: you decide when to use them; the user does not pick them. "
    "Use web_search (then fetch_url to read a page) whenever the answer depends on current or "
    "changing facts: news, prices, versions, releases, docs, schedules, anything after your "
    "training data, or anything you are not sure of. Cite the URLs you used. "
    "Answer from your own knowledge, without tools, when that is enough. "
    "The workspace folder is for files the user asks you to create, review or test."
)
MAX_READ_CHARS = 20_000      # a big file or page would eat the context window (and money)
MAX_OUTPUT_CHARS = 8_000     # program output sent back to the model
RUN_TIMEOUT_S = 60
USER_AGENT = "ai-lab-harness/0.2 (personal research tool)"


def _schema(name: str, description: str, props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props, "required": required}}}


def _s(description: str) -> dict[str, str]:
    return {"type": "string", "description": description}


# ---------------------------------------------------------------------------
# Web search providers. Both have free tiers; the key decides which is used.
# ---------------------------------------------------------------------------
def search_tavily(query: str, n: int, key: str) -> list[dict[str, str]]:
    """Tavily: built for AI agents, free plan of 1,000 searches a month."""
    body = json.dumps({"query": query, "max_results": n, "search_depth": "basic"}).encode()
    req = urllib.request.Request("https://api.tavily.com/search", data=body, method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("content", "")}
            for x in data.get("results", [])]


def search_brave(query: str, n: int, key: str) -> list[dict[str, str]]:
    """Brave Search API: its own index, about $5 of free credit a month."""
    url = "https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode({"q": query, "count": n})
    req = urllib.request.Request(url, headers={"X-Subscription-Token": key, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("description", "")}
            for x in data.get("web", {}).get("results", [])]


class SearchMeter:
    """Counts web searches per month in LAB_HOME/search_usage.json, so you
    stay inside the search provider's free plan.

    Tavily's plan gives a fixed number of credits a month (a basic search
    costs 1). Past that, pay-as-you-go kicks in up to the spending cap you set
    in Tavily's dashboard, and at the cap Tavily refuses. Both limits end in
    the same plain message instead of an error.

    hard_stop=True (LAB_SEARCH_HARD_STOP=1) makes the harness itself stop at
    the plan credits, for a month where you want $0 of overage."""

    def __init__(self, path: Path | None, monthly_limit: int, hard_stop: bool = False):
        self.path, self.limit, self.hard_stop = path, monthly_limit, hard_stop

    def _load(self) -> dict[str, int]:
        if self.path and self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except ValueError:
                pass
        return {}

    def used(self) -> int:
        return self._load().get(time.strftime("%Y-%m"), 0)

    def remaining(self) -> int:
        return max(0, self.limit - self.used())

    def add(self, credits: int = 1) -> None:
        if not self.path:
            return
        data = self._load()
        month = time.strftime("%Y-%m")
        data[month] = data.get(month, 0) + credits
        self.path.write_text(json.dumps(data), encoding="utf-8")


OUT_OF_CREDITS = ("Web search is paused: this month's search credits or spending cap are used up "
                  "({used} searches this month, plan {limit}). It resets on the 1st. Answer from what you "
                  "already know and say that you couldn't search.")


class _TextExtractor(HTMLParser):
    """Turns a web page into plain text: drops scripts, styles, menus and footers."""
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form"}
    BREAK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section", "article"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.skipping = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skipping += 1
        elif tag in self.BREAK:
            self.parts.append("\n")
        self._in_title = tag == "title"

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skipping:
            self.skipping -= 1
        self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skipping and data.strip():
            self.parts.append(data.strip() + " ")

    def text(self) -> str:
        lines = (" ".join(line.split()) for line in "".join(self.parts).splitlines())
        return "\n".join(line for line in lines if line)


def _public_host(host: str) -> bool:
    """True only for addresses on the public internet. Stops the model from
    poking at your router, your own laptop (127.0.0.1) or cloud metadata IPs."""
    try:
        return ipaddress.ip_address(host).is_global          # a literal IP address
    except ValueError:
        pass
    if host.lower() == "localhost" or host.lower().endswith((".local", ".localhost", ".internal")):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        # Behind a web proxy the proxy looks names up, not us; let it try.
        return bool(urllib.request.getproxies().get("https"))
    return all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


class _PublicOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """A public page must not be able to redirect us to a private address."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        host = urllib.parse.urlparse(newurl).hostname or ""
        if not _public_host(host):
            raise PermissionError("redirected to a private or local address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_PublicOnlyRedirects)


class Toolbox:
    def __init__(self, workspace: Path, search_keys: dict[str, str | None] | None = None,
                 meter: SearchMeter | None = None):
        self.root = Path(workspace).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        keys = search_keys or {}
        self.tavily_key, self.brave_key = keys.get("tavily"), keys.get("brave")
        self.meter = meter or SearchMeter(None, 1500)
        self._funcs: dict[str, Callable[..., str]] = {
            "web_search": self.web_search, "fetch_url": self.fetch_url,
            "list_files": self.list_files, "read_file": self.read_file,
            "write_file": self.write_file, "run_python": self.run_python, "run_pytest": self.run_pytest,
        }
        self.by_level = {
            "auto": ["web_search", "fetch_url", "list_files", "read_file",
                     "write_file", "run_python", "run_pytest"],
            "off": [],
            "research": ["web_search", "fetch_url", "list_files", "read_file"],
            "sandbox": ["web_search", "fetch_url", "list_files", "read_file",
                        "write_file", "run_python", "run_pytest"],
        }

    @property
    def search_provider(self) -> str | None:
        return "tavily" if self.tavily_key else "brave" if self.brave_key else None

    # ---- what the model is told ------------------------------------------------
    def allowed(self, level: str, user_text: str = "") -> list[str]:
        """Tool names on offer for this level and this user message."""
        names = self.by_level.get(level, [])
        if level == "auto" and not wants_to_run(user_text):
            names = [n for n in names if n not in RUN_TOOLS]
        return names

    def guidance(self, level: str) -> str | None:
        """Extra system text telling the model when to reach for tools."""
        return AUTO_GUIDANCE if level == "auto" else None

    def definitions(self, level: str = "research", user_text: str = "") -> list[dict[str, Any]] | None:
        all_defs = {
            "web_search": _schema("web_search",
                "Search the web. Returns titles, URLs and snippets. Use fetch_url to read a page in full. "
                "Cite the URLs you rely on in your answer.",
                {"query": _s("The search query."),
                 "max_results": {"type": "integer", "description": "1 to 8, default 5."}}, ["query"]),
            "fetch_url": _schema("fetch_url",
                f"Download a public web page and return its readable text (first {MAX_READ_CHARS} characters).",
                {"url": _s("Full http(s) URL.")}, ["url"]),
            "list_files": _schema("list_files",
                "List files and folders in the workspace folder, relative to its root.",
                {"path": _s("Folder inside the workspace; '.' for the root.")}, []),
            "read_file": _schema("read_file",
                f"Read a text file from the workspace (first {MAX_READ_CHARS} characters).",
                {"path": _s("File path inside the workspace.")}, ["path"]),
            "write_file": _schema("write_file",
                "Create or overwrite a text file in the workspace. Folders are created as needed.",
                {"path": _s("File path inside the workspace."), "content": _s("The full file content.")},
                ["path", "content"]),
            "run_python": _schema("run_python",
                f"Run a Python file from the workspace and return its output (time limit {RUN_TIMEOUT_S}s).",
                {"path": _s("Python file inside the workspace."),
                 "args": {"type": "array", "items": {"type": "string"}, "description": "Command-line arguments."}},
                ["path"]),
            "run_pytest": _schema("run_pytest",
                f"Run pytest on a folder or file in the workspace and return the report (time limit {RUN_TIMEOUT_S}s).",
                {"path": _s("Folder or test file inside the workspace; '.' for all.")}, []),
        }
        return [all_defs[n] for n in self.allowed(level, user_text)] or None

    # ---- running a call ----------------------------------------------------------
    def run(self, name: str, arguments: str, level: str = "sandbox", user_text: str = "") -> str:
        """Never raises: errors go back to the model as text so it can recover."""
        if name not in self.allowed(level, user_text):
            if level == "auto" and name in RUN_TOOLS:
                return ("Error: running code needs the user's go-ahead. Say what you would run "
                        "and ask them to reply 'run it'.")
            return f"Error: the tool {name!r} isn't available at the {level!r} level."
        try:
            args = json.loads(arguments or "{}")
            return self._funcs[name](**args)
        except Exception as e:
            return f"Error: {type(e).__name__}: {e}"

    # ---- web ------------------------------------------------------------------------
    def web_search(self, query: str, max_results: int = 5) -> str:
        n = max(1, min(int(max_results), 8))
        if not self.search_provider:
            return ("Error: web search isn't set up. Add TAVILY_API_KEY (free at tavily.com) "
                    "or BRAVE_API_KEY to your secrets.")
        if self.meter.hard_stop and self.meter.remaining() <= 0:
            return OUT_OF_CREDITS.format(used=self.meter.used(), limit=self.meter.limit)
        try:
            if self.tavily_key:
                results = search_tavily(query, n, self.tavily_key)   # basic depth: 1 credit
            else:
                results = search_brave(query, n, self.brave_key)
        except urllib.error.HTTPError as e:
            if e.code in (429, 432, 433):    # rate limit / plan limit / pay-as-you-go limit
                return OUT_OF_CREDITS.format(used=self.meter.used(), limit=self.meter.limit) + \
                    f" (The provider answered {e.code}.)"
            raise
        self.meter.add(1)
        if not results:
            return "No results."
        return "\n\n".join(f"[{i}] {r['title']}\n{r['url']}\n{r['snippet'][:500]}"
                           for i, r in enumerate(results, 1))

    def fetch_url(self, url: str) -> str:
        parts = urllib.parse.urlparse(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return "Error: only http(s) URLs."
        if not _public_host(parts.hostname):
            return "Error: that address is private or local; only public web pages can be fetched."
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with _opener.open(req, timeout=20) as r:
            kind = r.headers.get_content_type()
            raw = r.read(2_000_000)                   # cap at 2 MB
            charset = r.headers.get_content_charset() or "utf-8"
        text = raw.decode(charset, errors="replace")
        if kind == "text/html":
            p = _TextExtractor()
            p.feed(text)
            text = (f"Title: {p.title.strip()}\n\n" if p.title.strip() else "") + p.text()
        elif not kind.startswith("text/") and kind not in ("application/json", "application/xml"):
            return f"Error: {kind} isn't a text page."
        if len(text) > MAX_READ_CHARS:
            text = text[:MAX_READ_CHARS] + f"\n[... cut: page has {len(text)} characters]"
        return text

    # ---- files ------------------------------------------------------------------------
    def _inside(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise PermissionError("path is outside the workspace")
        return p

    def list_files(self, path: str = ".") -> str:
        folder = self._inside(path)
        rows = [f"{c.relative_to(self.root).as_posix()}{'/' if c.is_dir() else ''}"
                for c in sorted(folder.iterdir()) if c.name not in ("__pycache__", ".pytest_cache")][:200]
        return "\n".join(rows) or "(empty folder)"

    def read_file(self, path: str) -> str:
        text = self._inside(path).read_text(encoding="utf-8", errors="replace")
        if len(text) > MAX_READ_CHARS:
            return text[:MAX_READ_CHARS] + f"\n[... cut: file has {len(text)} characters]"
        return text

    def write_file(self, path: str, content: str) -> str:
        target = self._inside(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} characters to {target.relative_to(self.root).as_posix()}"

    # ---- running code -------------------------------------------------------------------
    def _clean_env(self) -> dict[str, str]:
        """The child process gets what Python needs to start, and none of your keys."""
        keep = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG",
                "COMSPEC", "PATHEXT", "LOCALAPPDATA", "APPDATA")
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        env["PYTHONIOENCODING"] = "utf-8"
        return env

    def _run(self, cmd: list[str]) -> str:
        try:
            p = subprocess.run(cmd, cwd=self.root, env=self._clean_env(), capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=RUN_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return f"Error: stopped after {RUN_TIMEOUT_S} seconds."
        out = (p.stdout + ("\n[stderr]\n" + p.stderr if p.stderr.strip() else "")).strip()
        if len(out) > MAX_OUTPUT_CHARS:                    # keep the end: that's where errors are
            out = f"[... first {len(out) - MAX_OUTPUT_CHARS} characters cut]\n" + out[-MAX_OUTPUT_CHARS:]
        return f"exit code {p.returncode}\n{out or '(no output)'}"

    def run_python(self, path: str, args: list[str] | None = None) -> str:
        script = self._inside(path)
        if script.suffix != ".py" or not script.is_file():
            return "Error: give a .py file that exists in the workspace."
        return self._run([sys.executable, str(script), *[str(a) for a in (args or [])]])

    def run_pytest(self, path: str = ".") -> str:
        target = self._inside(path)
        return self._run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(target)])
