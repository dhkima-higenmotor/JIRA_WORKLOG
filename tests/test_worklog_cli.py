import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from unittest import mock

import worklog_core as core
import worklog_cli


class FakeClient:
    """네트워크 없이 Worklog CLI 명령을 검증하기 위한 최소 클라이언트."""

    def __init__(self, worklogs=None):
        self.worklogs = worklogs or {}
        self.site = "https://example.atlassian.net"
        self.session = object()
        self.last_create = None
        self.last_transition = None

    def jira_create_issue(self, project_key, summary, **kwargs):
        self.last_create = {
            "project_key": project_key,
            "summary": summary,
            **kwargs,
        }
        if kwargs.get("dry_run", True):
            return {
                "dry_run": True,
                "method": "POST",
                "url": self.site + "/rest/api/3/issue",
                "payload": {"fields": {"project": {"key": project_key}, "summary": summary}},
            }
        return {"id": "10001", "key": "T-1", "self": self.site + "/rest/api/3/issue/10001"}

    def jira_transition(self, issue_key, target_names, *, comment=None, dry_run=True):
        self.last_transition = {
            "issue": issue_key,
            "targets": list(target_names),
            "dry_run": dry_run,
        }
        if dry_run:
            return {"dry_run": True, "target": target_names[0]}
        return {"ok": True, "issue": issue_key, "to": target_names[0]}

    def confluence_page(self, page_id, *, body=True):
        return {"id": str(page_id), "title": f"Title {page_id}"}

    def jira_myself(self):
        return {
            "accountId": "acc-me",
            "displayName": "홍길동",
            "emailAddress": "me@example.com",
        }

    def jira_users(self, query="", *, limit=200):
        users = [
            self.jira_myself(),
            {
                "accountId": "acc-other",
                "displayName": "김철수",
                "emailAddress": "other@example.com",
                "accountType": "atlassian",
                "active": True,
            },
        ]
        if not query:
            return users
        lowered = query.lower()
        return [
            u
            for u in users
            if lowered in (u.get("displayName") or "").lower()
            or lowered in (u.get("emailAddress") or "").lower()
        ]

    def jira_search(self, jql, *, fields=None, max_results=50, all_pages=False, expand=None):
        return [{"key": key} for key in self.worklogs]

    def jira_worklogs(self, issue_key, *, all_pages=True):
        return self.worklogs.get(issue_key, [])


class FakeWeekly:
    """weekly/weekly.py 의 변환 함수를 대신하는 테스트 더블."""

    @staticmethod
    def fetch_blogposts(session, space_key):
        return [{"id": "2", "title": "Title 2"}]

    @staticmethod
    def fetch_blogpost_content(session, post_id):
        return f"<p>body {post_id}</p>"

    @staticmethod
    def confluence_storage_to_md(html):
        return html.replace("<p>", "").replace("</p>", "")

    @staticmethod
    def sanitize_filename(title):
        return title.replace(" ", "_")


