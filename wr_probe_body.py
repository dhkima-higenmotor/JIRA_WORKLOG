# -*- coding: utf-8 -*-
import sys, io, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, r"D:/github/JIRA_WORKLOG")
from atlassian_client import AtlassianClient

SCRATCH = r"C:/Users/dhkima/AppData/Local/hermes/cache/scratch"
c = AtlassianClient()
base = c.confluence_base
print("base:", base)

def try_item_get(pid, label):
    variants = [
        "version,space,ancestors",
        "body.storage",
        "body.storage,version",
        "version,space,ancestors,body.storage",
    ]
    for exp in variants:
        try:
            d = c._request("GET", base + f"content/{pid}", params={"expand": exp}, allow_404=True)
            if d:
                print(f"[{label}] OK item-get expand='{exp}' title={d.get('title')!r}")
                return d
        except Exception as e:
            print(f"[{label}] FAIL item-get expand='{exp}': {str(e)[:160]}")
    return None

def try_search_expand(cql, want_id, label):
    try:
        res = c.confluence_search(cql, limit=20, expand="body.storage")
        for r in res or []:
            ct = r.get("content", {})
            if str(ct.get("id")) == str(want_id):
                has = bool(((ct.get("body") or {}).get("storage") or {}).get("value"))
                print(f"[{label}] search-expand hit id={ct.get('id')} title={ct.get('title')!r} body={has}")
                return ct
        print(f"[{label}] search found {len(res or [])} results but no id={want_id}")
    except Exception as e:
        print(f"[{label}] search FAIL: {str(e)[:200]}")
    return None

targets = [
    ("115409169", 'type=page AND space="mech" AND title="기구1팀"', "roster"),
    ("1871118349", 'type=blogpost AND space="mech" AND title="20261221 기구1팀 주간업무보고"', "seed"),
]
for pid, cql, label in targets:
    d = try_item_get(pid, label)
    route = "item-get"
    if not d:
        d = try_search_expand(cql, pid, label)
        route = "search-expand"
    if d:
        body = ((d.get("body") or {}).get("storage") or {}).get("value") or ""
        out = f"{SCRATCH}/wr_{label}_body.html"
        open(out, "w", encoding="utf-8").write(body)
        print(f"[{label}] SAVED via {route}: {out} len={len(body)}")
    else:
        print(f"[{label}] ALL ROUTES FAILED")
