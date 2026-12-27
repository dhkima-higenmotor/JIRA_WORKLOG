# -*- coding: utf-8 -*-
import sys, io, json, re, html as H
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, r"D:/github/JIRA_WORKLOG")
from atlassian_client import AtlassianClient

SCRATCH = r"C:/Users/dhkima/AppData/Local/hermes/cache/scratch"
c = AtlassianClient()

def find_value(o):
    if isinstance(o, str) and "<table" in o:
        return o
    if isinstance(o, dict):
        for v in o.values():
            r = find_value(v)
            if r: return r
    if isinstance(o, list):
        for v in o:
            r = find_value(v)
            if r: return r
    return None

d = json.loads(open(f"{SCRATCH}/wr_roster_body_v2.txt", encoding="utf-8").read())
html_src = find_value(d)
print("unwrapped html len:", len(html_src))
open(f"{SCRATCH}/wr_roster_clean.html", "w", encoding="utf-8").write(html_src)

heads = [(m.start(), m.end(), re.sub(r"<[^>]+>", "", m.group(1)).strip())
         for m in re.finditer(r"<h[1-6][^>]*>(.*?)</h[1-6]>", html_src, flags=re.S)]
anchor = None
for s, e, txt in heads:
    if "기구1팀 구성원" in txt and "참고" not in txt:
        anchor = (s, e); break
nxt = min([s for s, _, _ in heads if s > anchor[1]], default=len(html_src))
table = re.search(r"<table[^>]*>.*?</table>", html_src[anchor[1]:nxt], flags=re.S).group(0)

def cell_text(cell):
    t = re.sub(r"<br\s*/?>", " ", cell)
    t = re.sub(r"<[^>]+>", "", t)
    return H.unescape(t).strip()

rows = re.findall(r"<tr[^>]*>(.*?)</tr>", table, flags=re.S)
members = []
for r in rows[1:]:  # skip header row
    cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, flags=re.S)
    if len(cells) < 6: continue
    ids = re.findall(r'ri:account-id="([^"]+)"', r)
    email_m = re.search(r"mailto:([^\"'<]+)", cells[5])
    members.append({
        "sabeon": cell_text(cells[0]),
        "name_text": cell_text(cells[1]),
        "title": cell_text(cells[2]),
        "role": cell_text(cells[3]),
        "account_ids": ids,
        "email": email_m.group(1) if email_m else "",
        "projects": cell_text(cells[8]) if len(cells) > 8 else "",
    })
print(json.dumps(members, ensure_ascii=False, indent=1))

# resolve names via v1 user endpoint (alive)
for m in members:
    if not m["account_ids"]:
        print(f"NO accountId for sabeon {m['sabeon']} name_text={m['name_text']!r}")
        continue
    aid = m["account_ids"][0]
    try:
        u = c._request("GET", c.confluence_base + "user", params={"accountId": aid}, allow_404=True)
        if u:
            m["display_name"] = u.get("displayName") or ""
            m["public_name"] = u.get("publicName") or ""
            print(f"{aid} -> displayName={m['display_name']!r} publicName={m['public_name']!r}")
        else:
            print(f"{aid} -> None")
    except Exception as e:
        print(f"{aid} FAIL: {str(e)[:120]}")
json.dump(members, open(f"{SCRATCH}/wr_members.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
