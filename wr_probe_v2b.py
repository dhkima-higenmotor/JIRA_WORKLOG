# -*- coding: utf-8 -*-
import sys, io, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, r"D:/github/JIRA_WORKLOG")
from atlassian_client import AtlassianClient

SCRATCH = r"C:/Users/dhkima/AppData/Local/hermes/cache/scratch"
c = AtlassianClient()
site = c.site

def probe(method, url, params=None, body=None, label="", save=None):
    try:
        d = c._request(method, url, params=params, json_body=body)
        if isinstance(d, dict):
            print(f"[{label}] OK keys={list(d.keys())[:20]}")
            if save:
                open(save, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False, indent=1))
            return d
        print(f"[{label}] OK non-dict: {str(d)[:150]}")
        return d
    except Exception as e:
        print(f"[{label}] FAIL: {str(e)[:200]}")
        return None

SID, PID = "1871118349", "115409169"
V2 = f"{site}/wiki/api/v2"

# --- seed blog post via v2 pages ---
d = probe("GET", f"{V2}/pages/{SID}", label="v2 seed plain", save=f"{SCRATCH}/wr_seed_v2.json")
if d:
    b = d.get("body")
    print("   body type:", type(b).__name__, "keys/len:", (list(b.keys()) if isinstance(b, dict) else len(b or "")))
for fmt in ("storage", "view", "markdown"):
    d = probe("GET", f"{V2}/pages/{SID}", params={"body-format": fmt}, label=f"v2 seed fmt={fmt}")
    if d and d.get("body"):
        open(f"{SCRATCH}/wr_seed_body_v2_{fmt}.txt", "w", encoding="utf-8").write(
            d["body"] if isinstance(d["body"], str) else json.dumps(d["body"], ensure_ascii=False))
        print(f"   saved fmt={fmt} len={len(d['body'] if isinstance(d['body'], str) else str(d['body']))}")

# --- roster page via v2 pages ---
d = probe("GET", f"{V2}/pages/{PID}", params={"body-format": "storage"}, label="v2 roster storage")
if d and d.get("body"):
    txt = d["body"] if isinstance(d["body"], str) else json.dumps(d["body"], ensure_ascii=False)
    open(f"{SCRATCH}/wr_roster_body_v2.txt", "w", encoding="utf-8").write(txt)
    print(f"   saved roster len={len(txt)}")

# --- SAFE write-path probes (empty body -> validation 400 if exists, 410 if removed) ---
probe("POST", f"{site}/wiki/rest/api/content", body={}, label="v1 POST content {} (safe)")
probe("POST", f"{V2}/pages", body={}, label="v2 POST pages {} (safe)")
