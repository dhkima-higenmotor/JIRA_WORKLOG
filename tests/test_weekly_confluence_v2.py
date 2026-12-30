"""Offline unit tests for Confluence v1->v2 fallbacks in weekly.py and atlassian_client.py."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

from atlassian_client import AtlassianClient, AtlassianError, Credentials

_ROOT = Path(__file__).resolve().parent.parent


def _load_weekly():
    path = _ROOT / "weekly" / "weekly.py"
    spec = importlib.util.spec_from_file_location("_test_weekly_module", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _FakeResp:
    def __init__(self, status_code: int, payload=None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}: {self.text}")


_GONE_BODY = "com.atlassian.confluence.api.service.exceptions.pagesmodes.GoneException: This deprecated endpoint has been removed."


class _FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls: list[tuple[str, dict | None]] = []

    def get(self, url, params=None, timeout=30):
        self.calls.append((url, params))
        return self.handler(url, params)


class WeeklyV2FallbackTests(unittest.TestCase):
    def setUp(self):
        self.weekly = _load_weekly()
        self.weekly.CONFLUENCE_BASE = "https://example.atlassian.net/wiki/rest/api/"
        self.weekly.CONFLUENCE_V2_BASE = "https://example.atlassian.net/wiki/api/v2/"

    def test_fetch_spaces_v2_cursor_pagination(self):
        def handler(url, params):
            if url == "https://example.atlassian.net/wiki/rest/api/space":
                return _FakeResp(410, text=_GONE_BODY)
            if url == "https://example.atlassian.net/wiki/api/v2/spaces":
                self.assertEqual(params, {"type": "global", "limit": 100})
                return _FakeResp(
                    200,
                    {
                        "results": [{"id": "1", "key": "mech", "name": "기구1팀"}],
                        "_links": {"next": "/wiki/api/v2/spaces?cursor=abc"},
                    },
                )
            if url == "https://example.atlassian.net/wiki/api/v2/spaces?cursor=abc":
                self.assertIsNone(params)
                return _FakeResp(
                    200,
                    {
                        "results": [
                            {"id": "1", "key": "mech", "name": "기구1팀"},
                            {"id": "2", "key": "sw", "name": "SW팀"},
                        ],
                        "_links": {},
                    },
                )
            raise AssertionError(f"Unexpected URL: {url}")

        sess = _FakeSession(handler)
        spaces = self.weekly.fetch_spaces(sess)
        self.assertEqual([s["key"] for s in spaces], ["mech", "sw"])
        self.assertNotIn("/wiki/api/v2//wiki/", " ".join(u for u, _ in sess.calls))

    def test_fetch_blogposts_v2_pagination_and_authors(self):
        def handler(url, params):
            if url == "https://example.atlassian.net/wiki/rest/api/content":
                return _FakeResp(410, text=_GONE_BODY)
            if url == "https://example.atlassian.net/wiki/api/v2/spaces":
                self.assertEqual(params, {"keys": "mech", "limit": 10})
                return _FakeResp(200, {"results": [{"id": "115408913", "key": "mech"}]})
            if url == "https://example.atlassian.net/wiki/api/v2/spaces/115408913/blogposts":
                return _FakeResp(
                    200,
                    {
                        "results": [
                            {
                                "id": "101",
                                "title": "Post 1",
                                "authorId": "u1",
                                "createdAt": "2026-12-29T00:00:00.000Z",
                                "version": {"number": 3},
                            }
                        ],
                        "_links": {"next": "/wiki/api/v2/spaces/115408913/blogposts?cursor=c2"},
                    },
                )
            if url == "https://example.atlassian.net/wiki/api/v2/spaces/115408913/blogposts?cursor=c2":
                return _FakeResp(
                    200,
                    {
                        "results": [
                            {
                                "id": "102",
                                "title": "Post 2",
                                "authorId": "u2",
                                "createdAt": "2026-12-20T00:00:00.000Z",
                                "version": {"number": 1},
                            }
                        ],
                        "_links": {},
                    },
                )
            if url == "https://example.atlassian.net/wiki/rest/api/user/bulk":
                return _FakeResp(
                    200,
                    {
                        "results": [
                            {"accountId": "u1", "displayName": "홍길동"},
                            {"accountId": "u2", "publicName": "Kim"},
                        ]
                    },
                )
            raise AssertionError(f"Unexpected URL: {url}")

        sess = _FakeSession(handler)
        posts = self.weekly.fetch_blogposts(sess, "mech")
        self.assertEqual([p["id"] for p in posts], ["101", "102"])
        self.assertEqual(posts[0]["history"]["createdBy"]["displayName"], "홍길동")
        self.assertEqual(posts[0]["history"]["createdDate"], "2026-12-29T00:00:00.000Z")
        self.assertEqual(posts[0]["version"]["number"], 3)
        self.assertEqual(posts[1]["history"]["createdBy"]["displayName"], "Kim")

    def test_fetch_blogposts_v2_cql_fallback_quotes_space_key(self):
        def handler(url, params):
            if url == "https://example.atlassian.net/wiki/rest/api/content":
                return _FakeResp(410, text=_GONE_BODY)
            if url == "https://example.atlassian.net/wiki/api/v2/spaces":
                return _FakeResp(200, {"results": []})
            if url == "https://example.atlassian.net/wiki/rest/api/search":
                self.assertIn('space="mech"', params["cql"])
                return _FakeResp(
                    200,
                    {
                        "results": [
                            {
                                "title": "Fallback Post",
                                "created": "2026-12-01T00:00:00.000Z",
                                "content": {"id": "99", "version": {"number": 2}},
                            }
                        ]
                    },
                )
            raise AssertionError(f"Unexpected URL: {url}")

        sess = _FakeSession(handler)
        posts = self.weekly.fetch_blogposts(sess, "mech")
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["id"], "99")

    def test_fetch_blogpost_content_empty_body_does_not_404(self):
        def handler(url, params):
            if url == "https://example.atlassian.net/wiki/rest/api/content/55":
                return _FakeResp(410, text=_GONE_BODY)
            if url == "https://example.atlassian.net/wiki/api/v2/blogposts/55":
                return _FakeResp(200, {"id": "55", "body": {"storage": {"value": ""}}})
            if url == "https://example.atlassian.net/wiki/api/v2/pages/55":
                raise AssertionError("Should not fall through to pages on empty blogpost body")
            raise AssertionError(f"Unexpected URL: {url}")

        sess = _FakeSession(handler)
        self.assertEqual(self.weekly.fetch_blogpost_content(sess, "55"), "")

    def test_fetch_blogpost_content_404_falls_back_to_pages(self):
        def handler(url, params):
            if url == "https://example.atlassian.net/wiki/rest/api/content/77":
                return _FakeResp(410, text=_GONE_BODY)
            if url == "https://example.atlassian.net/wiki/api/v2/blogposts/77":
                return _FakeResp(404)
            if url == "https://example.atlassian.net/wiki/api/v2/pages/77":
                return _FakeResp(
                    200, {"id": "77", "body": {"storage": {"value": "<p>ok</p>"}}}
                )
            raise AssertionError(f"Unexpected URL: {url}")

        sess = _FakeSession(handler)
        self.assertEqual(self.weekly.fetch_blogpost_content(sess, "77"), "<p>ok</p>")


class AtlassianClientV2FallbackTests(unittest.TestCase):
    def _make_client(self):
        creds = Credentials(email="test@example.com", token="x" * 20, source="test")
        return AtlassianClient(site="https://example.atlassian.net", credentials=creds)

    def test_confluence_spaces_all_omits_type(self):
        cli = self._make_client()
        seen = []

        def fake_request(method, url, params=None, json_body=None, allow_404=False, raw=False):
            seen.append((method, url, params))
            if url.endswith("/rest/api/space"):
                raise AtlassianError("Gone", status=410)
            if url.endswith("/api/v2/spaces"):
                self.assertNotIn("type", params or {})
                return {
                    "results": [{"id": "1", "key": "mech", "name": "기구1팀"}],
                    "_links": {"next": "/wiki/api/v2/spaces?cursor=p2"},
                }
            if url.endswith("/api/v2/spaces?cursor=p2"):
                return {
                    "results": [{"id": "2", "key": "~u1", "name": "개인"}],
                    "_links": {},
                }
            raise AssertionError(f"Unexpected: {method} {url}")

        with mock.patch.object(cli, "_request", side_effect=fake_request):
            spaces = cli.confluence_spaces(limit=10, space_type="all")
        self.assertEqual([s["key"] for s in spaces], ["mech", "~u1"])

    def test_confluence_space_blogposts_attachments_v2(self):
        cli = self._make_client()

        def fake_request(method, url, params=None, json_body=None, allow_404=False, raw=False):
            if url.endswith("/rest/api/space/mech"):
                raise AtlassianError("Gone", status=410)
            if url.endswith("/api/v2/spaces"):
                return {"results": [{"id": "115", "key": "mech", "name": "기구1팀"}]}
            if url.endswith("/rest/api/content"):
                raise AtlassianError("Gone", status=410)
            if url.endswith("/api/v2/spaces/115/blogposts"):
                return {
                    "results": [
                        {
                            "id": "201",
                            "title": "Weekly",
                            "createdAt": "2026-12-29T00:00:00.000Z",
                            "version": {"number": 5},
                        }
                    ],
                    "_links": {},
                }
            if url.endswith("/child/attachment"):
                raise AtlassianError("Gone", status=410)
            if url.endswith("/api/v2/pages/201/attachments"):
                return None
            if url.endswith("/api/v2/blogposts/201/attachments"):
                return {"results": [{"id": "att1"}], "_links": {}}
            raise AssertionError(f"Unexpected: {method} {url}")

        with mock.patch.object(cli, "_request", side_effect=fake_request):
            sp = cli.confluence_space("mech")
            self.assertEqual(sp["id"], "115")
            posts = cli.confluence_blogposts("mech", limit=5)
            self.assertEqual(posts[0]["id"], "201")
            self.assertEqual(posts[0]["history"]["createdDate"], "2026-12-29T00:00:00.000Z")
            atts = cli.confluence_attachments("201")
            self.assertEqual(atts, [{"id": "att1"}])

    def test_space_key_map_uses_cursor(self):
        cli = self._make_client()

        def fake_request(method, url, params=None, json_body=None, allow_404=False, raw=False):
            if url == "https://example.atlassian.net/wiki/api/v2/spaces":
                self.assertNotIn("start", params or {})
                return {
                    "results": [{"id": "10", "key": "A"}],
                    "_links": {"next": "/wiki/api/v2/spaces?cursor=next1"},
                }
            if url == "https://example.atlassian.net/wiki/api/v2/spaces?cursor=next1":
                self.assertIsNone(params)
                return {
                    "results": [{"id": "20", "key": "B"}],
                    "_links": {},
                }
            raise AssertionError(f"Unexpected: {method} {url}")

        with mock.patch.object(cli, "_request", side_effect=fake_request):
            mapping = cli._space_key_map()
        self.assertEqual(mapping, {"10": "A", "20": "B"})

    def test_create_and_delete_page_v2_and_dry_run_pure(self):
        cli = self._make_client()
        with mock.patch.object(cli, "_request", side_effect=AssertionError("no network")):
            dry_c = cli.confluence_create_page("mech", "T", "<p>b</p>", dry_run=True)
            dry_d = cli.confluence_delete_page("99", dry_run=True)
        self.assertTrue(dry_c["dry_run"])
        self.assertTrue(dry_d["dry_run"])

        calls = []

        def fake_request(method, url, params=None, json_body=None, allow_404=False, raw=False):
            calls.append((method, url, json_body))
            if method == "POST" and url.endswith("/rest/api/content"):
                raise AtlassianError("Gone", status=410)
            if method == "GET" and url.endswith("/rest/api/space/mech"):
                raise AtlassianError("Gone", status=410)
            if method == "GET" and url.endswith("/api/v2/spaces"):
                return {"results": [{"id": "115", "key": "mech"}]}
            if method == "POST" and url.endswith("/api/v2/pages"):
                return {"id": "300", "title": "T"}
            if method == "DELETE" and url.endswith("/rest/api/content/300"):
                raise AtlassianError("Gone", status=410)
            if method == "DELETE" and url.endswith("/api/v2/pages/300"):
                raise AtlassianError("Not Found", status=404)
            if method == "DELETE" and url.endswith("/api/v2/blogposts/300"):
                return None
            raise AssertionError(f"Unexpected: {method} {url}")

        with mock.patch.object(cli, "_request", side_effect=fake_request):
            created = cli.confluence_create_page(
                "mech", "T", "<p>b</p>", parent_id="12", dry_run=False
            )
            deleted = cli.confluence_delete_page("300", dry_run=False)
        self.assertEqual(created["id"], "300")
        post_v2 = [c for c in calls if c[0] == "POST" and c[1].endswith("/api/v2/pages")][0]
        self.assertEqual(post_v2[2]["spaceId"], "115")
        self.assertEqual(post_v2[2]["parentId"], "12")
        self.assertEqual(deleted, {"ok": True, "deleted": "300"})


if __name__ == "__main__":
    unittest.main()
