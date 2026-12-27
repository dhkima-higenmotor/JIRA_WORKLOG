# -*- coding: utf-8 -*-
import sys, io, json, re, html as H
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, r"D:/github/JIRA_WORKLOG")
from atlassian_client import AtlassianClient

SCRATCH = r"C:/Users/dhkima/AppData/Local/hermes/cache/scratch"
c = AtlassianClient()
site = c.site
V2 = f"{site}/wiki/api/v2"

def cell_text(cell):
    t = re.sub(r"<br\s*/?>", " ", cell)
    t = re.sub(r"</p>", " ", t)
    t = re.sub(r"<[^>]+>", "", t)
    return H.unescape(t).strip()

# ---------- A) roster ----------
html_src = open(f"{SCRATCH}/wr_roster_clean.html", encoding="utf-8").read()
heads = [(m.start(), m.end(), cell_text(m.group(1))) for m in re.finditer(r"<h[1-6][^>]*>(.*?)</h[1-6]>", html_src, flags=re.S)]
anchor = None
for s, e, txt in heads:
    if "기구1팀 구성원" in txt and "참고" not in txt:
        anchor = (s, e, txt); break
print("heading anchor:", anchor[2] if anchor else None)
nxt = min([s for s, _, _ in heads if s > anchor[1]], default=len(html_src))
window = html_src[anchor[1]:nxt]
tm = re.search(r"<table[^>]*>.*?</table>", window, flags=re.S)
table = tm.group(0)
rows = re.findall(r"<tr[^>]*>(.*?)</tr>", table, flags=re.S)
print("roster rows:", len(rows))
members, raw_rows = [], []
seen_ids = set()
for r in rows:
    cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, flags=re.S)
    row_out = []
    for cell in cells:
        ids = re.findall(r'ri:account-id="([^"]+)"', cell)
        row_out.append({"text": cell_text(cell), "ids": ids})
        for i in ids:
            seen_ids.add(i)
    raw_rows.append(row_out)
for row_out in raw_rows:
    print("ROW:", json.dumps(row_out, ensure_ascii=False))

# resolve accountIds -> display names (v1 user endpoint alive)
name_of = {}
for aid in sorted(seen_ids):
    try:
        u = c._request("GET", c.confluence_base + "user", params={"accountId": aid}, allow_404=True)
        if u:
            name_of[aid] = u.get("displayName") or u.get("publicName") or ""
            print(f"user {aid}: {name_of[aid]!r}")
        else:
            print(f"user {aid}: None")
    except Exception as e:
        print(f"user {aid} FAIL: {str(e)[:120]}")
json.dump({"raw_rows": raw_rows, "name_of": name_of}, open(f"{SCRATCH}/wr_roster_resolved.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# ---------- B) seed live storage ----------
d = c._request("GET", f"{V2}/blogposts/1871118349", params={"body-format": "storage"})
b = d.get("body") or {}
st = b.get("storage")
val = st.get("value") if isinstance(st, dict) else (st if isinstance(st, str) else "")
print("seed title:", d.get("title"), "| storage value len:", len(val or ""))
open(f"{SCRATCH}/wr_seed_live_storage.html", "w", encoding="utf-8").write(val or "")
print("webui link:", (d.get("_links") or {}).get("webui"))

# header time pair check
times = re.findall(r'<time[^>]*datetime="([^"]+)"', val or "")
print("header times found:", times[:6])

# extract plan rows (columns 4-6 of each task row), grouped by preceding group row title
trs = re.findall(r"<tr[^>]*>(.*?)</tr>", val or "", flags=re.S)
cur_group = None
plan_rows = []
for tr in trs:
    tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)
    ths = re.findall(r"<th[^>]*>(.*?)</th>", tr, flags=re.S)
    if ths:
        continue  # header rows
    if not tds:
        continue
    first_plain = cell_text(tds[0])
    is_group_row = ("<strong>" in tds[0] or "<strong>" in (tds[0])) and len(tds) == 6
    if is_group_row and first_plain.startswith("["):
        cur_group = first_plain
        continue
    if len(tds) == 6 and ("<ul>" in tr or "<li" in tr):
        def lis(td):
            items = re.findall(r"<li[^>]*>(.*?)</li>", td, flags=re.S)
            return [cell_text(x) for x in items] if items else ([cell_text(td)] if cell_text(td) else [])
        plan_rows.append({
            "group": cur_group,
            "items": lis(tds[3]),
            "status": lis(tds[4]),
            "owner": lis(tds[5]),
        })
print("plan rows extracted:", len(plan_rows))
for pr in plan_rows:
    print(json.dumps(pr, ensure_ascii=False))
json.dump(plan_rows, open(f"{SCRATCH}/wr_seed_plan_rows.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# ---------- C) mech space id via v2 ----------
try:
    sp = c._request("GET", f"{V2}/spaces", params={"keys": "mech"})
    res = (sp or {}).get("results") or []
    print("v2 spaces results:", [(r.get("id"), r.get("key")) for r in res])
except Exception as e:
    print("v2 spaces FAIL:", str(e)[:160])
