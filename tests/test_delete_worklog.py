import tkinter as tk
from tkinter import ttk
import unittest
from unittest import mock

import pandas as pd
from requests.auth import HTTPBasicAuth

import main


class DeleteWorklogApiTests(unittest.TestCase):
    def test_delete_worklog_remote_calls_delete_and_returns_true(self):
        fake_resp = mock.Mock()
        fake_resp.status_code = 204
        fake_resp.json.side_effect = AssertionError("204 응답에서 json()을 호출하면 안 됩니다.")

        with mock.patch.object(main.requests, "delete", return_value=fake_resp) as m_del:
            result = main.delete_worklog_remote(
                "TEST-1",
                "12345",
                api_token="tok",
                user_email="me@example.com",
            )

        self.assertTrue(result)
        fake_resp.raise_for_status.assert_called_once()
        m_del.assert_called_once()
        called_url = m_del.call_args.args[0]
        called_kwargs = m_del.call_args.kwargs
        self.assertEqual(called_url, f"{main.BASE_URL}issue/TEST-1/worklog/12345")
        self.assertIsInstance(called_kwargs["auth"], HTTPBasicAuth)
        self.assertEqual(called_kwargs["auth"].username, "me@example.com")
        self.assertEqual(called_kwargs["auth"].password, "tok")
        self.assertEqual(called_kwargs["headers"], {"Accept": "application/json"})
        self.assertEqual(called_kwargs["timeout"], 30)

    def test_delete_worklog_remote_requires_user_email(self):
        with self.assertRaises(ValueError):
            main.delete_worklog_remote("TEST-1", "12345", api_token="tok", user_email=None)


