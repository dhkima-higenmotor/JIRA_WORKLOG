# -*- coding: utf-8 -*-
import sys, io, json, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, r"D:/github/JIRA_WORKLOG")
from atlassian_client import AtlassianClient

SCRATCH = r"C:/Users/dhkima/AppData/Local/hermes/cache/scratch"
c = AtlassianClient()
site = c.site

# ---------- 1) roster table parse ----------
body = open(f"{SCRATCH}/wr_roster_body_v2.txt", encoding="utf-8").read()
print("roster body len:", len(body))
tables = re.findall(r"<table[^>]*>.*?</table>", body, flags=re.S)
print("tables on page:", len(tables))
target = None
for i, t in enumerate(tables):
    plain = re.sub(r"<[^>]+>", " ", t)
    if "구성원" in plain or "기구1팀" in plain:
        print(f"table[{i}] mentions 구성원/기구1팀 (len {len(t)})")
        if target is None:
            target = t
if target is None:
    # fallback: search whole body context around '구성원'
    for m in re.finditer(r"구성원", body):
        print("context:", body[max(0,m.start()-150):m.start()+150].replace("\n"," ")[:300])
        break
else:
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", target, flags=re.S)
    print("rows:", len(rows))
    for r in rows:
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, flags=re.S)
        out = []
        for cell in cells:
            ids = re.findall(r'ri:account-id="([^"]+)"', cell)
            text = re.sub(r"<[^>]+>", "", cell).strip()
            out.append((text, ids))
        print("ROW:", out)

# ---------- 2) seed post metadata via search ----------
data = c._request("GET", c.confluence_base + "search",
                  params={"cql": 'type=blogpost AND title="20261221 기구1팀 주간업무보고"',
                          "start": 0, "limit": 5})
for r in (data or {}).get("results") or []:
    ct = r.get("content", {})
    if str(ct.get("id")) == "1871118349":
        print("seed meta: lastModified=", r.get("lastModified"), "friendly=", r.get("friendlyLastModified"))

# ---------- 3) v2 blogpost route probes (safe) ----------
def probe(method, url, params=None, body=None, label=""):
    try:
        d = c._request(method, url, params=params, json_body=body)
        print(f"[{label}] OK keys={list(d.keys())[:15] if isinstance(d, dict) else str(d)[:120]}")
        return d
    except Exception as e:
        print(f"[{label}] FAIL: {str(e)[:220]}")
        return None

V2 = f"{site}/wiki/api/v2"
probe("GET", f"{V2}/blogposts/1871118349", label="v2 GET blogpost by id")
probe("GET", f"{V2}/blogposts", params={"limit": 1}, label="v2 GET blogposts list")
probe("POST", f"{V2}/blogposts", body={}, label="v2 POST blogposts {} (safe)")