class CoreTests(unittest.TestCase):
    def test_parse_and_format_started(self):
        dt = core.parse_started("2026-12-04T09:00:00.000+0900")
        self.assertEqual((dt.hour, dt.minute), (9, 0))
        self.assertEqual(core.format_started_kor(dt), "2026-12-04(금) 09:00")
        self.assertEqual(core.format_started_kor("2026-12-04(금) 09:05"), "2026-12-04(금) 09:05")
        normalized = core.normalize_started("2026-12-04 09:05")
        self.assertTrue(normalized.startswith("2026-12-04T09:05:00.000"))
        self.assertRegex(normalized, r"[+-]\d{4}$")

    def test_week_bounds(self):
        bounds = core.week_bounds(date(2026, 12, 4))
        self.assertEqual(bounds["start_week1"].isoformat(), "2026-11-30")
        self.assertEqual(bounds["end_week1"].isoformat(), "2026-12-06")
        self.assertEqual(bounds["start_week2"].isoformat(), "2026-12-07")
        self.assertEqual(bounds["end_week2"].isoformat(), "2026-12-13")

    def test_time_spent_to_seconds(self):
        self.assertEqual(core.time_spent_to_seconds("1d 4h 30m"), 45000)
        self.assertEqual(core.time_spent_to_seconds("1.5h"), 5400)
        self.assertEqual(core.time_spent_to_seconds("90m"), 5400)
        self.assertEqual(core.time_spent_to_seconds("2"), 7200)
        self.assertEqual(core.time_spent_to_seconds(""), 0)

    def test_build_weekly_draft_rows(self):
        pairs = [
            (
                "T-1",
                {
                    "author": {"accountId": "acc-me", "displayName": "홍길동"},
                    "started": "2026-12-01T09:00:00.000+0900",
                    "comment": {"type": "doc", "content": [
                        {"type": "paragraph", "content": [{"type": "text", "text": "B 작업"}]}
                    ]},
                },
            ),
            (
                "T-1",
                {
                    "author": {"accountId": "acc-me", "displayName": "홍길동"},
                    "started": "2026-12-08T10:00:00.000+0900",
                    "comment": "A 작업",
                },
            ),
            (
                "T-1",
                {
                    "author": {"accountId": "acc-other", "displayName": "김철수"},
                    "started": "2026-12-02T09:00:00.000+0900",
                    "comment": "다른 사람",
                },
            ),
            (
                "T-1",
                {
                    "author": {"accountId": "acc-me", "displayName": "홍길동"},
                    "started": "2026-12-15T09:00:00.000+0900",
                    "comment": "범위 밖",
                },
            ),
        ]
        rows = core.build_weekly_draft_rows(pairs, "acc-me", "2026-12-04")
        self.assertEqual([row["업무내용"] for row in rows], ["A 작업", "B 작업"])
        by_text = {row["업무내용"]: row for row in rows}
        self.assertEqual(by_text["B 작업"]["주차"], "금주")
        self.assertEqual(by_text["B 작업"]["작업날짜"], "12/01 완료")
        self.assertEqual(by_text["A 작업"]["주차"], "다음주")
        self.assertEqual(by_text["A 작업"]["작업날짜"], "12/08 목표")
        self.assertEqual(by_text["A 작업"]["작성자"], "홍길동")

    def test_build_daily_rows_and_duplicates(self):
        wl = {
            "id": "1001",
            "author": {"accountId": "acc-me", "displayName": "홍길동"},
            "started": "2026-12-04T09:00:00.000+0900",
            "timeSpent": "1h",
            "timeSpentSeconds": 3600,
            "comment": "A",
        }
        wl_dup = dict(wl, id="1002", timeSpent="2h", timeSpentSeconds=7200)
        pairs = [
            ("T-1", wl),
            ("T-1", wl_dup),
            ("T-1", dict(wl, id="1003", started="2026-12-05T09:00:00.000+0900")),
            ("T-1", dict(wl, id="1004", author={"accountId": "acc-other"})),
        ]
        rows = core.build_daily_rows(pairs, "acc-me", "2026-12-04")
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["started"] == "2026-12-04(금) 09:00" for row in rows))
        summary = core.summarize_daily(rows)
        self.assertEqual(summary["total_seconds"], 10800)
        self.assertAlmostEqual(summary["total_hours"], 3.0)
        self.assertFalse(summary["in_range"])
        self.assertTrue(summary["has_duplicates"])
        self.assertEqual(summary["duplicate_started"]["2026-12-04(금) 09:00"], ["1001", "1002"])

    def test_write_weekly_excel(self):
        from openpyxl import load_workbook

        rows = [
            {"주차": "금주", "업무내용": "설계 검토", "작업날짜": "12/01 완료", "작성자": "홍길동"},
            {"주차": "다음주", "업무내용": "개발", "작업날짜": "12/08 목표", "작성자": "홍길동"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "output" / "2026-12-04.xlsx"
            result = core.write_weekly_excel(rows, path)
            self.assertEqual(result, path)
            self.assertTrue(path.is_file())
            ws = load_workbook(path).active
            self.assertEqual([c.value for c in ws[1]], ["주차", "업무내용", "작업날짜", "작성자"])
            self.assertEqual(ws.max_row, 3)
            self.assertGreaterEqual(ws.column_dimensions["B"].width, 10)

    def test_write_weekly_excel_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = core.write_weekly_excel([], Path(tmp) / "empty.xlsx")
            self.assertTrue(path.is_file())

    def test_extract_comment_text(self):
        adf = {
            "type": "doc",
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "설계"}]},
                {"type": "paragraph", "content": [{"type": "text", "text": "검토"}]},
            ],
        }
        self.assertEqual(core.extract_comment_text(adf), "설계 검토")
        self.assertEqual(core.extract_comment_text("직접 문자열"), "직접 문자열")


class UserResolutionTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()

    def test_me(self):
        self.assertEqual(worklog_cli._resolve_user(self.client, "me")["accountId"], "acc-me")
        self.assertEqual(worklog_cli._resolve_user(self.client, None)["accountId"], "acc-me")

    def test_email_and_name(self):
        self.assertEqual(
            worklog_cli._resolve_user(self.client, "other@example.com")["accountId"], "acc-other"
        )
        self.assertEqual(
            worklog_cli._resolve_user(self.client, "김철수")["accountId"], "acc-other"
        )

    def test_account_id_shortcut(self):
        account_id = "5b10ac8d82e05b22cc7d4ef5"
        self.assertEqual(worklog_cli._resolve_user(self.client, account_id)["accountId"], account_id)
        cloud_id = "712020:7721898d-c376-4f2b-a19c-98dc96960bd0"
        self.assertEqual(worklog_cli._resolve_user(self.client, cloud_id)["accountId"], cloud_id)

    def test_unknown_and_ambiguous(self):
        with self.assertRaises(ValueError):
            worklog_cli._resolve_user(self.client, "없는사람")
        self.client.jira_users = lambda query="", limit=200: [
            {"displayName": "김철수", "accountId": "a1", "emailAddress": "a1@x.com"},
            {"displayName": "김철수2", "accountId": "a2", "emailAddress": "a2@x.com"},
        ]
        with self.assertRaises(ValueError):
            worklog_cli._resolve_user(self.client, "김")


