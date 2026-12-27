# -*- coding: utf-8 -*-
import sys, io, json, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, r"D:/github/JIRA_WORKLOG")
from atlassian_client import AtlassianClient

SCRATCH = r"C:/Users/dhkima/AppData/Local/hermes/cache/scratch"
c = AtlassianClient()
site = c.site
V2 = f"{site}/wiki/api/v2"

def load_body_maybe_json(path):
    raw = open(path, encoding="utf-8").read()
    try:
        d = json.loads(raw)
        if isinstance(d, dict):
            for k in ("value", "storage", "body", "raw"):
                if k in d and isinstance(d[k], str):
                    return d[k]
            return json.dumps(d, ensure_ascii=False)
        return raw
    except Exception:
        return raw

# ---------- 1) roster html recovery ----------
html = load_body_maybe_json(f"{SCRATCH}/wr_roster_body_v2.txt")
print("roster html len:", len(html), "| has <table>:", "<table" in html)
open(f"{SCRATCH}/wr_roster_clean.html", "w", encoding="utf-8").write(html)

tables = re.findall(r"<table[^>]*>.*?</table>", html, flags=re.S)
print("tables:", len(tables))
target = None
for i, t in enumerate(tables):
    plain = re.sub(r"<[^>]+>", " ", t)
    if "구성원" in plain:
        target = t
        print(f"use table[{i}]")
        break
if target is None:
    print("NO 구성원 table found; headings:", re.findall(r"<h[123][^>]*>(.*?)</h[123]>", html)[:10])
else:
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", target, flags=re.S)
    print("rows:", len(rows))
    roster = []
    for r in rows:
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, flags=re.S)
        out = []
        for cell in cells:
            ids = re.findall(r'ri:account-id="([^"]+)"', cell)
            text = re.sub(r"<[^>]+>", "", cell).strip()
            out.append({"text": text, "ids": ids})
        roster.append(out)
        print("ROW:", json.dumps(out, ensure_ascii=False))
    json.dump(roster, open(f"{SCRATCH}/wr_roster_rows.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# ---------- 2) seed blogpost via v2 (body-format probe) ----------
for fmt in ("storage", "view", "markdown", None):
    params = {"body-format": fmt} if fmt else None
    try:
        d = c._request("GET", f"{V2}/blogposts/1871118349", params=params)
        b = d.get("body")
        bt = type(b).__name__
        blen = len(b) if isinstance(b, str) else (len(json.dumps(b, ensure_ascii=False)) if b else 0)
        print(f"[seed fmt={fmt}] OK body type={bt} len={blen} links={list((d.get('_links') or {}).keys())}")
        if isinstance(b, str) and b.strip():
            open(f"{SCRATCH}/wr_seed_live.txt", "w", encoding="utf-8").write(b)
            print("   saved wr_seed_live.txt")
            break
        elif isinstance(b, dict):
            print("   body keys:", list(b.keys()))
            json.dump(d, open(f"{SCRATCH}/wr_seed_v2_full.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception as e:
        print(f"[seed fmt={fmt}] FAIL: {str(e)[:160]}")

# ---------- 3) v1 collection GET alive? ----------
try:
    r = c._request("GET", c.confluence_base + "content",
                   params={"type": "blogpost", "spaceKey": "mech",
                           "title": "20261228 기구1팀 주간업무보고", "limit": 5})
    res = (r or {}).get("results") or []
    print("[v1 collection GET] OK results:", len(res))
except Exception as e:
    print("[v1 collection GET] FAIL:", str(e)[:160])

# ---------- 4) v1 user endpoint alive? (probe with a bogus id first) ----------
try:
    u = c._request("GET", c.confluence_base + "user", params={"accountId": "00000000-0000-0000-0000-000000000000"}, allow_404=True)
    print("[v1 user GET] OK (bogus id):", str(u)[:120])
except Exception as e:
    print("[v1 user GET] FAIL:", str(e)[:160])
