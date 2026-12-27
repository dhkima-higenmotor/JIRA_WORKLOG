"""JIRA_WORKLOG GUI 기능을 명령행으로 옮긴 CLI 확장.

``atlassian_cli.py`` 의 ``jira`` / ``conf`` 그룹에 GUI 전용 동작(일일 조회,
주간업무초안 엑셀, Work Item 생성, Confluence MD/PPTX 내보내기)과
``auth`` / ``config`` 그룹을 추가한다.

설계 원칙은 기존 CLI와 같다.
* 읽기/로컬 파일 생성은 즉시 실행한다.
* Jira/Confluence **서버 쓰기**는 ``--apply`` 전까지 dry-run 이다.
* ``--json`` 은 stdout 에 JSON 만 남기고 경고는 stderr 로 보낸다.
"""
from __future__ import annotations

import argparse
import getpass
import importlib.util
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Sequence

from atlassian_client import (
    DEFAULT_ROOT,
    EMAIL_FILE,
    TOKEN_FILE,
    AtlassianClient,
    AtlassianError,
    Credentials,
    load_credentials,
)
from cli_common import out_json, out_rows, truncate, warn
import worklog_core as core

# ─── 상수 ─────────────────────────────────────────────────────────────────────

PREFS_FILE = "ui_prefs.json"
DEFAULT_FONT_SCALE = 1.5
MIN_FONT_SCALE = 0.8
MAX_FONT_SCALE = 2.5

DEFAULT_OUTPUT_DIR = DEFAULT_ROOT / "output"
DEFAULT_WEEKLY_OUTPUT_DIR = DEFAULT_ROOT / "weekly" / "output"

_ACCOUNT_ID_RE = re.compile(
    r"^(?:[0-9a-f]{24}|[0-9a-z]{4,}:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$",
    re.IGNORECASE,
)
_ME_ALIASES = {"me", "current", "self", "나", "본인", "내계정"}


# ─── 공통 헬퍼 ────────────────────────────────────────────────────────────────

def _prefs_path() -> Path:
    return DEFAULT_ROOT / PREFS_FILE


def _load_prefs() -> dict:
    path = _prefs_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _current_font_scale() -> float:
    try:
        value = float(_load_prefs().get("font_scale", DEFAULT_FONT_SCALE))
    except (TypeError, ValueError):
        return DEFAULT_FONT_SCALE
    return max(MIN_FONT_SCALE, min(MAX_FONT_SCALE, value))