class CommandTests(unittest.TestCase):
    def _run(self, func, args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = func(None, args) if func.__name__.startswith("cmd_config") else func(
                args.client, args
            )
        return code, out.getvalue(), err.getvalue()

    def test_config_font_scale_preserves_other_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ui_prefs.json").write_text('{"theme": "dark"}', encoding="utf-8")
            with mock.patch.object(worklog_cli, "DEFAULT_ROOT", root):
                args = mock.Mock(percent="120%", json=False)
                with redirect_stdout(StringIO()):
                    code = worklog_cli.cmd_config_font_scale(None, args)
                self.assertEqual(code, 0)
                data = json.loads((root / "ui_prefs.json").read_text(encoding="utf-8"))
                self.assertEqual(data["theme"], "dark")
                self.assertAlmostEqual(data["font_scale"], 1.2)

    def test_config_font_scale_rejects_out_of_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(worklog_cli, "DEFAULT_ROOT", Path(tmp)):
                with self.assertRaises(ValueError):
                    worklog_cli.cmd_config_font_scale(None, mock.Mock(percent="300", json=False))

    def test_daily_command_table_and_strict(self):
        client = FakeClient(
            {
                "T-1": [
                    {
                        "id": "1001",
                        "author": {"accountId": "acc-me", "displayName": "홍길동"},
                        "started": "2026-12-04T09:00:00.000+0900",
                        "timeSpent": "8h",
                        "timeSpentSeconds": 28800,
                        "comment": "작업",
                    }
                ]
            }
        )
        args = mock.Mock(client=client, json=False, date="2026-12-04", user="me", strict=False)
        code, out, err = self._run(worklog_cli.cmd_jira_daily, args)
        self.assertEqual(code, 0)
        self.assertIn("2026-12-04(금) 09:00", out)
        self.assertIn("8.00 h", out)
        self.assertEqual(err, "")

        args.strict = True
        args_short = mock.Mock(
            client=FakeClient(
                {
                    "T-1": [
                        {
                            "id": "1001",
                            "author": {"accountId": "acc-me", "displayName": "홍길동"},
                            "started": "2026-12-04T09:00:00.000+0900",
                            "timeSpent": "1h",
                            "timeSpentSeconds": 3600,
                            "comment": "작업",
                        }
                    ]
                }
            ),
            json=False,
            date="2026-12-04",
            user="me",
            strict=True,
        )
        code, out, err = self._run(worklog_cli.cmd_jira_daily, args_short)
        self.assertEqual(code, 1)
        self.assertIn("8.00~9.00", err)

    def test_add_work_item_dry_run_then_apply(self):
        client = FakeClient()
        args = mock.Mock(
            client=client,
            json=False,
            project="A10ETC",
            summary="새 작업",
            type="작업",
            description=None,
            assignee="me",
            reporter="me",
            start="2026-12-04",
            due=None,
            labels=None,
            parent=None,
            column="In Progress",
            apply=False,
        )
        code, out, err = self._run(worklog_cli.cmd_jira_add_work_item, args)
        self.assertEqual(code, 0)
        self.assertIn("DRY-RUN", out)
        self.assertIn("In Progress", out)
        self.assertTrue(client.last_create["dry_run"])
        self.assertIsNone(client.last_transition)

        args.apply = True
        code, out, err = self._run(worklog_cli.cmd_jira_add_work_item, args)
        self.assertEqual(code, 0)
        self.assertIn("T-1", out)
        self.assertEqual(client.last_transition["issue"], "T-1")
        self.assertFalse(client.last_transition["dry_run"])

    def test_conf_export_by_id_and_all(self):
        client = FakeClient()
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(worklog_cli, "_WEEKLY_MODULE", FakeWeekly):
                args = mock.Mock(
                    client=client,
                    json=False,
                    ids=["1"],
                    all=False,
                    space=None,
                    format="md",
                    output_dir=tmp,
                    limit=100,
                    open=False,
                )
                code, out, err = self._run(worklog_cli.cmd_conf_export, args)
                self.assertEqual(code, 0)
                path = Path(tmp) / "Title_1.md"
                self.assertTrue(path.is_file())
                self.assertEqual(path.read_text(encoding="utf-8"), "# Title 1\n\nbody 1\n")

                args.ids = None
                args.all = True
                args.space = "mech"
                code, out, err = self._run(worklog_cli.cmd_conf_export, args)
                self.assertEqual(code, 0)
                self.assertTrue((Path(tmp) / "Title_2.md").is_file())

    def test_weekly_draft_dry_run_does_not_write(self):
        client = FakeClient({})
        with tempfile.TemporaryDirectory() as tmp:
            args = mock.Mock(
                client=client,
                json=False,
                date="2026-12-04",
                user="me",
                output_dir=tmp,
                dry_run=True,
                open=False,
            )
            code, out, err = self._run(worklog_cli.cmd_jira_weekly_draft, args)
            self.assertEqual(code, 0)
            self.assertIn("DRY-RUN", out)
            self.assertFalse((Path(tmp) / "2026-12-04.xlsx").exists())


class ParserTests(unittest.TestCase):
    def test_new_commands_are_registered(self):
        from atlassian_cli import build_parser

        parser = build_parser()
        daily = parser.parse_args(["jira", "daily", "--date", "2026-12-04"])
        self.assertEqual(daily.func.__name__, "cmd_jira_daily")
        weekly = parser.parse_args(["jira", "weekly-draft", "--dry-run"])
        self.assertEqual(weekly.func.__name__, "cmd_jira_weekly_draft")
        users = parser.parse_args(["jira", "users", "--query", "김"])
        self.assertEqual(users.func.__name__, "cmd_jira_users")
        export = parser.parse_args(["conf", "export", "--space", "mech", "--all"])
        self.assertEqual(export.func.__name__, "cmd_conf_export")
        auth = parser.parse_args(["auth", "set", "--email", "a@b.com"])
        self.assertFalse(auth.needs_client)
        cfg = parser.parse_args(["config", "font-scale", "150"])
        self.assertFalse(cfg.needs_client)

    def test_help_does_not_construct_client(self):
        from atlassian_cli import main

        with redirect_stdout(StringIO()):
            # argparse 의 --help 는 SystemExit(0) 을 던진다.
            with self.assertRaises(SystemExit) as ctx:
                main(["--help"])
        self.assertEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