class DeleteWorklogGuiTests(unittest.TestCase):
    def _create_app(self):
        fake_session = object()
        fake_me = {"accountId": "acc-me", "emailAddress": "me@example.com"}
        fake_members = [("홍길동", "acc-me", "me@example.com")]

        def fake_read_text(path):
            if path == "jira_api_token.txt":
                return "tok"
            if path == "jira_api_email.txt":
                return "me@example.com"
            raise FileNotFoundError(path)

        patches = [
            mock.patch.object(main, "read_text", side_effect=fake_read_text),
            mock.patch.object(main, "get_session", return_value=fake_session),
            mock.patch.object(main, "get_myself", return_value=fake_me),
            mock.patch.object(main, "fetch_jira_users", return_value=fake_members),
            mock.patch.object(main, "load_font_scale", return_value=1.0),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

        app = main.JiraWorklogGUI()
        app.withdraw()
        self.addCleanup(self._safe_destroy, app)
        return app

    @staticmethod
    def _safe_destroy(app):
        try:
            app._stop_blinking()
        except Exception:
            pass
        try:
            app.destroy()
        except Exception:
            pass

    def _populate_rows(self, app, rows):
        df = pd.DataFrame(rows, columns=list(app.cols))
        app._df_display = df
        app._fill_table_from_df(df)
        app._update_total_hours()
        return list(app.tree.get_children())

    def test_danger_button_style_is_red(self):
        app = self._create_app()
        style = ttk.Style(app)
        self.assertEqual(style.lookup("Danger.TButton", "background"), "#ef4444")
        self.assertEqual(style.lookup("Danger.TButton", "foreground"), "#ffffff")

    def test_layout_positions_delete_button_and_font_scale(self):
        app = self._create_app()
        app.update_idletasks()

        # 워크로그 삭제 버튼: 워크로그추가 바로 오른쪽, 빨간색 스타일
        self.assertEqual(app.btn_delete_worklog.cget("text"), "워크로그 삭제")
        self.assertEqual(app.btn_delete_worklog.cget("style"), "Danger.TButton")
        self.assertEqual(app.btn_delete_worklog.winfo_parent(), app.btn_log_work.winfo_parent())

        top_frame = app.btn_log_work.master
        slaves = top_frame.pack_slaves()
        idx_add = slaves.index(app.btn_log_work)
        idx_del = slaves.index(app.btn_delete_worklog)
        self.assertEqual(idx_del, idx_add + 1)

        # 글자 크기 위젯: 하단 프레임(전체합계시간 행) 맨 오른쪽
        bottom_frame = app.lbl_status.master
        self.assertEqual(app.cbo_font_scale.master, bottom_frame)
        self.assertEqual(app.lbl_font_scale.master, bottom_frame)
        self.assertEqual(app.lbl_hint.master, bottom_frame)
        self.assertNotIn(app.cbo_font_scale, slaves)

        app.update()
        self.assertGreater(app.btn_delete_worklog.winfo_x(), app.btn_log_work.winfo_x())
        self.assertLess(app.lbl_status.winfo_x(), app.lbl_hint.winfo_x())
        self.assertLess(app.lbl_hint.winfo_x(), app.lbl_font_scale.winfo_x())
        self.assertLess(app.lbl_font_scale.winfo_x(), app.cbo_font_scale.winfo_x())

    def test_lock_ui_toggles_delete_button(self):
        app = self._create_app()
        app._lock_ui(True)
        self.assertIn("disabled", app.btn_delete_worklog.state())
        app._lock_ui(False)
        self.assertNotIn("disabled", app.btn_delete_worklog.state())

    def test_on_delete_worklog_empty_selection_warns(self):
        app = self._create_app()
        with (
            mock.patch.object(main.messagebox, "showwarning") as m_warn,
            mock.patch.object(main, "delete_worklog_remote") as m_del,
        ):
            app.on_delete_worklog()

        m_warn.assert_called_once()
        m_del.assert_not_called()

    def test_on_delete_worklog_cancel_keeps_row(self):
        app = self._create_app()
        items = self._populate_rows(
            app,
            [
                {
                    "issueKey": "TEST-1",
                    "worklogId": "101",
                    "started": "2026-12-23(수) 09:00",
                    "timeSpent": "2h",
                    "authorDisplayName": "홍길동",
                    "commentText": "테스트 작업",
                }
            ],
        )
        app.tree.selection_set(items[0])

        with (
            mock.patch.object(main.messagebox, "askyesno", return_value=False) as m_ask,
            mock.patch.object(main, "delete_worklog_remote") as m_del,
        ):
            app.on_delete_worklog()

        m_ask.assert_called_once()
        m_del.assert_not_called()
        self.assertEqual(len(app.tree.get_children()), 1)

    def test_on_delete_worklog_single_and_multiple_success(self):
        app = self._create_app()
        items = self._populate_rows(
            app,
            [
                {
                    "issueKey": "TEST-1",
                    "worklogId": "101",
                    "started": "2026-12-23(수) 09:00",
                    "timeSpent": "2h",
                    "authorDisplayName": "홍길동",
                    "commentText": "작업 1",
                },
                {
                    "issueKey": "TEST-2",
                    "worklogId": "102",
                    "started": "2026-12-23(수) 09:00",
                    "timeSpent": "3h",
                    "authorDisplayName": "홍길동",
                    "commentText": "작업 2",
                },
                {
                    "issueKey": "TEST-3",
                    "worklogId": "103",
                    "started": "2026-12-23(수) 13:00",
                    "timeSpent": "4h",
                    "authorDisplayName": "홍길동",
                    "commentText": "작업 3",
                },
            ],
        )
        # 초기 101, 102는 started 중복 태그
        self.assertIn("duplicate", app.tree.item(items[0], "tags"))
        self.assertIn("duplicate", app.tree.item(items[1], "tags"))

        # 단건 삭제 실행
        scheduled = []
        app.tree.selection_set(items[0])
        with (
            mock.patch.object(main.messagebox, "askyesno", return_value=True),
            mock.patch.object(main.messagebox, "showinfo") as m_info,
            mock.patch.object(main, "delete_worklog_remote", return_value=True) as m_del,
            mock.patch.object(app, "after", side_effect=lambda ms, fn, *args: scheduled.append((fn, args))),
        ):
            app.on_delete_worklog()
            if app._worker:
                app._worker.join(timeout=2)
            for fn, args in scheduled:
                fn(*args)

        m_del.assert_called_once_with("TEST-1", "101", api_token="tok", user_email="me@example.com")
        m_info.assert_called_once()
        remaining = app.tree.get_children()
        self.assertEqual(len(remaining), 2)
        self.assertEqual(len(app._df_display), 2)
        self.assertEqual(list(app._df_display["worklogId"]), ["102", "103"])
        self.assertEqual(app.lbl_status.cget("text"), "전체합계시간: 7.00 h")
        # 중복 해소 확인
        self.assertNotIn("duplicate", app.tree.item(remaining[0], "tags"))

        # 다건 삭제 실행
        scheduled = []
        app.tree.selection_set(remaining)
        with (
            mock.patch.object(main.messagebox, "askyesno", return_value=True),
            mock.patch.object(main.messagebox, "showinfo") as m_info,
            mock.patch.object(main, "delete_worklog_remote", return_value=True) as m_del,
            mock.patch.object(app, "after", side_effect=lambda ms, fn, *args: scheduled.append((fn, args))),
        ):
            app.on_delete_worklog()
            if app._worker:
                app._worker.join(timeout=2)
            for fn, args in scheduled:
                fn(*args)

        self.assertEqual(m_del.call_count, 2)
        self.assertEqual(len(app.tree.get_children()), 0)
        self.assertEqual(len(app._df_display), 0)
        self.assertEqual(app.lbl_status.cget("text"), "전체합계시간: 0.00 h")
        self.assertIn("2개의 워크로그가 삭제되었습니다.", m_info.call_args.args[1])

    def test_on_delete_worklog_partial_failure_keeps_failed_row(self):
        app = self._create_app()
        items = self._populate_rows(
            app,
            [
                {
                    "issueKey": "TEST-1",
                    "worklogId": "101",
                    "started": "2026-12-23(수) 09:00",
                    "timeSpent": "2h",
                    "authorDisplayName": "홍길동",
                    "commentText": "성공할 항목",
                },
                {
                    "issueKey": "TEST-2",
                    "worklogId": "102",
                    "started": "2026-12-23(수) 11:00",
                    "timeSpent": "3h",
                    "authorDisplayName": "홍길동",
                    "commentText": "실패할 항목",
                },
            ],
        )

        def side_effect(issue_key, worklog_id, **kwargs):
            if worklog_id == "102":
                raise RuntimeError("403 Forbidden")
            return True

        scheduled = []
        app.tree.selection_set(items)
        with (
            mock.patch.object(main.messagebox, "askyesno", return_value=True),
            mock.patch.object(main.messagebox, "showwarning") as m_warn,
            mock.patch.object(main, "delete_worklog_remote", side_effect=side_effect),
            mock.patch.object(app, "after", side_effect=lambda ms, fn, *args: scheduled.append((fn, args))),
        ):
            app.on_delete_worklog()
            if app._worker:
                app._worker.join(timeout=2)
            for fn, args in scheduled:
                fn(*args)

        m_warn.assert_called_once()
        self.assertIn("1개 삭제 완료, 1개 삭제 실패", m_warn.call_args.args[1])
        remaining = app.tree.get_children()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(app.tree.item(remaining[0], "values")[1], "102")
        self.assertEqual(list(app._df_display["worklogId"]), ["102"])
        self.assertEqual(app.lbl_status.cget("text"), "전체합계시간: 3.00 h")


if __name__ == "__main__":
    unittest.main()