def _resolve_user(cli: AtlassianClient, value: str | None) -> dict:
    """``me``/이메일/accountId/이름으로 대상 사용자를 찾는다."""
    text = (value or "me").strip()
    if not text or text.lower() in _ME_ALIASES:
        return cli.jira_myself()

    # accountId 는 24자리 hex 또는 `712020:uuid` 형태다. 검색 API 없이 처리한다.
    if _ACCOUNT_ID_RE.match(text):
        return {
            "accountId": text,
            "displayName": text,
            "emailAddress": "",
            "accountType": "atlassian",
        }

    users = cli.jira_users(query=text, limit=200)

    lowered = text.lower()

    def exact(user: dict) -> bool:
        keys = (
            str(user.get("accountId") or ""),
            str(user.get("emailAddress") or ""),
            str(user.get("displayName") or ""),
        )
        return lowered in {k.lower() for k in keys if k}

    for user in users:
        if exact(user):
            return user

    matches = [
        user
        for user in users
        if lowered in str(user.get("displayName") or "").lower()
        or lowered in str(user.get("emailAddress") or "").lower()
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ValueError(
            f"대상 사용자를 찾을 수 없습니다: {text!r} "
            "(me, 이메일, accountId, 이름 중 하나로 지정하세요)"
        )
    names = ", ".join(
        f"{u.get('displayName')}({u.get('emailAddress') or u.get('accountId')})"
        for u in matches[:10]
    )
    raise ValueError(f"대상 사용자가 여러 명입니다: {names} — 이메일/accountId로 지정하세요.")


def _resolve_optional_user(
    cli: AtlassianClient, value: str | None, *, default: dict | None = None
) -> dict | None:
    if value is not None and value.strip().lower() in {"none", "no", "-", "없음"}:
        return None
    if value is None or not value.strip():
        return default
    return _resolve_user(cli, value)


def _issue_keys_for_jql(cli: AtlassianClient, jql: str) -> list[str]:
    issues = cli.jira_search(jql, fields=["key"], max_results=1000, all_pages=True)
    return sorted({str(item["key"]) for item in issues if item.get("key")})


def _pairs_for_keys(cli: AtlassianClient, issue_keys: Iterable[str]):
    return core.iter_issue_worklog_pairs(issue_keys, lambda key: cli.jira_worklogs(key))


def _public_rows(rows: Sequence[dict]) -> list[dict]:
    """``--json`` 출력에서 datetime 같은 내부 필드를 제거한다."""
    return [{k: v for k, v in row.items() if k != "started_dt"} for row in rows]


def _validate_date_or_today(value: str | None) -> str:
    return core.validate_date_str(value or date.today().isoformat())


def _split_targets(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


# ─── auth ─────────────────────────────────────────────────────────────────────

def cmd_auth_status(_cli: Any, args: argparse.Namespace) -> int:
    email_path = DEFAULT_ROOT / EMAIL_FILE
    token_path = DEFAULT_ROOT / TOKEN_FILE
    result: dict[str, Any] = {
        "site": args.site,
        "files": {
            "email": str(email_path),
            "token": str(token_path),
            "email_exists": email_path.is_file(),
            "token_exists": token_path.is_file(),
        },
    }

    try:
        creds = load_credentials(DEFAULT_ROOT)
    except AtlassianError as exc:
        result["ok"] = False
        result["error"] = str(exc)
        if args.json:
            out_json(result)
        else:
            print("[인증 없음] Jira API 이메일/토큰을 찾을 수 없습니다.")
            print(f"  email: {email_path}")
            print(f"  token: {token_path}")
            print("  설정: atlassian_cli.py auth set --email <이메일>")
        return 2

    result["auth"] = creds.describe()
    try:
        client = AtlassianClient(site=args.site, credentials=creds)
        me = client.jira_myself()
        result["ok"] = True
        result["user"] = {
            "displayName": me.get("displayName"),
            "accountId": me.get("accountId"),
            "emailAddress": me.get("emailAddress"),
            "locale": me.get("locale"),
            "timeZone": me.get("timeZone"),
        }
    except AtlassianError as exc:
        result["ok"] = False
        result["error"] = str(exc)

    if args.json:
        out_json(result)
    else:
        print(f"site       : {args.site}")
        print(f"auth       : {result.get('auth', '-')}")
        print(f"email file : {email_path} ({'있음' if email_path.is_file() else '없음'})")
        print(f"token file : {token_path} ({'있음' if token_path.is_file() else '없음'})")
        if result.get("ok"):
            user = result["user"]
            print(f"connected  : {user.get('displayName')} ({user.get('emailAddress') or '-'})")
            print(f"accountId  : {(user.get('accountId') or '')[:8]}…")
        else:
            print(f"연결 실패   : {result.get('error')}")
    return 0 if result.get("ok") else 1


def cmd_auth_set(_cli: Any, args: argparse.Namespace) -> int:
    email = (args.email or "").strip()
    if not email:
        email = input("Jira API Email: ").strip()
    if not email:
        raise ValueError("이메일이 필요합니다. --email 로 지정하세요.")

    token = (args.token or "").strip()
    if not token:
        token = getpass.getpass(
            "Jira API Token (입력값은 화면에 표시되지 않습니다): "
        ).strip()
    if not token:
        raise ValueError("토큰이 필요합니다. --token 으로 지정하거나 프롬프트에 입력하세요.")

    credentials = Credentials(email=email, token=token, source="manual")
    client = AtlassianClient(site=args.site, credentials=credentials)
    me = client.jira_myself()  # 저장 전에 반드시 연결을 검증한다.

    try:
        (DEFAULT_ROOT / EMAIL_FILE).write_text(email, encoding="utf-8")
        (DEFAULT_ROOT / TOKEN_FILE).write_text(token, encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"인증 파일을 저장하지 못했습니다: {exc}") from exc

    result = {
        "ok": True,
        "saved": {
            "email": str(DEFAULT_ROOT / EMAIL_FILE),
            "token": str(DEFAULT_ROOT / TOKEN_FILE),
        },
        "auth": credentials.describe(),
        "user": {
            "displayName": me.get("displayName"),
            "accountId": me.get("accountId"),
            "emailAddress": me.get("emailAddress"),
        },
    }
    if args.json:
        out_json(result)
    else:
        print(f"Jira 인증 성공: {me.get('displayName') or email}")
        print(f"저장됨: {DEFAULT_ROOT / EMAIL_FILE} / {DEFAULT_ROOT / TOKEN_FILE}")
        print("토큰은 어떤 출력에도 표시되지 않습니다.")
    return 0


# ─── config ───────────────────────────────────────────────────────────────────

def cmd_config_show(_cli: Any, args: argparse.Namespace) -> int:
    prefs = _load_prefs()
    scale = _current_font_scale()
    result = {
        "path": str(_prefs_path()),
        "exists": _prefs_path().is_file(),
        "font_scale": scale,
        "font_percent": int(round(scale * 100)),
        "prefs": prefs,
    }
    if args.json:
        out_json(result)
    else:
        print(f"prefs      : {result['path']} ({'있음' if result['exists'] else '없음'})")
        print(f"font scale : {result['font_percent']}% (factor {scale:g})")
        if prefs:
            print(json.dumps(prefs, ensure_ascii=False, indent=2))
    return 0


def cmd_config_font_scale(_cli: Any, args: argparse.Namespace) -> int:
    if args.percent is None:
        scale = _current_font_scale()
        print(f"현재 글자 크기: {int(round(scale * 100))}% (ui_prefs.json)")
        return 0

    raw = str(args.percent).strip().rstrip("%").strip()
    try:
        percent = float(raw)
    except ValueError as exc:
        raise ValueError(f"백분율을 해석할 수 없습니다: {args.percent!r}") from exc
    if not (MIN_FONT_SCALE * 100 - 0.001 <= percent <= MAX_FONT_SCALE * 100 + 0.001):
        raise ValueError(
            f"글자 크기는 {int(MIN_FONT_SCALE * 100)}% ~ {int(MAX_FONT_SCALE * 100)}% 사이여야 합니다."
        )

    scale = round(percent / 100.0, 3)
    prefs = _load_prefs()
    prefs["font_scale"] = scale
    try:
        _prefs_path().write_text(
            json.dumps(prefs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        raise ValueError(f"설정 파일을 저장하지 못했습니다: {exc}") from exc

    result = {"ok": True, "path": str(_prefs_path()), "font_percent": percent, "font_scale": scale}
    if args.json:
        out_json(result)
    else:
        print(f"글자 크기를 {int(round(percent))}% 로 저장했습니다: {_prefs_path()}")
        print("GUI를 다시 실행하면 적용됩니다.")
    return 0


# ─── Jira: users / daily / weekly-draft ───────────────────────────────────────

def cmd_jira_users(cli: AtlassianClient, args: argparse.Namespace) -> int:
    # /users/search 는 앱/시스템 계정을 먼저 돌려주는 경우가 있어, 화면에
    # 사람 계정만 표시할 때는 필터링 후 자르기 위해 넉넉히 조회한다.
    fetch_limit = args.limit if args.all_accounts else max(1000, args.limit)
    users = cli.jira_users(query=args.query or "", limit=fetch_limit)
    if not args.all_accounts:
        users = [
            user
            for user in users
            if user.get("accountType", "") == "atlassian"
            and user.get("active", True)
            and (user.get("displayName") or "").strip()
            and user.get("displayName") != "Former user"
            and user.get("accountId")
        ]
    users.sort(key=lambda u: str(u.get("displayName") or "").lower())
    users = users[: args.limit]

    if args.json:
        out_json(users)
        return 0
    out_rows(
        ["NAME", "ACCOUNT ID", "EMAIL"],
        [
            (
                truncate(user.get("displayName"), 30),
                user.get("accountId") or "",
                user.get("emailAddress") or "",
            )
            for user in users
        ],
    )
    print(f"\n{len(users)}명")
    return 0


def cmd_jira_daily(cli: AtlassianClient, args: argparse.Namespace) -> int:
    date_str = _validate_date_or_today(args.date)
    user = _resolve_user(cli, args.user)
    account_id = str(user.get("accountId") or "")
    if not account_id:
        raise ValueError(f"대상 사용자의 accountId를 확인할 수 없습니다: {args.user}")

    jql = f"worklogAuthor = '{account_id}' AND worklogDate = '{date_str}'"
    issue_keys = _issue_keys_for_jql(cli, jql)
    rows = core.build_daily_rows(_pairs_for_keys(cli, issue_keys), account_id, date_str)
    summary = core.summarize_daily(rows)
    duplicate_started = summary["duplicate_started"]

    payload = {
        "date": date_str,
        "user": {
            "displayName": user.get("displayName"),
            "accountId": account_id,
            "emailAddress": user.get("emailAddress"),
        },
        "count": len(rows),
        "total_seconds": summary["total_seconds"],
        "total_hours": round(summary["total_hours"], 4),
        "in_range": summary["in_range"],
        "target_range": summary["target_range"],
        "duplicate_started": duplicate_started,
        "rows": _public_rows(rows),
    }

    if args.json:
        out_json(payload)
    else:
        print(f"[{date_str}] {user.get('displayName') or account_id} 의 Worklog\n")
        table_rows = []
        for row in rows:
            flag = "중복" if row["started"] in duplicate_started else ""
            table_rows.append(
                (
                    row["issueKey"],
                    row["worklogId"],
                    row["started"],
                    row["timeSpent"],
                    truncate(row["authorDisplayName"], 12),
                    truncate(row["commentText"], 50),
                    flag,
                )
            )
        out_rows(
            ["ISSUE", "WORKLOG", "STARTED", "SPENT", "AUTHOR", "COMMENT", "FLAG"],
            table_rows,
        )
        print(f"\n{len(rows)}건, 전체합계시간: {summary['total_hours']:.2f} h")
        if not summary["in_range"]:
            warn(
                "[경고] 전체합계시간이 8.00~9.00시간 범위를 벗어났습니다 "
                f"({summary['total_hours']:.2f} h)."
            )
        if duplicate_started:
            for started, ids in duplicate_started.items():
                warn(f"[경고] 중복 시작 시간: {started} → worklog {', '.join(ids)}")

    if args.strict and (not summary["in_range"] or summary["has_duplicates"]):
        return 1
    return 0


def cmd_jira_weekly_draft(cli: AtlassianClient, args: argparse.Namespace) -> int:
    date_str = _validate_date_or_today(args.date)
    user = _resolve_user(cli, args.user)
    account_id = str(user.get("accountId") or "")
    if not account_id:
        raise ValueError(f"대상 사용자의 accountId를 확인할 수 없습니다: {args.user}")

    bounds = core.week_bounds(date_str)
    jql = (
        f"worklogAuthor = '{account_id}' "
        f"AND worklogDate >= '{bounds['start_week1'].isoformat()}' "
        f"AND worklogDate <= '{bounds['end_week2'].isoformat()}'"
    )
    issue_keys = _issue_keys_for_jql(cli, jql)
    rows = core.build_weekly_draft_rows(
        _pairs_for_keys(cli, issue_keys), account_id, date_str
    )

    output_dir = Path(args.output_dir) if args.output_dir else DEFAULT_OUTPUT_DIR
    output_path = output_dir / f"{date_str}.xlsx"
    written = False
    if not args.dry_run:
        core.write_weekly_excel(rows, output_path)
        written = True

    payload = {
        "date": date_str,
        "user": {
            "displayName": user.get("displayName"),
            "accountId": account_id,
            "emailAddress": user.get("emailAddress"),
        },
        "range": {key: value.isoformat() for key, value in bounds.items()},
        "count": len(rows),
        "rows": rows,
        "output": str(output_path),
        "written": written,
        "dry_run": bool(args.dry_run),
    }

    if args.json:
        out_json(payload)
    else:
        print(
            f"[{date_str}] {user.get('displayName') or account_id} 주간업무초안 "
            f"({bounds['start_week1']} ~ {bounds['end_week2']})\n"
        )
        out_rows(
            ["주차", "업무내용", "작업날짜", "작성자"],
            [
                (
                    row.get("주차", ""),
                    truncate(row.get("업무내용", ""), 60),
                    row.get("작업날짜", ""),
                    row.get("작성자", ""),
                )
                for row in rows
            ],
        )
        print(f"\n{len(rows)}건")
        if written:
            print(f"저장: {output_path}")
        else:
            print("[DRY-RUN] 파일을 저장하지 않았습니다.")

    if args.open and written:
        try:
            core.open_path(output_path)
        except Exception as exc:
            warn(f"[안내] 파일을 열지 못했습니다: {output_path} ({exc})")
    elif args.open and not written:
        warn("[안내] --dry-run 에서는 --open 을 무시합니다.")
    return 0


def cmd_jira_add_work_item(cli: AtlassianClient, args: argparse.Namespace) -> int:
    me = _resolve_user(cli, "me")
    assignee = _resolve_optional_user(cli, args.assignee, default=me)
    reporter = _resolve_optional_user(cli, args.reporter, default=me)
    start_date = core.validate_date_str(args.start) if args.start else date.today().isoformat()
    due_date = core.validate_date_str(args.due) if args.due else None

    targets = _split_targets(args.column)
    create_result = cli.jira_create_issue(
        args.project,
        args.summary,
        issue_type=args.type,
        description=args.description,
        assignee_account_id=(assignee or {}).get("accountId"),
        reporter_account_id=(reporter or {}).get("accountId"),
        start_date=start_date,
        due_date=due_date,
        labels=_split_targets(args.labels) or None,
        parent_key=args.parent,
        dry_run=not args.apply,
    )

    if not args.apply:
        result = dict(create_result)
        if targets:
            result["planned_transition"] = targets
        if args.json:
            out_json(result)
        else:
            print("[DRY-RUN] 실제 변경 없음 — 실행하려면 --apply 를 추가하세요.")
            print(f"POST {create_result.get('url')}")
            out_json(create_result.get("payload"))
            if targets:
                print(f"생성 후 상태 전이 대상: {', '.join(targets)}")
        return 0

    issue_key = str(create_result.get("key") or "")
    transition_result: dict[str, Any] | None = None
    exit_code = 0
    if targets and issue_key:
        try:
            transition_result = cli.jira_transition(
                issue_key, targets, dry_run=False
            )
        except AtlassianError as exc:
            exit_code = 1
            transition_result = {"error": str(exc), "targets": targets}
            warn(f"[경고] Work Item은 생성되었지만 상태 전이에 실패했습니다: {exc}")

    result = {
        "ok": not (transition_result and "error" in transition_result),
        "issue": issue_key,
        "summary": args.summary,
        "project": args.project,
        "transition": transition_result,
    }
    if args.json:
        out_json(result)
    else:
        print(f"Work Item 생성 완료: {issue_key} — {args.summary}")
        if transition_result:
            if "error" in transition_result:
                print(f"상태 전이: 실패 ({transition_result['error']})")
            else:
                print(f"상태 전이: {transition_result.get('to')}")
    return exit_code


# ─── Confluence: MD/PPTX 내보내기 ─────────────────────────────────────────────

_WEEKLY_MODULE: Any = None


def _weekly_export_module():
    """``weekly/weekly.py`` 를 GUI를 띄우지 않고 모듈로 로드한다.

    MD 변환/PPTX 생성 로직을 GUI와 100% 동일하게 재사용하기 위함이다.
    """
    global _WEEKLY_MODULE
    if _WEEKLY_MODULE is not None:
        return _WEEKLY_MODULE

    path = DEFAULT_ROOT / "weekly" / "weekly.py"
    if not path.is_file():
        raise AtlassianError(f"Weekly 내보내기 모듈을 찾을 수 없습니다: {path}")
    spec = importlib.util.spec_from_file_location("_jira_worklog_weekly", path)
    if spec is None or spec.loader is None:
        raise AtlassianError(f"Weekly 모듈을 로드할 수 없습니다: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise AtlassianError(
            f"Weekly 모듈을 로드할 수 없습니다: {path} ({exc})"
        ) from exc
    _WEEKLY_MODULE = module
    return module


def _limit_posts(posts: list[dict], limit: int) -> list[dict]:
    return posts[:limit] if limit and limit > 0 else posts


def _posts_for_export(
    cli: AtlassianClient, weekly: Any, args: argparse.Namespace
) -> list[dict]:
    if args.ids and args.all:
        raise ValueError("--id 와 --all 은 함께 사용할 수 없습니다.")

    if args.ids:
        posts: list[dict] = []
        missing: list[str] = []
        for post_id in args.ids:
            page = cli.confluence_page(post_id, body=False)
            if page is None:
                missing.append(str(post_id))
            else:
                posts.append(page)
        if missing:
            raise ValueError(f"블로그/페이지를 찾을 수 없습니다: {', '.join(missing)}")
        return _limit_posts(posts, args.limit)

    if args.all:
        if not args.space:
            raise ValueError("--all 을 사용하려면 --space 가 필요합니다.")
        posts = list(weekly.fetch_blogposts(cli.session, args.space))
        return _limit_posts(posts, args.limit)

    raise ValueError(
        "--id <게시물ID> 를 하나 이상 주거나, --space <KEY> --all 로 전체를 지정하세요."
    )


def cmd_conf_export(cli: AtlassianClient, args: argparse.Namespace) -> int:
    weekly = _weekly_export_module()
    # weekly.py 는 기본 사이트 상수를 갖고 있으므로, --site 로 다른 사이트를
    # 지정한 경우에도 같은 사이트를 바라보도록 맞춘다.
    weekly.CONFLUENCE_BASE = f"{cli.site}/wiki/rest/api/"
    weekly.CONFLUENCE_V2_BASE = f"{cli.site}/wiki/api/v2/"
    posts = _posts_for_export(cli, weekly, args)

    output_dir = Path(args.output_dir) if args.output_dir else DEFAULT_WEEKLY_OUTPUT_DIR
    output_dir.mkdir(parents=True, exist_ok=True)

    saved: list[dict[str, str]] = []
    failed: list[dict[str, str]] = []
    for post in posts:
        post_id = str(post.get("id") or "")
        title = str(post.get("title") or f"untitled_{post_id}")
        try:
            html = weekly.fetch_blogpost_content(cli.session, post_id)
            md_body = weekly.confluence_storage_to_md(html)
            filename = weekly.sanitize_filename(title)

            if args.format == "pptx":
                presentation = weekly._create_post_pptx(title, md_body)
                out_path = output_dir / f"{filename}.pptx"
                presentation.save(str(out_path))
            else:
                out_path = output_dir / f"{filename}.md"
                out_path.write_text(
                    f"# {title}\n\n{md_body}\n", encoding="utf-8"
                )
            saved.append(
                {"id": post_id, "title": title, "path": str(out_path)}
            )
        except Exception as exc:  # 개별 실패는 나머지 항목을 막지 않는다.
            failed.append({"id": post_id, "title": title, "error": str(exc)})

    payload = {
        "format": args.format,
        "output_dir": str(output_dir),
        "requested": len(posts),
        "saved": saved,
        "failed": failed,
    }
    if args.json:
        out_json(payload)
    else:
        for item in saved:
            print(f"저장: {item['path']}")
        for item in failed:
            warn(f"[실패] {item['title']} ({item['id']}): {item['error']}")
        print(f"\n{len(saved)}개 저장, {len(failed)}개 실패 → {output_dir}")

    if args.open:
        for item in saved:
            try:
                core.open_path(item["path"])
            except Exception as exc:
                warn(f"[안내] 파일을 열지 못했습니다: {item['path']} ({exc})")

    return 1 if failed else 0


def cmd_conf_open_output(_cli: Any, args: argparse.Namespace) -> int:
    output_dir = Path(args.dir) if args.dir else DEFAULT_WEEKLY_OUTPUT_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        core.open_path(output_dir)
    except Exception as exc:
        warn(f"[오류] 폴더를 열 수 없습니다: {output_dir} ({exc})")
        return 1
    print(f"열기: {output_dir}")
    return 0


# ─── 파서 등록 ────────────────────────────────────────────────────────────────

def register_commands(
    subparsers: Any,
    jira_parser: argparse.ArgumentParser,
    conf_parser: argparse.ArgumentParser,
) -> None:
    """``atlassian_cli.build_parser`` 가 호출하는 확장 명령 등록 진입점."""

    # auth ---------------------------------------------------------------
    auth = subparsers.add_parser(
        "auth", help="Jira API 인증 정보 설정/확인 (GUI의 Jira Member Adder)"
    )
    auth_sub = auth.add_subparsers(dest="auth_cmd", required=True)

    sp = auth_sub.add_parser("set", help="이메일/토큰을 저장 (저장 전 연결 검증)")
    sp.add_argument("--email", default=None, help="Jira API 이메일 (생략 시 입력 프롬프트)")
    sp.add_argument(
        "--token",
        default=None,
        help="Jira API 토큰 (생략 시 안전한 getpass 프롬프트, 셸 히스토리 노출 주의)",
    )
    sp.set_defaults(func=cmd_auth_set, needs_client=False)

    sp = auth_sub.add_parser("status", help="저장된 인증 정보와 연결 상태 확인")
    sp.set_defaults(func=cmd_auth_status, needs_client=False)

    # config -------------------------------------------------------------
    config = subparsers.add_parser(
        "config", help="로컬 UI 설정(ui_prefs.json) 조회/변경"
    )
    config_sub = config.add_subparsers(dest="config_cmd", required=True)

    sp = config_sub.add_parser("show", help="현재 설정과 글자 크기 확인")
    sp.set_defaults(func=cmd_config_show, needs_client=False)

    sp = config_sub.add_parser(
        "font-scale", help="GUI 글자 크기(80~250%%)를 ui_prefs.json 에 저장"
    )
    sp.add_argument(
        "percent",
        nargs="?",
        default=None,
        help="예: 150 또는 150%% (생략 시 현재 값만 표시)",
    )
    sp.set_defaults(func=cmd_config_font_scale, needs_client=False)

    # jira 확장 ----------------------------------------------------------
    sp = jira_parser.add_parser("users", help="Jira 사용자 목록 (이름/accountId/이메일)")
    sp.add_argument("--query", default="", help="이름/이메일 일부로 검색")
    sp.add_argument("--limit", type=int, default=200)
    sp.add_argument(
        "--all-accounts",
        dest="all_accounts",
        action="store_true",
        help="비활성/앱 계정도 포함 (기본: 활성 atlassian 사용자만)",
    )
    sp.set_defaults(func=cmd_jira_users)

    sp = jira_parser.add_parser(
        "daily", help="특정 날짜/대상자의 Worklog 조회 (GUI 조회 버튼과 동일)"
    )
    sp.add_argument("--date", default=None, help="YYYY-MM-DD (기본: 오늘)")
    sp.add_argument(
        "--user",
        default="me",
        help="me | 이메일 | accountId | 이름 일부 (기본: me)",
    )
    sp.add_argument(
        "--strict",
        action="store_true",
        help="합계가 8~9시간을 벗어나거나 중복 시작이 있으면 종료코드 1",
    )
    sp.set_defaults(func=cmd_jira_daily)

    sp = jira_parser.add_parser(
        "weekly-draft",
        aliases=["weekly-excel"],
        help="주간업무초안 엑셀 생성 (GUI 주간업무초안 버튼과 동일)",
    )
    sp.add_argument("--date", default=None, help="기준 날짜 YYYY-MM-DD (기본: 오늘)")
    sp.add_argument(
        "--user",
        default="me",
        help="me | 이메일 | accountId | 이름 일부 (기본: me)",
    )
    sp.add_argument(
        "--output-dir",
        dest="output_dir",
        default=None,
        help=f"저장 폴더 (기본: {DEFAULT_OUTPUT_DIR})",
    )
    sp.add_argument("--dry-run", action="store_true", help="엑셀 파일을 저장하지 않고 내용만 출력")
    sp.add_argument("--open", action="store_true", help="생성한 엑셀 파일을 기본 프로그램으로 열기")
    sp.set_defaults(func=cmd_jira_weekly_draft)

    sp = jira_parser.add_parser(
        "add-work-item",
        aliases=["create-work-item"],
        help="Work Item 생성 후 상태 전이 (GUI Add Work Item 과 동일, 기본 dry-run)",
    )
    sp.add_argument("--project", required=True, help="프로젝트 KEY (GUI의 Space)")
    sp.add_argument("--summary", required=True, help="Work Item 제목 (GUI의 Name)")
    sp.add_argument("--type", default="작업", help="이슈 유형 (기본: 작업)")
    sp.add_argument("--description", default=None)
    sp.add_argument(
        "--assignee",
        default="me",
        help="accountId/이메일/이름/me/none (기본: me)",
    )
    sp.add_argument(
        "--reporter",
        default="me",
        help="accountId/이메일/이름/me/none (기본: me)",
    )
    sp.add_argument("--start", default=None, help="시작일 YYYY-MM-DD (기본: 오늘)")
    sp.add_argument("--due", default=None, help="마감일 YYYY-MM-DD")
    sp.add_argument("--labels", default=None, help="쉼표 구분 라벨")
    sp.add_argument("--parent", default=None, help="상위 이슈 키")
    sp.add_argument(
        "--column",
        default=None,
        help="생성 후 이동할 상태명 (쉼표 구분 후보, 예: 'In Progress')",
    )
    sp.add_argument("--apply", action="store_true", help="실제 생성/전이")
    sp.set_defaults(func=cmd_jira_add_work_item)

    # conf 확장 ----------------------------------------------------------
    sp = conf_parser.add_parser(
        "export",
        help="블로그/페이지를 MD 또는 PPTX 로 저장 (GUI Weekly 내보내기와 동일)",
    )
    sp.add_argument("--space", default=None, help="Space KEY (--all 사용 시 필수)")
    sp.add_argument(
        "--id",
        dest="ids",
        action="append",
        default=None,
        help="내보낼 블로그/페이지 ID (여러 번 지정 가능)",
    )
    sp.add_argument("--all", action="store_true", help="Space 의 블로그 전체")
    sp.add_argument("--format", choices=["md", "pptx"], default="md")
    sp.add_argument(
        "--output-dir",
        dest="output_dir",
        default=None,
        help=f"저장 폴더 (기본: {DEFAULT_WEEKLY_OUTPUT_DIR})",
    )
    sp.add_argument("--limit", type=int, default=0, help="최대 개수 (0=전체)")
    sp.add_argument("--open", action="store_true", help="저장한 파일을 기본 프로그램으로 열기")
    sp.set_defaults(func=cmd_conf_export)

    sp = conf_parser.add_parser(
        "open-output", help="Weekly 내보내기 출력 폴더 열기 (GUI 출력폴더열기)"
    )
    sp.add_argument("--dir", default=None, help="폴더 경로 (기본: weekly/output)")
    sp.set_defaults(func=cmd_conf_open_output)
