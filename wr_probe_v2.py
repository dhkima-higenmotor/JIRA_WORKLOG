# -*- coding: utf-8 -*-
import sys, io, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
sys.path.insert(0, r"D:/github/JIRA_WORKLOG")
from atlassian_client import AtlassianClient

c = AtlassianClient()
site = c.site  # origin
print("site:", site)

def probe(method, url, params=None, body=None, label=""):
    try:
        d = c._request(method, url, params=params, json_body=body)
        if isinstance(d, dict):
            keys = list(d.keys())[:15]
            print(f"[{label}] OK keys={keys}")
            return d
        print(f"[{label}] OK non-dict: {str(d)[:200]}")
        return d
    except Exception as e:
        print(f"[{label}] FAIL: {str(e)[:180]}")
        return None

SID = "1871118349"
PID = "115409169"

# v2 pages API candidates (seed blog post)
probe("GET", f"{site}/wiki/rest/api/v2/pages/{SID}", label="v2 page plain")
probe("GET", f"{site}/wiki/rest/api/v2/pages/{SID}", params={"body-format": "storage"}, label="v2 page storage")
# roster page via v2
probe("GET", f"{site}/wiki/rest/api/v2/pages/{PID}", params={"body-format": "storage"}, label="v2 roster storage")
# search expand variants - dump raw keys of first result
for exp in ("body.storage", "body.view", "container,body.storage"):
    try:
        data = c._request("GET", c.confluence_base + "search",
                          params={"cql": f'type=blogpost AND title="{SID_TITLE}"' if False else 'type=blogpost AND title="20261221 기구1팀 주간업무보고"',
                                  "start": 0, "limit": 1, "expand": exp})
        res = (data or {}).get("results") or []
        if res:
            ct = res[0].get("content", {})
            print(f"[search expand={exp}] result keys={list(res[0].keys())} content.keys={list(ct.keys())}")
            b = ct.get("body")
            print(f"   body={'None' if b is None else list(b.keys())}")
        else:
            print(f"[search expand={exp}] no results")
    except Exception as e:
        print(f"[search expand={exp}] FAIL: {str(e)[:160]}")
