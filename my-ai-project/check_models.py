"""Check models.openrouter.json against OpenRouter's live model list.

    python check_models.py          # no API key needed

Prints any id that doesn't exist (fix those in models.openrouter.json) and
today's free models, which you can pin instead of openrouter/free.
"""
import json
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
live = json.load(urllib.request.urlopen("https://openrouter.ai/api/v1/models"))["data"]
ids = {m["id"] for m in live} | {"openrouter/free"}
mapping = {k: v for k, v in json.loads((HERE / "models.openrouter.json").read_text()).items() if not k.startswith("_")}

bad = [(alias, mid) for alias, mids in mapping.items() for mid in mids if mid not in ids]
for alias, mid in bad:
    close = sorted(i for i in ids if mid.split("/")[0] in i and mid.split("/")[-1].split("-")[0] in i)[:5]
    print(f"MISSING  {alias:17} {mid}   similar: {', '.join(close) or '-'}")
if not bad:
    print("All model ids in models.openrouter.json exist.")

print("\nFree models today (append to a list to pin one):")
for m in sorted(live, key=lambda m: -int(m.get("context_length") or 0)):
    if m["id"].endswith(":free"):
        print(f"  {m['id']:60} {int(m.get('context_length') or 0):>9,} tokens")
