import threading
import calendar
import json
import math
import re

import requests
from requests.auth import HTTPBasicAuth
import pandas as pd
from datetime import datetime, date
from pathlib import Path
import sys
import subprocess

import tkinter as tk
from tkinter import ttk, messagebox, filedialog, font as tkfont

from worklog_core import (
    build_weekly_draft_rows,
    extract_comment_text,
    format_started_kor,
    open_path,
    week_bounds,
    write_weekly_excel,
)

# ---------------------------------------------------------------------------
# Flat modern ttk theme + 시스템 폰트 통일
# 모든 위젯 폰트는 OS 시스템 폰트(TkDefaultFont 패밀리)에서 파생된
# App* 네임드 폰트만 사용한다. ("", 9) / "TkDefaultFont" 혼용 금지.
# ---------------------------------------------------------------------------
APP_BG = "#f3f4f6"
APP_CARD_BG = "#ffffff"
APP_BORDER = "#e5e7eb"
APP_TEXT = "#1f2937"
APP_MUTED = "#6b7280"
APP_ACCENT = "#059669"
APP_ACCENT_DARK = "#047857"
APP_ACCENT_BG = "#d1fae5"
APP_ACCENT_FG = "#065f46"
APP_BTN_BG = "#e5e7eb"
APP_BTN_BG_ACTIVE = "#d1d5db"
APP_DANGER = "#ef4444"
APP_DANGER_DARK = "#dc2626"


def _normalize_font_family(family: str, root=None) -> str:
    """웨이트 서픽스(Medium 등)가 붙은 패밀리명을 정규화한다.

    예: "Noto Sans KR Medium" -> "Noto Sans KR".
    서픽스형 패밀리는 Tk에서 -weight bold가 무시되므로, 베이스 패밀리로
    바꿔야 bold/normal을 제대로 표현할 수 있다.
    """
    base = (family or "").strip()
    suffixes = {"thin", "extralight", "light", "regular", "book", "roman",
                "medium", "semibold", "demibold", "bold", "black", "heavy"}
    parts = base.split()
    while len(parts) > 1 and parts[-1].lower() in suffixes:
        parts.pop()
    candidate = " ".join(parts)
    if candidate and candidate.lower() != base.lower():
        try:
            fams = tkfont.families(root) if root is not None else tkfont.families()
            if candidate in set(fams):
                return candidate
        except Exception:
            pass
    return base


def _get_system_font_family(root=None) -> str:
    """OS 시스템 폰트 패밀리명을 반환한다 (실패 시 Segoe UI)."""
    try:
        if root is not None:
            raw = tkfont.nametofont("TkDefaultFont", root).actual("family")
        else:
            raw = tkfont.nametofont("TkDefaultFont").actual("family")
        return _normalize_font_family(raw, root)
    except Exception:
        return "Segoe UI"


# 네임드 폰트 영구 참조 보관소.
# tkinter Font 객체가 GC되면 Tcl 폰트까지 함께 삭제되므로 반드시 보관해야 한다.
_APP_FONTS: dict = {}


# ---------------------------------------------------------------------------
# 글꼴 크기(화면 배율) 설정
#   앱 전체 폰트는 App* 네임드 폰트만 사용하므로, 배율(font_scale)을 바꾸면
#   네임드 폰트 크기와 ttk 지표(padding / rowheight 등)를 함께 다시 계산해
#   전체 UI(메인 창 + 팝업)를 즉시 갱신할 수 있다.
#   100% = 기존 크기, 기본값은 150%(기존 대비 1.5배).
# ---------------------------------------------------------------------------
DEFAULT_FONT_SCALE = 1.5
MIN_FONT_SCALE = 0.8
MAX_FONT_SCALE = 2.5
FONT_SCALE_STEP = 0.1
# 콤보박스에 노출하는 배율 후보(%)
FONT_SCALE_CHOICES = list(range(80, 251, 10))

# 기준(100%) 폰트 크기(pt)
BASE_FONT_SIZES = {
    "AppDefault": 10,
    "AppBold": 10,
    "AppSmall": 9,
    "AppSmallBold": 9,
    "AppTiny": 8,
    "AppSubtitle": 11,
    "AppTitle": 14,
    "AppLarge": 16,
}
BOLD_FONT_NAMES = {"AppBold", "AppSmallBold", "AppSubtitle", "AppTitle", "AppLarge"}

# 기준(100%) 창 크기 / 최소 크기 (px)
BASE_WINDOW_SIZE = (1000, 300)
BASE_WINDOW_MIN_SIZE = (600, 280)

# 사용자 설정 저장 파일 (앱 폴더 기준, git 추적 제외)
PREFS_FILENAME = "ui_prefs.json"

# 현재 배율 (100% = 1.0). 시작 시 ui_prefs.json 에서 복원한다.
_app_font_scale = DEFAULT_FONT_SCALE


def _clamp_scale(scale) -> float:
    """배율 값을 허용 범위로 제한한다."""
    try:
        value = float(scale)
    except (TypeError, ValueError):
        return DEFAULT_FONT_SCALE
    return max(MIN_FONT_SCALE, min(MAX_FONT_SCALE, value))


def _px(value, scale=None) -> int:
    """기준(100%) 픽셀 치수를 현재 배율에 맞게 변환한다."""
    s = _app_font_scale if scale is None else scale
    return max(1, int(math.floor(float(value) * s + 0.5)))


def _scaled_font_size(base_size, scale=None) -> int:
    """기준(100%) 폰트 크기(pt)를 현재 배율에 맞게 변환한다."""
    s = _app_font_scale if scale is None else scale
    return max(7, int(math.floor(float(base_size) * s + 0.5)))


def _prefs_path() -> Path:
    return Path(__file__).resolve().parent / PREFS_FILENAME


def load_font_scale() -> float:
    """저장된 글꼴 배율을 읽는다. 없거나 손상되면 기본값(150%)을 쓴다."""
    try:
        data = json.loads(_prefs_path().read_text(encoding="utf-8"))
        return _clamp_scale(data.get("font_scale", DEFAULT_FONT_SCALE))
    except Exception:
        return DEFAULT_FONT_SCALE


def save_font_scale(scale) -> None:
    """글꼴 배율을 ui_prefs.json 에 저장한다 (다른 설정은 보존)."""
    try:
        path = _prefs_path()
        data = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        if not isinstance(data, dict):
            data = {}
        data["font_scale"] = round(_clamp_scale(scale), 3)
        path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    except Exception:
        pass


def _scaled_dialog_size(win, base_w, base_h):
    """팝업 크기를 배율에 맞게 변환하되 화면 크기를 넘지 않도록 제한한다."""
    width = min(_px(base_w), max(320, win.winfo_screenwidth() - 60))
    height = min(_px(base_h), max(240, win.winfo_screenheight() - 120))
    return width, height


def _reapply_treeview_scale(widget, scale=None) -> None:
    """Treeview 컬럼 폭/최소폭을 배율에 맞춰 다시 적용한다.

    최초 호출 시점의 폭을 기준값으로 위젯에 기억해 두므로, 배율을 여러 번
    바꿔도 폭이 누적해서 커지거나 작아지지 않는다.
    """
    s = _app_font_scale if scale is None else scale
    stack = [widget]
    while stack:
        node = stack.pop()
        try:
            children = node.winfo_children()
        except Exception:
            children = []
        stack.extend(children)
        if not isinstance(node, ttk.Treeview):
            continue
        try:
            columns = node["columns"]
        except Exception:
            continue
        base = getattr(node, "_base_col_widths", None)
        if not base:
            base = {}
            for col in columns:
                base[col] = (
                    int(node.column(col, "width")),
                    int(node.column(col, "minwidth")),
                )
            node._base_col_widths = base
        for col, (base_width, base_minwidth) in base.items():
            try:
                node.column(
                    col,
                    width=max(24, _px(base_width, s)),
                    minwidth=max(20, _px(base_minwidth, s)),
                )
            except tk.TclError:
                pass


def _ensure_named_font(name: str, family: str, size: int, weight: str = "normal"):
    if name in _APP_FONTS:
        try:
            _APP_FONTS[name].configure(family=family, size=size, weight=weight)
        except Exception:
            pass
        return _APP_FONTS[name]
    try:
        f = tkfont.nametofont(name)
        f.configure(family=family, size=size, weight=weight)
        _APP_FONTS[name] = f
        return f
    except Exception:
        f = tkfont.Font(name=name, family=family, size=size, weight=weight)
        _APP_FONTS[name] = f
        return f


def setup_modern_ttk_style(root, scale=None) -> str:
    """clam 기반 flat modern 스타일을 적용하고 시스템 폰트를 통일한다.

    Args:
        root: Tk 루트(또는 Toplevel).
        scale: 적용할 글꼴 배율(1.0 = 100%). 생략하면 현재 배율을 사용한다.
            이미 만들어진 위젯에도 즉시 반영되므로 런타임 배율 변경에
            그대로 다시 호출할 수 있다.

    Returns:
        확정된 시스템 폰트 패밀리명.
    """
    if scale is None:
        scale = _app_font_scale

    family = _get_system_font_family(root)

    # 시스템 폰트 기반 네임드 폰트 (앱 전체가 이것만 사용)
    for name, base_size in BASE_FONT_SIZES.items():
        weight = "bold" if name in BOLD_FONT_NAMES else "normal"
        _ensure_named_font(name, family, _scaled_font_size(base_size, scale), weight)

    # 폰트가 지정되지 않은 모든 위젯의 기본값 = 시스템 폰트
    try:
        root.option_add("*Font", "AppDefault")
    except Exception:
        pass

    root.configure(bg=APP_BG)

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass

    # 배율이 적용된 지표값 (100% 기준 px * scale)
    pad_button = (_px(10, scale), _px(6, scale))
    pad_primary = (_px(12, scale), _px(6, scale))
    pad_field = _px(4, scale)
    row_height = _px(24, scale)

    # 기본 컨테이너 / 라벨 (flat)
    style.configure("TFrame", background=APP_BG, borderwidth=0)
    style.configure("Card.TFrame", background=APP_CARD_BG, borderwidth=1,
                    relief="solid", bordercolor=APP_BORDER)
    style.configure("TLabel", background=APP_BG, foreground=APP_TEXT, font="AppDefault")
    style.configure("Card.TLabel", background=APP_CARD_BG, foreground=APP_TEXT, font="AppDefault")
    style.configure("Title.TLabel", background=APP_BG, foreground=APP_ACCENT, font="AppTitle")
    style.configure("Subtitle.TLabel", background=APP_CARD_BG, foreground=APP_TEXT, font="AppSubtitle")
    style.configure("Muted.TLabel", background=APP_BG, foreground=APP_MUTED, font="AppDefault")
    style.configure("CardMuted.TLabel", background=APP_CARD_BG, foreground=APP_MUTED, font="AppTiny")

    # 버튼 (flat, 테두리 없음)
    style.configure("TButton", background=APP_BTN_BG, foreground=APP_TEXT,
                    borderwidth=0, relief="flat", focusthickness=0, focuscolor="none",
                    padding=pad_button, font="AppDefault")
    style.map("TButton",
              background=[("active", APP_BTN_BG_ACTIVE), ("disabled", APP_BG)],
              foreground=[("disabled", "#9ca3af")])
    style.configure("Primary.TButton", background=APP_ACCENT, foreground="#ffffff",
                    borderwidth=0, relief="flat", focusthickness=0, focuscolor="none",
                    padding=pad_primary, font="AppBold")
    style.map("Primary.TButton",
              background=[("active", APP_ACCENT_DARK), ("disabled", APP_BG)],
              foreground=[("disabled", "#9ca3af")])
    style.configure("Danger.TButton", background=APP_DANGER, foreground="#ffffff",
                    borderwidth=0, relief="flat", focusthickness=0, focuscolor="none",
                    padding=pad_primary, font="AppBold")
    style.map("Danger.TButton",
              background=[("active", APP_DANGER_DARK), ("disabled", APP_BG)],
              foreground=[("disabled", "#9ca3af")])

    # 입력 위젯 (flat solid 1px)
    style.configure("TEntry", fieldbackground=APP_CARD_BG, background=APP_CARD_BG,
                    foreground=APP_TEXT, insertcolor=APP_TEXT,
                    borderwidth=1, relief="solid", bordercolor=APP_BORDER,
                    padding=pad_field, font="AppDefault")
    style.map("TEntry", bordercolor=[("focus", APP_ACCENT)])
    style.configure("TCombobox", fieldbackground=APP_CARD_BG, background=APP_BTN_BG,
                    foreground=APP_TEXT, selectbackground=APP_ACCENT_BG,
                    selectforeground=APP_ACCENT_FG,
                    borderwidth=1, relief="solid", bordercolor=APP_BORDER,
                    padding=pad_field, font="AppDefault", arrowsize=_px(14, scale))
    style.map("TCombobox",
              fieldbackground=[("readonly", APP_CARD_BG), ("disabled", APP_BG)],
              foreground=[("disabled", "#9ca3af")],
              bordercolor=[("focus", APP_ACCENT)])
    try:
        root.option_add("*TCombobox*Listbox.background", APP_CARD_BG)
        root.option_add("*TCombobox*Listbox.foreground", APP_TEXT)
        root.option_add("*TCombobox*Listbox.selectBackground", APP_ACCENT_BG)
        root.option_add("*TCombobox*Listbox.selectForeground", APP_ACCENT_FG)
        root.option_add("*TCombobox*Listbox.font", "AppDefault")
    except Exception:
        pass
    style.configure("TSpinbox", fieldbackground=APP_CARD_BG, background=APP_CARD_BG,
                    foreground=APP_TEXT, insertcolor=APP_TEXT,
                    borderwidth=1, relief="solid", bordercolor=APP_BORDER,
                    padding=pad_field, font="AppLarge", arrowsize=_px(12, scale))

    # Treeview (flat 헤더 + 넓은 행간)
    style.configure("Treeview", background=APP_CARD_BG, fieldbackground=APP_CARD_BG,
                    foreground=APP_TEXT, font="AppDefault", rowheight=row_height,
                    borderwidth=0, relief="flat")
    style.configure("Treeview.Heading", background=APP_BG, foreground="#374151",
                    font="AppBold", relief="flat", borderwidth=0, padding=_px(6, scale))
    style.map("Treeview.Heading", background=[("active", APP_BTN_BG_ACTIVE)])
    style.map("Treeview",
              background=[("selected", APP_ACCENT_BG)],
              foreground=[("selected", APP_ACCENT_FG)])
    style.configure("TScrollbar", troughcolor=APP_BG, background="#d1d5db",
                    bordercolor=APP_BG, lightcolor="#d1d5db", darkcolor="#d1d5db",
                    arrowcolor="#4b5563", gripcount=0, arrowsize=_px(11, scale), relief="flat")

    # 달력 날짜 셀 (ttk 버튼 스타일)
    pad_calendar = _px(2, scale)
    style.configure("Calendar.TButton", background=APP_CARD_BG, foreground=APP_TEXT,
                    borderwidth=0, relief="flat", focusthickness=0, focuscolor="none",
                    padding=pad_calendar, font="AppSmall", anchor="center")
    style.map("Calendar.TButton", background=[("active", APP_BTN_BG_ACTIVE)])
    style.configure("CalendarSat.TButton", background=APP_CARD_BG, foreground="#2563eb",
                    borderwidth=0, relief="flat", focusthickness=0, focuscolor="none",
                    padding=pad_calendar, font="AppSmall", anchor="center")
    style.map("CalendarSat.TButton", background=[("active", "#dbeafe")])
    style.configure("CalendarSun.TButton", background=APP_CARD_BG, foreground="#dc2626",
                    borderwidth=0, relief="flat", focusthickness=0, focuscolor="none",
                    padding=pad_calendar, font="AppSmall", anchor="center")
    style.map("CalendarSun.TButton", background=[("active", "#fee2e2")])
    style.configure("CalendarSelected.TButton", background=APP_ACCENT, foreground="#ffffff",
                    borderwidth=0, relief="flat", focusthickness=0, focuscolor="none",
                    padding=pad_calendar, font="AppSmallBold", anchor="center")
    style.map("CalendarSelected.TButton", background=[("active", APP_ACCENT_DARK)])

    return family


BASE_URL = "https://higen-rnd.atlassian.net/rest/api/3/"
AGILE_BASE = "https://higen-rnd.atlassian.net/rest/agile/1.0/"

def fetch_projects(sess: requests.Session) -> list[dict]:
    r = sess.get(BASE_URL + "project", timeout=30)
    r.raise_for_status()
    return r.json()

def fetch_boards(sess: requests.Session) -> list[dict]:
    boards = []
    start = 0
    limit = 50
    while True:
        r = sess.get(
            AGILE_BASE + "board",
            params={"startAt": start, "maxResults": limit},
            timeout=30,
        )
        r.raise_for_status()
        data = r.json()
        results = data.get("values", [])
        boards.extend(results)
        if data.get("isLast", True):
            break
        start += limit
    return boards

def fetch_board_columns(sess: requests.Session, board_id: int) -> list[dict]:
    r = sess.get(
        AGILE_BASE + f"board/{board_id}/configuration",
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    return data.get("columnConfig", {}).get("columns", [])

def fetch_board_issues(sess: requests.Session, board_id: int) -> list[dict]:
    issues = []
    start = 0
    limit = 50
    while True:
        r = sess.get(
            AGILE_BASE + f"board/{board_id}/issue",
            params={"startAt": start, "maxResults": limit, "fields": "summary,status"},
            timeout=30,
        )
        r.raise_for_status()
        data = r.json()
        results = data.get("issues", []) or []
        issues.extend(results)
        total = data.get("total", len(issues))
        if start + len(results) >= total or not results:
            break
        start += len(results)
    return issues

def fetch_project_statuses(sess: requests.Session, project_key: str) -> list[dict]:
    """프로젝트의 고유 상태 목록을 반환한다. (보드 없는 business/next-gen 등 대응)

    GET /rest/api/3/project/{key}/statuses 응답에서 issueType별 statuses를 모아
    id 기준으로 중복 제거하고, 첫 등장 순서를 유지한다.
    각 원소는 {"id": status_id, "name": status_name} 형태이다.
    """
    r = sess.get(BASE_URL + f"project/{project_key}/statuses", timeout=30)
    r.raise_for_status()
    data = r.json()
    seen: dict[str, str] = {}
    ordered: list[dict] = []
    for issue_type in data if isinstance(data, list) else []:
        for st in issue_type.get("statuses", []) or []:
            sid = str(st.get("id", "")).strip()
            sname = str(st.get("name", "")).strip()
            if sid and sname and sid not in seen:
                seen[sid] = sname
                ordered.append({"id": sid, "name": sname})
    return ordered


def fetch_project_issues(sess: requests.Session, project_key: str) -> list[dict]:
    """POST /rest/api/3/search/jql 로 프로젝트 이슈를 조회한다.

    기존 GET /rest/api/3/search 는 Jira Cloud에서 410 Gone 으로 폐지되어
    항상 빈 목록을 반환했었다. (보드 없는 Space가 엉뚱한 보드 내용을
    보여주던 근본 원인 중 하나)
    nextPageToken 기반 페이지네이션을 따른다.
    """
    issues: list[dict] = []
    next_token = None
    url = BASE_URL + "search/jql"
    while True:
        payload: dict = {
            "jql": f"project = '{project_key}' ORDER BY key DESC",
            "fields": ["summary", "status"],
            "maxResults": 100,
        }
        if next_token:
            payload["nextPageToken"] = next_token
        r = sess.post(url, json=payload, timeout=30)
        r.raise_for_status()
        data = r.json()
        results = data.get("issues", []) or []
        issues.extend(results)
        next_token = data.get("nextPageToken")
        if not next_token:
            break
    return issues

def fetch_jira_users(sess: requests.Session) -> list:
    """
    Jira REST API에서 등록된 사용자 목록을 가져와 (displayName, accountId, emailAddress) 튜플 리스트로 반환한다.
    실제 사람 계정만 필터링하여 이름순으로 정렬한다.
    """
    users_url = BASE_URL + "users/search"
    start_at = 0
    max_results = 100
    all_users = []
    
    while True:
        try:
            r = sess.get(users_url, params={"startAt": start_at, "maxResults": max_results}, timeout=30)
            r.raise_for_status()
            data = r.json()
            if not data:
                break
            all_users.extend(data)
            if len(data) < max_results:
                break
            start_at += len(data)
        except Exception:
            break

    members = []
    for u in all_users:
        acct_type = u.get("accountType", "")
        is_active = u.get("active", True)
        display_name = (u.get("displayName") or "").strip()
        account_id = u.get("accountId", "")
        email = u.get("emailAddress", "")

        if acct_type == "atlassian" and is_active and display_name and display_name != "Former user" and account_id:
            members.append((display_name, account_id, email))

    members.sort(key=lambda x: x[0])
    return members

def read_text(path: str) -> str:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"파일이 없습니다: {path}")
    return p.read_text(encoding="utf-8").strip()

def load_members(path: str) -> list:
    """
    members.csv 파일을 읽어서 (이름, accountId, email) 튜플 리스트를 반환한다.
    파일 형식: 이름,accountId,email
    """
    p = Path(path)
    members = []
    if not p.exists():
        return members
    
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
        # 헤더(첫번째 행) 건너뛰기
        if lines:
            lines = lines[1:]
        for line in lines:
            if not line.strip() or line.strip().startswith("#"):
                continue
            parts = line.split(",")
            if len(parts) >= 3:
                name = parts[0].strip()
                aid = parts[1].strip()
                email = parts[2].strip()
                if name and aid and email:
                    members.append((name, aid, email))
            elif len(parts) >= 2:
                # Fallback for old CSV format (no email) - user must fix
                pass
    except Exception:
        pass
    return members

def get_session(user_email: str, api_token: str) -> requests.Session:
    s = requests.Session()
    s.auth = HTTPBasicAuth(user_email, api_token)
    s.headers.update({"Accept": "application/json", "Content-Type": "application/json"})
    return s

def get_myself(sess: requests.Session) -> dict:
    r = sess.get(BASE_URL + "myself", timeout=30)
    r.raise_for_status()
    return r.json()

def get_current_account_id(sess: requests.Session) -> str:
    return get_myself(sess).get("accountId", "")

def validate_date_str(date_str: str) -> str:
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
        return date_str
    except ValueError:
        raise ValueError("날짜 형식이 올바르지 않습니다. 예: 2025-09-17")

def enhanced_search_issue_keys(sess: requests.Session, jql: str, fields=None, page_size=100) -> list:
    if fields is None:
        fields = ["key"]
    all_keys = []
    next_token = None
    url = BASE_URL + "search/jql"
    while True:
        payload = {
            "jql": jql,
            "fields": fields,
            "maxResults": page_size
        }
        if next_token:
            payload["nextPageToken"] = next_token
        r = sess.post(url, json=payload, timeout=60)
        r.raise_for_status()
        data = r.json()
        issues = data.get("issues", []) or []
        all_keys.extend([it.get("key") for it in issues if it.get("key")])
        next_token = data.get("nextPageToken")
        if not next_token:
            break
    return sorted(set(all_keys))

def iter_issue_worklogs(sess: requests.Session, issue_key: str, page_size=100):
    url = f"{BASE_URL}issue/{issue_key}/worklog"
    start_at = 0
    while True:
        r = sess.get(url, params={"startAt": start_at, "maxResults": page_size}, timeout=60)
        r.raise_for_status()
        data = r.json()
        worklogs = data.get("worklogs", []) or []
        total = data.get("total", len(worklogs))
        for wl in worklogs:
            yield wl
        start_at += len(worklogs)
        if start_at >= total:
            break

def to_adf_comment(text: str) -> dict:
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": text or ""}
                ]
            }
        ]
    }

def update_worklog_remote(issue_key, worklog_id, time_spent, comment, started,
                         api_token=None, user_email=None):
    url = f"{BASE_URL}issue/{issue_key}/worklog/{worklog_id}"
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json"
    }
    data = {}
    if time_spent is not None:
        data["timeSpent"] = time_spent
    if comment is not None:
        data["comment"] = to_adf_comment(comment)
    if started:
        data["started"] = started
    if api_token is None:
        api_token = read_text("jira_api_token.txt")
    if user_email is None:
        raise ValueError("User email is required.")
    r = requests.put(
        url,
        auth=HTTPBasicAuth(user_email, api_token),
        headers=headers,
        json=data,
        timeout=30
    )
    r.raise_for_status()
    return r.json()

def add_worklog_remote(issue_key, time_spent, comment, started,
                       api_token=None, user_email=None):
    url = f"{BASE_URL}issue/{issue_key}/worklog"
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json"
    }
    data = {}
    if time_spent is not None:
        data["timeSpent"] = time_spent
    if comment is not None:
        data["comment"] = to_adf_comment(comment)
    if started:
        data["started"] = started
    if api_token is None:
        api_token = read_text("jira_api_token.txt")
    if user_email is None:
        raise ValueError("User email is required.")
    r = requests.post(
        url,
        auth=HTTPBasicAuth(user_email, api_token),
        headers=headers,
        json=data,
        timeout=30
    )
    r.raise_for_status()
    return r.json()

def delete_worklog_remote(issue_key, worklog_id, api_token=None, user_email=None):
    url = f"{BASE_URL}issue/{issue_key}/worklog/{worklog_id}"
    headers = {
        "Accept": "application/json",
    }
    if api_token is None:
        api_token = read_text("jira_api_token.txt")
    if user_email is None:
        raise ValueError("User email is required.")
    r = requests.delete(
        url,
        auth=HTTPBasicAuth(user_email, api_token),
        headers=headers,
        timeout=30,
    )
    r.raise_for_status()
    return True

def get_user_groups(sess: requests.Session, account_id: str) -> list[dict]:
    r = sess.get(
        BASE_URL + "user/groups",
        params={"accountId": account_id},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()

def create_issue_remote(project_key, summary, issuetype="작업", start_date=None,
                        due_date=None, assignee_account_id=None, reporter_account_id=None,
                        api_token=None, user_email=None):
    url = BASE_URL + "issue"
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    fields = {
        "project": {"key": project_key},
        "summary": summary,
        "issuetype": {"name": issuetype},
    }
    if start_date:
        fields["customfield_10015"] = start_date
    if due_date:
        fields["duedate"] = due_date
    if assignee_account_id:
        fields["assignee"] = {"accountId": assignee_account_id}
    if reporter_account_id:
        fields["reporter"] = {"accountId": reporter_account_id}
    data = {"fields": fields}
    if api_token is None:
        api_token = read_text("jira_api_token.txt")
    if user_email is None:
        raise ValueError("User email is required.")
    r = requests.post(
        url,
        auth=HTTPBasicAuth(user_email, api_token),
        headers=headers,
        json=data,
        timeout=30,
    )
    r.raise_for_status()
    return r.json()

def transition_issue_to_status(sess: requests.Session, issue_key: str, target_names: list) -> bool:
    url = BASE_URL + f"issue/{issue_key}/transitions"
    r = sess.get(url, timeout=30)
    r.raise_for_status()
    transitions = r.json().get("transitions", [])
    for t in transitions:
        to_status = t.get("to", {}).get("name", "")
        if to_status in target_names:
            tid = t["id"]
            sess.post(url, json={"transition": {"id": tid}}, timeout=30)
            return True
    return False

def fetch_issue_info_enhanced(sess: requests.Session, issue_key: str) -> dict:
    """
    Enhanced JQL 기반으로 특정 이슈의 주요 정보를 반환 (summary, status, assignee, updated 등)
    """
    url = BASE_URL + "search/jql"
    jql = f'key = "{issue_key}"'
    fields = ["project", "summary", "status", "assignee", "updated", "creator", "reporter", "startdate", "duedate", "description"]
    payload = {
        "jql": jql,
        "fields": fields,
        "maxResults": 1
    }
    r = sess.post(url, json=payload, timeout=45)
    r.raise_for_status()
    data = r.json()
    issues = data.get("issues", [])
    if not issues:
        return {}
    return issues[0].get("fields", {})

class DatePickerDialog(tk.Toplevel):
    def __init__(self, parent, initial_date=None, title="날짜 선택"):
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.configure(bg=APP_BG)
        
        # Center the dialog on parent
        width, height = _scaled_dialog_size(self, 320, 290)
        parent_x = parent.winfo_rootx()
        parent_y = parent.winfo_rooty()
        parent_w = parent.winfo_width()
        parent_h = parent.winfo_height()
        x = parent_x + (parent_w - width) // 2
        y = parent_y + (parent_h - height) // 2
        self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        
        if initial_date is None:
            initial_date = datetime.today().date()
        self.selected_date = initial_date
        self.current_year = initial_date.year
        self.current_month = initial_date.month
        
        self.result = None
        
        self._build_ui()
        
        self.bind("<Return>", lambda event: self._confirm())
        self.bind("<Escape>", lambda event: self.destroy())

    def _build_ui(self):
        # Header: Prev Month, Year/Month Label, Next Month
        header_frm = ttk.Frame(self, padding=5)
        header_frm.pack(fill=tk.X)
        
        self.btn_prev = ttk.Button(header_frm, text="<", width=3, command=self._prev_month)
        self.btn_prev.pack(side=tk.LEFT)
        
        self.lbl_month = ttk.Label(header_frm, text="", font="AppBold", anchor="center")
        self.lbl_month.pack(side=tk.LEFT, fill=tk.X, expand=True)
        
        self.btn_next = ttk.Button(header_frm, text=">", width=3, command=self._next_month)
        self.btn_next.pack(side=tk.RIGHT)
        
        # Days of the week headers
        week_frm = ttk.Frame(self, padding=2)
        week_frm.pack(fill=tk.X)
        
        for col in range(7):
            week_frm.columnconfigure(col, weight=1)
            
        days_headers = ["월", "화", "수", "목", "금", "토", "일"]
        for i, d in enumerate(days_headers):
            lbl = ttk.Label(week_frm, text=d, anchor="center", font="AppSmallBold")
            lbl.grid(row=0, column=i, padx=1, pady=1, sticky="nsew")
            if d == "토":
                lbl.configure(foreground="blue")
            elif d == "일":
                lbl.configure(foreground="red")
                
        # Calendar grid frame
        self.grid_frm = ttk.Frame(self, padding=2)
        self.grid_frm.pack(fill=tk.BOTH, expand=True)
        
        for col in range(7):
            self.grid_frm.columnconfigure(col, weight=1)
            
        self._draw_calendar()
        
        # Bottom buttons
        btn_frm = ttk.Frame(self, padding=5)
        btn_frm.pack(fill=tk.X)
        ttk.Button(btn_frm, text="선택", style="Primary.TButton", command=self._confirm).pack(side=tk.LEFT, padx=5, expand=True, fill=tk.X)
        ttk.Button(btn_frm, text="취소", command=self.destroy).pack(side=tk.RIGHT, padx=5, expand=True, fill=tk.X)
        
    def _draw_calendar(self):
        for widget in self.grid_frm.winfo_children():
            widget.destroy()
            
        self.lbl_month.config(text=f"{self.current_year}년 {self.current_month}월")
        
        cal = calendar.monthcalendar(self.current_year, self.current_month)
        
        # Configure row weights dynamically based on number of weeks in month
        for r_idx in range(len(cal)):
            self.grid_frm.rowconfigure(r_idx, weight=1)
            
        for r_idx, week in enumerate(cal):
            for c_idx, day in enumerate(week):
                if day == 0:
                    lbl = ttk.Label(self.grid_frm, text="")
                    lbl.grid(row=r_idx, column=c_idx, padx=1, pady=1, sticky="nsew")
                else:
                    is_selected = (
                        self.selected_date.year == self.current_year and
                        self.selected_date.month == self.current_month and
                        self.selected_date.day == day
                    )
                    if is_selected:
                        day_style = "CalendarSelected.TButton"
                    elif c_idx == 5:  # Saturday
                        day_style = "CalendarSat.TButton"
                    elif c_idx == 6:  # Sunday
                        day_style = "CalendarSun.TButton"
                    else:
                        day_style = "Calendar.TButton"
                    btn = ttk.Button(
                        self.grid_frm,
                        text=str(day),
                        style=day_style,
                        command=lambda d=day: self._select_day(d),
                    )
                    btn.bind("<Double-Button-1>", lambda event, d=day: self._on_day_double_click(d))
                    btn.grid(row=r_idx, column=c_idx, padx=1, pady=1, sticky="nsew")
                    
    def _select_day(self, day):
        self.selected_date = date(self.current_year, self.current_month, day)
        self._draw_calendar()
        
    def _on_day_double_click(self, day):
        self.selected_date = date(self.current_year, self.current_month, day)
        self._confirm()
        
    def _prev_month(self):
        if self.current_month == 1:
            self.current_month = 12
            self.current_year -= 1
        else:
            self.current_month -= 1
        self._draw_calendar()
        
    def _next_month(self):
        if self.current_month == 12:
            self.current_month = 1
            self.current_year += 1
        else:
            self.current_month += 1
        self._draw_calendar()
        
    def _confirm(self):
        self.result = self.selected_date
        self.destroy()


class TimePickerDialog(tk.Toplevel):
    def __init__(self, parent, initial_time=None, title="시간 선택"):
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.configure(bg=APP_BG)
        
        width, height = _scaled_dialog_size(self, 220, 180)
        parent_x = parent.winfo_rootx()
        parent_y = parent.winfo_rooty()
        parent_w = parent.winfo_width()
        parent_h = parent.winfo_height()
        x = parent_x + (parent_w - width) // 2
        y = parent_y + (parent_h - height) // 2
        self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        
        if initial_time is None:
            initial_time = datetime.now().time()
        self.selected_time = initial_time
        self.result = None
        
        self._build_ui()
        
        self.bind("<Return>", lambda event: self._confirm())
        self.bind("<Escape>", lambda event: self.destroy())
        
    def _build_ui(self):
        main_frm = ttk.Frame(self, padding=10)
        main_frm.pack(fill=tk.BOTH, expand=True)
        
        picker_frm = ttk.Frame(main_frm)
        picker_frm.pack(pady=5)
        
        # Spinbox for Hour
        self.sp_hour = ttk.Spinbox(
            picker_frm, 
            from_=0, to=23, 
            width=3, 
            format="%02.0f", 
            font="AppLarge",
            justify="center",
            wrap=True
        )
        self.sp_hour.pack(side=tk.LEFT, padx=5)
        self.sp_hour.set(f"{self.selected_time.hour:02d}")
        
        lbl_sep = ttk.Label(picker_frm, text=":", font="AppLarge")
        lbl_sep.pack(side=tk.LEFT, padx=2)
        
        # Spinbox for Minute
        self.sp_min = ttk.Spinbox(
            picker_frm,
            from_=0, to=59,
            width=3,
            format="%02.0f",
            font="AppLarge",
            justify="center",
            wrap=True
        )
        self.sp_min.pack(side=tk.LEFT, padx=5)
        self.sp_min.set(f"{self.selected_time.minute:02d}")
        
        # Quick offset buttons
        quick_frm = ttk.Frame(main_frm)
        quick_frm.pack(pady=5)
        
        for offset in [-30, -10, 10, 30]:
            lbl_sign = f"+{offset}" if offset > 0 else f"{offset}"
            btn = ttk.Button(quick_frm, text=lbl_sign, width=5, command=lambda o=offset: self._adjust_minutes(o))
            btn.pack(side=tk.LEFT, padx=2)
            
        # Bottom buttons
        btn_frm = ttk.Frame(main_frm)
        btn_frm.pack(fill=tk.X, pady=(10, 0))
        ttk.Button(btn_frm, text="선택", style="Primary.TButton", command=self._confirm).pack(side=tk.LEFT, padx=5, expand=True, fill=tk.X)
        ttk.Button(btn_frm, text="취소", command=self.destroy).pack(side=tk.RIGHT, padx=5, expand=True, fill=tk.X)
        
    def _adjust_minutes(self, offset):
        try:
            curr_h = int(self.sp_hour.get())
            curr_m = int(self.sp_min.get())
        except ValueError:
            curr_h = self.selected_time.hour
            curr_m = self.selected_time.minute
            
        total_m = curr_h * 60 + curr_m + offset
        total_m %= 1440
        
        new_h = total_m // 60
        new_m = total_m % 60
        
        self.sp_hour.set(f"{new_h:02d}")
        self.sp_min.set(f"{new_m:02d}")
        
    def _confirm(self):
        try:
            h = int(self.sp_hour.get())
            m = int(self.sp_min.get())
            if not (0 <= h <= 23 and 0 <= m <= 59):
                raise ValueError()
        except ValueError:
            messagebox.showerror("오류", "시간 값이 올바르지 않습니다.")
            return
            
        self.result = (h, m)
        self.destroy()


class EntryPopup(ttk.Entry):
    def __init__(self, parent, tree, iid, col_index, text, finish_edit_callback, **kw):
        super().__init__(parent, **kw)
        self.tree = tree
        self.iid = iid
        self.col_index = col_index
        self.finish_edit_callback = finish_edit_callback
        self.insert(0, text)
        self['exportselection'] = False
        self.focus_force()
        self.select_range(0, 'end')
        self.bind("<Return>", self.on_return)
        self.bind("<Escape>", self.on_esc)
        self.bind("<FocusOut>", self.on_focus_out)

    def on_return(self, event=None):
        self.finish_edit_callback(self.get(), self.iid, self.col_index)
        self.destroy()

    def on_esc(self, event=None):
        self.destroy()

    def on_focus_out(self, event=None):
        self.destroy()

class LogWorkDialog(tk.Toplevel):
    def __init__(self, parent, issue_key, on_created=None, initial_comment=""):
        super().__init__(parent)
        self.title(f"Log Work - {issue_key}")
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.configure(bg=APP_BG)

        width, height = _scaled_dialog_size(self, 430, 330)
        parent_x = parent.winfo_rootx()
        parent_y = parent.winfo_rooty()
        parent_w = parent.winfo_width()
        parent_h = parent.winfo_height()
        x = parent_x + (parent_w - width) // 2
        y = parent_y + (parent_h - height) // 2
        self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

        self._issue_key = issue_key
        self._on_created = on_created
        self._initial_comment = initial_comment
        self._started_datetime = datetime.now().astimezone()

        self.result = None

        self._build_ui()

        self.bind("<Escape>", lambda event: self.destroy())

    def _build_ui(self):
        frm = ttk.Frame(self, padding=(12, 12, 12, 12))
        frm.pack(fill=tk.BOTH, expand=True)

        issue_lbl = ttk.Label(frm, text=f"Issue: {self._issue_key}", font="AppBold")
        issue_lbl.pack(anchor=tk.W, pady=(0, 10))

        row1 = ttk.Frame(frm)
        row1.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(row1, text="Time spent:", width=13, anchor=tk.W).pack(side=tk.LEFT)
        self.entry_time_spent = ttk.Entry(row1, width=15)
        self.entry_time_spent.insert(0, "1h")
        self.entry_time_spent.pack(side=tk.LEFT, padx=(0, 5))
        ttk.Label(row1, text="(예: 2h, 1d 4h, 30m)", foreground="gray").pack(side=tk.LEFT)

        row2 = ttk.Frame(frm)
        row2.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(row2, text="Date started:", width=13, anchor=tk.W).pack(side=tk.LEFT)
        self.lbl_date = ttk.Label(row2, text=self._started_datetime.strftime("%Y-%m-%d %H:%M"), width=18)
        self.lbl_date.pack(side=tk.LEFT, padx=(0, 5))
        self.btn_pick_date = ttk.Button(row2, text="변경", command=self._pick_datetime, width=6)
        self.btn_pick_date.pack(side=tk.LEFT)

        ttk.Label(frm, text="Work description:").pack(anchor=tk.W, pady=(10, 2))
        self.txt_comment = tk.Text(frm, width=48, height=3, font="AppDefault",
                                   relief="flat", highlightthickness=1,
                                   highlightbackground=APP_BORDER, highlightcolor=APP_ACCENT,
                                   background=APP_CARD_BG, foreground=APP_TEXT)
        self.txt_comment.pack(fill=tk.X)
        if self._initial_comment:
            self.txt_comment.insert("1.0", self._initial_comment + " ")

        btn_frame = ttk.Frame(frm)
        btn_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        ttk.Button(btn_frame, text="Create", style="Primary.TButton", command=self._confirm).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(btn_frame, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)

    def _pick_datetime(self):
        dp = DatePickerDialog(self, initial_date=self._started_datetime.date(), title="시작 날짜 선택")
        self.wait_window(dp)
        if dp.result is None:
            return
        tp = TimePickerDialog(self, initial_time=self._started_datetime.time(), title="시작 시간 선택")
        self.wait_window(tp)
        if tp.result is None:
            return
        h, m = tp.result
        new_dt = datetime(dp.result.year, dp.result.month, dp.result.day, h, m)
        self._started_datetime = new_dt.astimezone()
        self.lbl_date.config(text=self._started_datetime.strftime("%Y-%m-%d %H:%M"))

    def _confirm(self):
        time_spent = self.entry_time_spent.get().strip()
        if not time_spent:
            messagebox.showerror("오류", "Time spent를 입력해주세요.", parent=self)
            return
        comment = self.txt_comment.get("1.0", tk.END).strip()
        started_str = self._started_datetime.strftime("%Y-%m-%dT%H:%M:%S.000%z")
        self.result = {
            "time_spent": time_spent,
            "comment": comment,
            "started": started_str,
        }
        self.destroy()

class AddWorkItemDialog(tk.Toplevel):
    def __init__(self, parent, project_key, current_user_name="", initial_name=""):
        super().__init__(parent)
        self.title(f"Add Work Item - {project_key}")
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.configure(bg=APP_BG)

        width, height = _scaled_dialog_size(self, 430, 260)
        parent_x = parent.winfo_rootx()
        parent_y = parent.winfo_rooty()
        parent_w = parent.winfo_width()
        parent_h = parent.winfo_height()
        x = parent_x + (parent_w - width) // 2
        y = parent_y + (parent_h - height) // 2
        self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

        self._project_key = project_key
        self._current_user_name = (current_user_name or "").strip()
        self._initial_name = initial_name
        self.result = None

        self._build_ui()

        self.bind("<Escape>", lambda event: self.destroy())

    def _build_ui(self):
        frm = ttk.Frame(self, padding=(12, 12, 12, 12))
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frm, text=f"Project: {self._project_key}", font="AppBold").pack(anchor=tk.W, pady=(0, 10))

        row1 = ttk.Frame(frm)
        row1.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(row1, text="Name:", width=13, anchor=tk.W).pack(side=tk.LEFT)
        self.entry_name = ttk.Entry(row1, width=40)
        self.entry_name.pack(side=tk.LEFT, fill=tk.X, expand=True)
        if self._initial_name:
            self.entry_name.insert(0, self._initial_name)

        row3 = ttk.Frame(frm)
        row3.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(row3, text="Start date:", width=13, anchor=tk.W).pack(side=tk.LEFT)
        self.lbl_start = ttk.Label(row3, text=date.today().isoformat(), width=15)
        self.lbl_start.pack(side=tk.LEFT, padx=(0, 5))
        self.btn_pick_start = ttk.Button(row3, text="변경", command=self._pick_start_date, width=6)
        self.btn_pick_start.pack(side=tk.LEFT)

        row4 = ttk.Frame(frm)
        row4.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(row4, text="Due date:", width=13, anchor=tk.W).pack(side=tk.LEFT)
        self.lbl_due = ttk.Label(row4, text="", width=15)
        self.lbl_due.pack(side=tk.LEFT, padx=(0, 5))
        self.btn_pick_due = ttk.Button(row4, text="변경", command=self._pick_due_date, width=6)
        self.btn_pick_due.pack(side=tk.LEFT)
        self.btn_clear_due = ttk.Button(row4, text="지움", command=self._clear_due_date, width=6)
        self.btn_clear_due.pack(side=tk.LEFT, padx=(5, 0))

        who = self._current_user_name or "현재 로그인 사용자"
        info_lbl = ttk.Label(frm, text=f"Reporter, Assignee, Team은 {who} 기준으로 자동 지정됩니다.",
                             foreground="gray", font="AppTiny",
                             wraplength=_px(390), justify=tk.LEFT)
        info_lbl.pack(anchor=tk.W, pady=(5, 10))

        btn_frame = ttk.Frame(frm)
        btn_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(5, 0))
        ttk.Button(btn_frame, text="OK", style="Primary.TButton", command=self._confirm).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(btn_frame, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)

    def _pick_start_date(self):
        dp = DatePickerDialog(self, initial_date=date.today(), title="Start date 선택")
        self.wait_window(dp)
        if dp.result is not None:
            self.lbl_start.config(text=dp.result.isoformat())

    def _pick_due_date(self):
        dp = DatePickerDialog(self, initial_date=date.today(), title="Due date 선택")
        self.wait_window(dp)
        if dp.result is not None:
            self.lbl_due.config(text=dp.result.isoformat())

    def _clear_due_date(self):
        self.lbl_due.config(text="")

    def _confirm(self):
        name = self.entry_name.get().strip()
        if not name:
            messagebox.showerror("오류", "Name을 입력해주세요.", parent=self)
            return
        self.result = {
            "name": name,
            "start_date": self.lbl_start.cget("text") or None,
            "due_date": self.lbl_due.cget("text") or None,
        }
        self.destroy()

class SearchSelectDialog(tk.Toplevel):
    """키워드 검색과 테이블 선택을 제공하는 공용 선택 팝업.

    rows 는 아래 키를 가진 dict 리스트이다.
      - values: 테이블에 표시할 셀 문자열 튜플
      - label:  선택 후 원본 위젯에 표시할 문자열 (없으면 values 결합)
      - search: 검색 대상 문자열 (없으면 values 결합)

    검색은 대소문자를 구분하지 않으며, 공백으로 구분한 여러 키워드는
    모두 포함(AND)된 항목만 표시한다.
    """

    def __init__(self, parent, title, columns, rows, initial_index=-1,
                 empty_text="검색 결과가 없습니다.", hint=None):
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.grab_set()
        self.minsize(_px(520), _px(380))
        self.configure(bg=APP_BG)

        self.result = None
        self._all_rows = list(rows)
        self._columns = list(columns)
        self._initial_index = initial_index
        self._last_query = None
        self._empty_text = empty_text
        self._visible: list[int] = []
        self._filter_job = None

        self._place_window(parent)
        self._build_ui(hint)
        self._apply_filter(select_index=initial_index)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda event: self._on_escape())

    def _place_window(self, parent):
        width, height = _scaled_dialog_size(self, 640, 470)
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
        except Exception:
            px = py = 0
            pw = ph = 0
        if pw > 1:
            x = px + (pw - width) // 2
            y = py + (ph - height) // 2
        else:
            x = (self.winfo_screenwidth() - width) // 2
            y = (self.winfo_screenheight() - height) // 3
        max_x = max(0, self.winfo_screenwidth() - width - 20)
        max_y = max(0, self.winfo_screenheight() - height - 60)
        self.geometry(f"{width}x{height}+{max(0, min(x, max_x))}+{max(0, min(y, max_y))}")

    def _build_ui(self, hint):
        frm = ttk.Frame(self, padding=(12, 12, 12, 12))
        frm.pack(fill=tk.BOTH, expand=True)

        top = ttk.Frame(frm)
        top.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(top, text="검색:").pack(side=tk.LEFT)
        self.entry_search = ttk.Entry(top)
        self.entry_search.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 6))
        ttk.Button(top, text="지우기", command=self._clear_search).pack(side=tk.LEFT)

        ttk.Label(
            frm,
            text=hint or "키워드는 공백으로 구분하면 모두 포함된 항목만 표시됩니다. (대소문자 구분 없음)",
            foreground=APP_MUTED,
            font="AppTiny",
        ).pack(anchor=tk.W, pady=(0, 8))

        table = ttk.Frame(frm)
        table.pack(fill=tk.BOTH, expand=True)
        ids = [f"c{i}" for i in range(len(self._columns))]
        self.tree = ttk.Treeview(table, columns=ids, show="headings", selectmode="browse")
        for i, col in enumerate(self._columns):
            self.tree.heading(ids[i], text=col.get("heading", ""), anchor=col.get("anchor", "w"))
            self.tree.column(
                ids[i],
                width=col.get("width", 120),
                minwidth=col.get("minwidth", 60),
                anchor=col.get("anchor", "w"),
                stretch=col.get("stretch", False),
            )
        ysb = ttk.Scrollbar(table, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)

        # 컬럼 폭을 현재 글꼴 배율에 맞춰 확장
        _reapply_treeview_scale(self.tree)

        footer = ttk.Frame(frm)
        footer.pack(fill=tk.X, pady=(8, 0))
        self.lbl_count = ttk.Label(footer, text="", foreground=APP_MUTED, font="AppSmall")
        self.lbl_count.pack(side=tk.LEFT)
        ttk.Button(footer, text="선택", style="Primary.TButton", command=self._choose).pack(side=tk.RIGHT)
        ttk.Button(footer, text="취소", command=self._cancel).pack(side=tk.RIGHT, padx=(0, 6))

        self.entry_search.bind("<KeyRelease>", self._on_query_changed)
        self.entry_search.bind("<Return>", lambda event: self._choose())
        self.entry_search.bind("<Down>", lambda event: self._focus_tree())
        self.tree.bind("<Double-1>", lambda event: self._choose())
        self.tree.bind("<Return>", lambda event: self._choose())
        self.after_idle(self._focus_search)

    def _focus_search(self):
        try:
            self.entry_search.focus_set()
        except tk.TclError:
            pass

    @staticmethod
    def _haystack(row) -> str:
        value = row.get("search")
        if value is None:
            value = " ".join(str(v) for v in row.get("values", ()))
        return str(value).casefold()

    @staticmethod
    def _row_label(row) -> str:
        if row.get("label"):
            return str(row["label"])
        return " ".join(str(v) for v in row.get("values", ()))

    def _on_query_changed(self, event=None):
        keysym = getattr(event, "keysym", "")
        if keysym in {"Return", "KP_Enter", "Escape", "Up", "Down"}:
            return
        # 목록이 큰 경우(수천 건)에도 타이핑이 끊기지 않도록 잠시 모아서 필터링한다.
        self._cancel_filter_job()
        self._filter_job = self.after(120, self._run_filter)

    def _run_filter(self):
        self._filter_job = None
        if not self.winfo_exists():
            return
        self._apply_filter()

    def _cancel_filter_job(self):
        if self._filter_job is not None:
            try:
                self.after_cancel(self._filter_job)
            except Exception:
                pass
            self._filter_job = None

    def _flush_filter(self):
        if self._filter_job is None:
            return
        self._cancel_filter_job()
        self._apply_filter()

    def _apply_filter(self, select_index=None):
        """검색어로 목록을 다시 그리고 적절한 행을 선택한다."""
        query = self.entry_search.get().strip()
        tokens = [t for t in re.split(r"\s+", query.casefold()) if t]
        query_changed = query != self._last_query
        self._last_query = query

        visible: list[int] = []
        self.tree.delete(*self.tree.get_children())
        for idx, row in enumerate(self._all_rows):
            if tokens and not all(t in self._haystack(row) for t in tokens):
                continue
            visible.append(idx)
            self.tree.insert("", tk.END, iid=str(idx), values=tuple(row.get("values", ())))
        self._visible = visible

        target = None
        current = self.tree.selection()
        if select_index is not None and str(select_index) in self.tree.get_children():
            target = str(select_index)
        elif not query_changed and current and current[0] in self.tree.get_children():
            # 같은 검색어에서 단순 갱신일 때는 기존 선택을 유지한다.
            target = current[0]
        elif visible:
            target = str(visible[0])

        if target is not None:
            self.tree.selection_set(target)
            self.tree.focus(target)
            self.tree.see(target)

        total = len(self._all_rows)
        found = len(visible)
        text = f"전체 {total}개 · 검색 결과 {found}개"
        if tokens and not found:
            text = f"전체 {total}개 · {self._empty_text}"
        self.lbl_count.config(text=text)
        return found

    def _clear_search(self):
        self._cancel_filter_job()
        self.entry_search.delete(0, tk.END)
        self._apply_filter(select_index=self._initial_index)
        self.entry_search.focus_set()

    def _focus_tree(self):
        if not self._visible:
            return "break"
        self.tree.focus_set()
        if not self.tree.selection():
            self.tree.selection_set(str(self._visible[0]))
            self.tree.focus(str(self._visible[0]))
        return "break"

    def _on_escape(self):
        if self.entry_search.get().strip():
            self._clear_search()
        else:
            self._cancel()

    def _choose(self):
        # Return 직전에 입력한 검색어가 아직 반영되지 않았을 수 있으므로 먼저 반영한다.
        self._flush_filter()
        selection = self.tree.selection()
        if not selection:
            return "break"
        self.result = int(selection[0])
        self.destroy()
        return "break"

    def _cancel(self):
        self._cancel_filter_job()
        self.result = None
        self.destroy()


class SearchSelectField(ttk.Frame):
    """현재 선택값 표시(읽기 전용 Entry) + [검색] 버튼으로 구성된 선택 위젯.

    버튼(또는 표시 영역 클릭)을 누르면 SearchSelectDialog 가 열리고,
    키워드로 목록을 좁힌 뒤 테이블에서 항목을 고를 수 있다.
    """

    def __init__(self, master, title, columns, on_change=None,
                 hint=None, empty_text="검색 결과가 없습니다."):
        super().__init__(master)
        self._title = title
        self._columns = columns
        self._on_change = on_change
        self._hint = hint
        self._empty_text = empty_text
        self._rows: list[dict] = []
        self._index = -1
        self._var = tk.StringVar(self)

        self.entry = ttk.Entry(self, textvariable=self._var, state="readonly")
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn = ttk.Button(self, text="검색", width=7, command=self._open)
        self.btn.pack(side=tk.LEFT, padx=(6, 0))

        self.entry.bind("<ButtonRelease-1>", lambda event: self._open())
        self.entry.bind("<Return>", lambda event: self._open())
        self.set_enabled(False)

    @property
    def rows(self) -> list[dict]:
        return self._rows

    def set_rows(self, rows, index=-1):
        self._rows = list(rows)
        self.set_index(index)

    def set_index(self, index, notify=False):
        if index is None or not (0 <= index < len(self._rows)):
            index = -1
        self._index = index
        self._var.set(self._row_label(self._rows[index]) if index >= 0 else "")
        if notify and self._on_change is not None:
            self._on_change(index)

    def current(self) -> int:
        return self._index

    def get(self) -> str:
        return self._var.get()

    def find_index(self, label) -> int:
        if not label:
            return -1
        for i, row in enumerate(self._rows):
            if self._row_label(row) == label:
                return i
        return -1

    def set_enabled(self, enabled: bool):
        self.entry.configure(state="readonly" if enabled else "disabled")
        self.btn.configure(state=tk.NORMAL if enabled else tk.DISABLED)

    @staticmethod
    def _row_label(row) -> str:
        if row.get("label"):
            return str(row["label"])
        return " ".join(str(v) for v in row.get("values", ()))

    def _open(self):
        if not self._rows or str(self.btn.cget("state")) == str(tk.DISABLED):
            return "break"
        dlg = SearchSelectDialog(
            self.winfo_toplevel(),
            self._title,
            self._columns,
            self._rows,
            initial_index=self._index,
            empty_text=self._empty_text,
            hint=self._hint,
        )
        self.wait_window(dlg)
        if dlg.result is not None:
            self.set_index(dlg.result, notify=True)
        return "break"


class LogWorkPopup(tk.Toplevel):
    _last_space = None
    _last_column = None
    _last_issue = None

    def __init__(self, parent, session, api_token, user_email):
        super().__init__(parent)
        self.title("Log Work")
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.configure(bg=APP_BG)

        width, height = _scaled_dialog_size(self, 560, 310)
        parent_x = parent.winfo_rootx()
        parent_y = parent.winfo_rooty()
        parent_w = parent.winfo_width()
        parent_h = parent.winfo_height()
        x = parent_x + (parent_w - width) // 2
        y = parent_y + (parent_h - height) // 2
        self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

        self._session = session
        self._api_token = api_token
        self._user_email = user_email
        self._projects = []
        self._columns = []
        self._issues = []
        self._board_id = None
        self._space_idx = -1
        self._column_idx = -1
        self._issue_idx = -1

        self._build_ui()
        self._load_projects()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):
        frm = ttk.Frame(self, padding=(12, 12, 12, 12))
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frm, text="Spaces:").pack(anchor=tk.W)
        self.fld_spaces = SearchSelectField(
            frm,
            title="Space 선택",
            columns=[
                {"heading": "Key", "width": 120},
                {"heading": "Space 이름", "width": 420, "stretch": True},
            ],
            hint="Space Key 또는 이름 일부를 입력하면 바로 찾을 수 있습니다.",
            on_change=self._on_space_pick,
        )
        self.fld_spaces.pack(fill=tk.X, pady=(2, 10))

        ttk.Label(frm, text="Column:").pack(anchor=tk.W)
        self.fld_columns = SearchSelectField(
            frm,
            title="Column 선택",
            columns=[
                {"heading": "Column", "width": 180},
                {"heading": "포함 상태(Status)", "width": 380, "stretch": True},
            ],
            hint="Column 이름 또는 포함된 상태 이름으로 검색할 수 있습니다.",
            on_change=self._on_column_pick,
        )
        self.fld_columns.pack(fill=tk.X, pady=(2, 10))

        ttk.Label(frm, text="Work Item:").pack(anchor=tk.W)
        self.fld_issues = SearchSelectField(
            frm,
            title="Work Item 선택",
            columns=[
                {"heading": "Key", "width": 120},
                {"heading": "제목", "width": 330, "stretch": True},
                {"heading": "상태", "width": 110},
            ],
            hint="현재 Column 후보 중 이슈 Key 또는 제목 일부로 검색할 수 있습니다.",
            on_change=self._on_issue_pick,
        )
        self.fld_issues.pack(fill=tk.X, pady=(2, 10))

        self.lbl_status = ttk.Label(frm, text="", foreground="gray", font="AppTiny")
        self.lbl_status.pack(anchor=tk.W, pady=(0, 5))

        btn_frame = ttk.Frame(frm)
        btn_frame.pack(fill=tk.X, pady=(5, 0))
        self.btn_add_work_item = ttk.Button(btn_frame, text="Add Work Item", command=self._on_add_work_item)
        self.btn_add_work_item.pack(side=tk.LEFT)
        self.btn_log = ttk.Button(btn_frame, text="Log Work", style="Primary.TButton", command=self._on_log_work, state=tk.DISABLED)
        self.btn_log.pack(side=tk.RIGHT)

    def _load_projects(self):
        try:
            self._projects = fetch_projects(self._session)
            rows = [
                {
                    "values": (p.get("key", ""), p.get("name", "")),
                    "label": f"[{p.get('key', '')}] {p.get('name', '')}",
                }
                for p in self._projects
            ]
            self.fld_spaces.set_rows(rows, index=-1)
            self.fld_spaces.set_enabled(True)

            target_idx = self.fld_spaces.find_index(LogWorkPopup._last_space)
            if target_idx < 0:
                for i, p in enumerate(self._projects):
                    label = f"[{p.get('key', '')}] {p.get('name', '')}"
                    if label == "[A10ETC] [기구팀] [ETC]":
                        target_idx = i
                        break
                    elif target_idx < 0 and label.startswith("[A10ETC]"):
                        target_idx = i

            if target_idx < 0 and rows:
                target_idx = 0

            if target_idx >= 0:
                self.fld_spaces.set_index(target_idx, notify=False)
                self._on_space_pick(target_idx)
        except Exception as e:
            messagebox.showerror("오류", f"Project 목록을 불러오지 못했습니다:\n{e}", parent=self)
            self.destroy()

    @staticmethod
    def _column_row(col) -> dict:
        """Column 목록을 검색 팝업용 행(dict)으로 변환한다."""
        name = str(col.get("name", "")).strip()
        status_names: list[str] = []
        for st in col.get("statuses", []) or []:
            if isinstance(st, dict):
                sname = str(st.get("name", "")).strip()
                if sname:
                    status_names.append(sname)
        status_names = list(dict.fromkeys(status_names))
        return {
            "values": (name, ", ".join(status_names) or "-"),
            "label": name,
            "search": " ".join([name] + status_names),
        }

    @staticmethod
    def _issue_row(iss) -> dict:
        """Jira 이슈를 검색 팝업용 행(dict)으로 변환한다."""
        key = str(iss.get("key", ""))
        fields = iss.get("fields", {}) or {}
        summary = str(fields.get("summary", "") or "")
        status_name = str((fields.get("status") or {}).get("name", "") or "")
        return {
            "values": (key, summary, status_name),
            "label": f"{key}: {summary}",
            "search": " ".join([key, summary, status_name]),
        }

    def _on_space_pick(self, index):
        if index is None or not (0 <= index < len(self._projects)):
            return
        self._space_idx = index
        project = self._projects[index]
        project_key = project.get("key", "")
        LogWorkPopup._last_space = self.fld_spaces.get()

        # Space가 바뀌면 Column/Work Item 선택을 초기화한다.
        self._board_id = None
        self._columns = []
        self._column_idx = -1
        self._issues = []
        self._issue_idx = -1
        self.fld_columns.set_rows([], index=-1)
        self.fld_columns.set_enabled(False)
        self.fld_issues.set_rows([], index=-1)
        self.fld_issues.set_enabled(False)
        self.btn_log.config(state=tk.DISABLED)
        self.lbl_status.config(text="Column 정보를 불러오는 중...")
        self.update_idletasks()

        try:
            all_boards = fetch_boards(self._session)
            matching = [b for b in all_boards
                         if b.get("location", {}).get("projectKey", "").upper() == project_key.upper()]

            if matching:
                # 보드가 있는 소프트웨어 프로젝트: 보드 컬럼을 그대로 사용한다.
                self._board_id = matching[0]["id"]
                columns = fetch_board_columns(self._session, self._board_id)
                # 보드 설정의 statuses 에는 id만 있고 name이 없어서
                # 프로젝트 상태표로 이름을 보완한다. (필터/표시 정확도 향상)
                try:
                    status_map = {s["id"]: s["name"] for s in fetch_project_statuses(self._session, project_key)}
                    for col in columns:
                        for st in col.get("statuses", []) or []:
                            if isinstance(st, dict) and st.get("id") and not st.get("name"):
                                sid = str(st["id"]).strip()
                                if sid in status_map:
                                    st["name"] = status_map[sid]
                except Exception:
                    pass
                self._columns = columns
            else:
                # 보드가 없는 프로젝트(business/next-gen 등 96개):
                # 엉뚱한 보드로 fallback 하지 않고, 프로젝트 상태표에서
                # 컬럼을 직접 구성한다. (A03FIN 버그의 핵심 수정)
                self._board_id = None
                proj_statuses = fetch_project_statuses(self._session, project_key)
                grouped: dict[str, list[dict]] = {}
                for st in proj_statuses:
                    grouped.setdefault(st["name"], []).append(st)
                columns = [
                    {"name": name, "statuses": [{"id": s["id"], "name": s["name"]} for s in lst]}
                    for name, lst in grouped.items()
                ]
                self._columns = columns
                if not columns:
                    self.lbl_status.config(text="")
                    messagebox.showinfo("안내", f"'{project_key}' 프로젝트에 사용 가능한 상태(Column)가 없습니다.", parent=self)
                    return

            col_rows = [self._column_row(c) for c in self._columns]
            self.fld_columns.set_rows(col_rows, index=-1)
            self.fld_columns.set_enabled(True)

            target_col_idx = self.fld_columns.find_index(LogWorkPopup._last_column)
            if target_col_idx < 0:
                for i, name in enumerate([c.get("name", "") for c in self._columns]):
                    name_clean = name.replace(" ", "").lower()
                    if name == "In Progress" or name_clean == "inprogress":
                        target_col_idx = i
                        break

            if target_col_idx < 0 and col_rows:
                target_col_idx = 0

            if target_col_idx >= 0:
                self.fld_columns.set_index(target_col_idx, notify=False)
                self._on_column_pick(target_col_idx)
        except Exception as e:
            self.lbl_status.config(text="")
            messagebox.showerror("오류", f"Board/Column 정보를 불러오지 못했습니다:\n{e}", parent=self)

    def _on_column_pick(self, index):
        if index is None or not (0 <= index < len(self._columns)):
            return

        self._column_idx = index
        LogWorkPopup._last_column = self.fld_columns.get()

        col = self._columns[index]
        col_name = col.get("name", "").strip()
        raw_statuses = col.get("statuses", [])
        col_status_ids = set()
        col_status_names = set()
        for s in raw_statuses:
            if isinstance(s, dict):
                sid = s.get("id")
                sn = s.get("name")
                if sid is not None:
                    col_status_ids.add(str(sid).strip())
                if sn:
                    col_status_names.add(str(sn).strip().lower())

        self._issue_idx = -1
        self._issues = []
        self.fld_issues.set_rows([], index=-1)
        self.fld_issues.set_enabled(False)
        self.btn_log.config(state=tk.DISABLED)
        self.lbl_status.config(text="Work Item 목록을 불러오는 중...")
        self.update_idletasks()

        try:
            project_key = ""
            if 0 <= self._space_idx < len(self._projects):
                project_key = self._projects[self._space_idx].get("key", "")

            # 1. Fetch board issues if board_id exists
            all_issues = []
            if self._board_id is not None:
                all_issues = fetch_board_issues(self._session, self._board_id)

            # 2. Fetch project issues directly via JQL and merge to ensure complete coverage
            if project_key:
                proj_issues = fetch_project_issues(self._session, project_key)
                existing_keys = {iss.get("key") for iss in all_issues if iss.get("key")}
                for p_iss in proj_issues:
                    if p_iss.get("key") and p_iss.get("key") not in existing_keys:
                        all_issues.append(p_iss)
                        existing_keys.add(p_iss.get("key"))

            # Safety: 멀티-프로젝트 보드에서도 선택한 Space의 이슈만 표시한다.
            if project_key:
                prefix = f"{project_key}-".upper()
                all_issues = [iss for iss in all_issues
                              if str(iss.get("key", "")).upper().startswith(prefix)]

            filtered = []
            for iss in all_issues:
                iss_status_obj = (iss.get("fields", {}) or {}).get("status", {}) or {}
                iss_status_id = str(iss_status_obj.get("id", "")).strip()
                iss_status_name = str(iss_status_obj.get("name", "")).strip()
                iss_status_name_lower = iss_status_name.lower()

                matched = False
                if col_status_ids and iss_status_id in col_status_ids:
                    matched = True
                elif col_status_names and iss_status_name_lower in col_status_names:
                    matched = True
                elif col_name and iss_status_name_lower == col_name.lower():
                    matched = True

                if matched:
                    filtered.append(iss)

            # Fallback 1: If exact match yielded no issues, check partial match with col_name
            if not filtered and col_name:
                for iss in all_issues:
                    iss_status_name = str(((iss.get("fields", {}) or {}).get("status", {}) or {}).get("name", "")).strip().lower()
                    if col_name.lower() in iss_status_name or iss_status_name in col_name.lower():
                        filtered.append(iss)

            # Fallback 2: If still no issues matched status filter for this column, show all issues of the project/board
            if not filtered:
                filtered = all_issues

            self._issues = filtered
            issue_rows = [self._issue_row(iss) for iss in filtered]
            self.fld_issues.set_rows(issue_rows, index=-1)
            self.fld_issues.set_enabled(bool(issue_rows))

            total = len(all_issues)
            matched_cnt = len(filtered)
            status_info = ", ".join(col_status_names) if col_status_names else col_name
            self.lbl_status.config(text=f"컬럼: {col_name} (상태: {status_info}) | 전체: {total}개 | 표시: {matched_cnt}개")
        except Exception as e:
            self.lbl_status.config(text="")
            messagebox.showerror("오류", f"Work Item 목록을 불러오지 못했습니다:\n{e}", parent=self)

        if self._issues:
            target_issue_idx = self.fld_issues.find_index(LogWorkPopup._last_issue)
            if target_issue_idx < 0:
                target_issue_idx = 0
            self.fld_issues.set_index(target_issue_idx, notify=False)
            self._on_issue_pick(target_issue_idx)

    def _on_issue_pick(self, index):
        if index is None or not (0 <= index < len(self._issues)):
            self._issue_idx = -1
            self.btn_log.config(state=tk.DISABLED)
            return
        self._issue_idx = index
        LogWorkPopup._last_issue = self.fld_issues.get()
        self.btn_log.config(state=tk.NORMAL)

    def _append_issue(self, issue_key, summary):
        self._issues.append({"key": issue_key, "fields": {"summary": summary}})
        rows = [self._issue_row(iss) for iss in self._issues]
        self.fld_issues.set_rows(rows, index=-1)
        self.fld_issues.set_enabled(True)
        target_idx = next((i for i, iss in enumerate(self._issues) if iss.get("key") == issue_key), -1)
        if target_idx >= 0:
            self.fld_issues.set_index(target_idx, notify=False)
            self._on_issue_pick(target_idx)
        self.lbl_status.config(text=f"표시: {len(rows)}개 (+ 새 항목: {issue_key})")

    def _on_close(self):
        LogWorkPopup._last_issue = self.fld_issues.get() or None
        LogWorkPopup._last_column = self.fld_columns.get() or None
        LogWorkPopup._last_space = self.fld_spaces.get() or None
        self.destroy()

    def _on_add_work_item(self):
        idx = self.fld_spaces.current()
        if idx < 0:
            messagebox.showinfo("안내", "Project(Spaces)를 먼저 선택해주세요.", parent=self)
            return
        project_key = self._projects[idx]["key"]

        space_label = self.fld_spaces.get()
        # Tk 위젯은 워커 스레드에서 접근하면 안 되므로 필요한 값을 미리 계산한다.
        col_idx = self.fld_columns.current()
        target_names = []
        col_name = ""
        if col_idx >= 0 and self._board_id is not None:
            col = self._columns[col_idx]
            col_name = col.get("name", "")
            statuses = col.get("statuses", [])
            target_names = [col_name] + [s.get("name", "") for s in statuses if s.get("name")]
            target_names = list(dict.fromkeys(target_names))

        # Reporter는 항상 현재 로그인 사용자로 지정한다.
        current_user_name = ""
        current_user_account_id = ""
        try:
            me = get_myself(self._session)
            current_user_name = (me.get("displayName") or "").strip()
            current_user_account_id = me.get("accountId", "") or ""
        except Exception:
            pass

        dlg = AddWorkItemDialog(
            self,
            project_key,
            current_user_name=current_user_name,
            initial_name=space_label,
        )
        self.wait_window(dlg)
        if dlg.result is None:
            return

        name = dlg.result["name"]
        start_date = dlg.result["start_date"]
        due_date = dlg.result["due_date"]

        def do_create():
            try:
                account_id = current_user_account_id or get_current_account_id(self._session)

                result = create_issue_remote(
                    project_key,
                    summary=name,
                    start_date=start_date,
                    due_date=due_date,
                    assignee_account_id=account_id,
                    reporter_account_id=account_id,
                    api_token=self._api_token,
                    user_email=self._user_email,
                )
                issue_key = result.get("key", "")

                if target_names:
                    ok = transition_issue_to_status(self._session, issue_key, target_names)
                    if not ok:
                        self.after(0, lambda: messagebox.showwarning("알림",
                            f"'{col_name}' 컬럼으로 이동할 수 없습니다.\n사용 가능한 상태: {target_names}", parent=self))

                self.after(0, lambda: self._append_issue(issue_key, name))
                self.after(0, lambda: messagebox.showinfo("완료", f"Work Item이 생성되었습니다.\n{issue_key}", parent=self))
            except requests.exceptions.HTTPError as e:
                body = e.response.text if e.response is not None else ""
                self.after(0, lambda body=body, e=e: messagebox.showerror("오류", f"Work Item 생성 실패:\n{type(e).__name__}: {e}\n\n{body}", parent=self))
            except Exception as e:
                self.after(0, lambda e=e: messagebox.showerror("오류", f"Work Item 생성 실패:\n{type(e).__name__}: {e}", parent=self))
        threading.Thread(target=do_create, daemon=True).start()

    def _on_log_work(self):
        idx = self.fld_issues.current()
        if idx < 0:
            return
        issue_key = self._issues[idx]["key"]

        issue_label = self.fld_issues.get()
        LogWorkPopup._last_issue = issue_label
        dlg = LogWorkDialog(self, issue_key, initial_comment=issue_label)
        self.wait_window(dlg)
        if dlg.result is None:
            return

        time_spent = dlg.result["time_spent"]
        comment = dlg.result["comment"]
        started = dlg.result["started"]

        def do_create():
            try:
                add_worklog_remote(
                    issue_key,
                    time_spent=time_spent,
                    comment=comment,
                    started=started,
                    api_token=self._api_token,
                    user_email=self._user_email,
                )
                self.after(0, lambda: messagebox.showinfo("완료", f"Worklog가 생성되었습니다.\n{issue_key}: {time_spent}", parent=self))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("오류", f"Worklog 생성 실패:\n{e}", parent=self))
        threading.Thread(target=do_create, daemon=True).start()

class JiraMemberAdderDialog(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("Jira Member Adder")
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.configure(bg=APP_BG)

        width, height = _scaled_dialog_size(self, 450, 260)
        parent_x = parent.winfo_rootx()
        parent_y = parent.winfo_rooty()
        parent_w = parent.winfo_width()
        parent_h = parent.winfo_height()
        x = parent_x + (parent_w - width) // 2
        y = parent_y + (parent_h - height) // 2
        self.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

        self.parent = parent
        self.success = False

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):
        frm = ttk.Frame(self, padding=(20, 15, 20, 15))
        frm.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frm, text="Jira Member Adder - 최초 인증 설정", font="AppSubtitle").pack(anchor=tk.W, pady=(0, 10))

        ttk.Label(frm, text="Jira API Email:").pack(anchor=tk.W)
        self.entry_email = ttk.Entry(frm, width=50)
        self.entry_email.pack(fill=tk.X, pady=(2, 10))
        if getattr(self.parent, "_auth_email", ""):
            self.entry_email.insert(0, self.parent._auth_email)

        ttk.Label(frm, text="Jira API Token:").pack(anchor=tk.W)
        self.entry_token = ttk.Entry(frm, width=50, show="*")
        self.entry_token.pack(fill=tk.X, pady=(2, 10))
        if getattr(self.parent, "_api_token", ""):
            self.entry_token.insert(0, self.parent._api_token)

        self.lbl_status = ttk.Label(frm, text="", foreground="red")
        self.lbl_status.pack(anchor=tk.W, pady=(0, 5))

        btn_frame = ttk.Frame(frm)
        btn_frame.pack(fill=tk.X, side=tk.BOTTOM)
        ttk.Button(btn_frame, text="저장 및 연결", style="Primary.TButton", command=self._on_save).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(btn_frame, text="취소", command=self._on_close).pack(side=tk.RIGHT)

    def _on_save(self):
        email = self.entry_email.get().strip()
        token = self.entry_token.get().strip()

        if not email:
            self.lbl_status.config(text="Jira API Email을 입력해주세요.")
            return
        if not token:
            self.lbl_status.config(text="Jira API Token을 입력해주세요.")
            return

        self.lbl_status.config(text="Jira 연결 확인 중...", foreground="blue")
        self.update_idletasks()

        try:
            sess = get_session(email, token)
            my_info = get_myself(sess)
            name = my_info.get("displayName", email)

            Path("jira_api_email.txt").write_text(email, encoding="utf-8")
            Path("jira_api_token.txt").write_text(token, encoding="utf-8")

            self.parent._auth_email = email
            self.parent._api_token = token
            self.parent._session = sess
            self.success = True

            messagebox.showinfo("연결 성공", f"Jira 인증 성공!\n안녕하세요, {name}님.", parent=self)
            self.destroy()
        except Exception as e:
            self.lbl_status.config(text="인증 실패: 정보를 확인하세요.", foreground="red")
            messagebox.showerror("인증 오류", f"Jira 연동 실패:\n{e}", parent=self)

    def _on_close(self):
        self.destroy()

class JiraWorklogGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        # 저장된 글꼴 배율(기본 150%)을 먼저 복원한 뒤 스타일을 적용한다.
        global _app_font_scale
        _app_font_scale = load_font_scale()
        setup_modern_ttk_style(self, _app_font_scale)
        self.title("JIRA_WORKLOG 조회 프로그램")
        width, height = self._initial_window_size()
        self.geometry(f"{width}x{height}")
        self.minsize(*self._min_window_size())
        self._worker = None
        self._df_display = pd.DataFrame()
        self._entry_popup = None
        self._session = None
        self._user_email = ""
        # 빨간색(작업중) 인디케이터 깜빡임 상태
        self._blink_on = False
        self._blink_after_id = None

        try:
            self._api_token = read_text("jira_api_token.txt")
        except FileNotFoundError:
            self._api_token = ""

        try:
            self._auth_email = read_text("jira_api_email.txt")
        except FileNotFoundError:
            self._auth_email = ""

        if self._auth_email and self._api_token:
            try:
                sess = get_session(self._auth_email, self._api_token)
                get_myself(sess)
                self._session = sess
            except Exception:
                self._session = None

        if not self._session:
            dlg = JiraMemberAdderDialog(self)
            self.wait_window(dlg)

        if not self._session:
            messagebox.showwarning("경고", "인증 정보가 설정되지 않아 프로그램 기능을 사용할 수 없습니다.")

        # Load members from Jira REST API
        self._check_and_load_members()

        self._build_top()
        self._build_table()
        self._build_bottom()
        
        # Select currently logged-in account as default if available
        my_idx = -1
        if self._session:
            try:
                my_info = get_myself(self._session)
                my_aid = my_info.get("accountId", "")
                my_email = (my_info.get("emailAddress") or self._auth_email or "").strip().lower()
                for i, (name, aid, email) in enumerate(self._members):
                    if (my_aid and aid == my_aid) or (my_email and email.strip().lower() == my_email):
                        my_idx = i
                        break
            except Exception:
                pass

        if my_idx < 0 and self._auth_email:
            auth_email_clean = self._auth_email.strip().lower()
            for i, (name, aid, email) in enumerate(self._members):
                if email.strip().lower() == auth_email_clean:
                    my_idx = i
                    break

        if my_idx < 0 and self._members:
            my_idx = 0

        if my_idx >= 0:
            self.cbo_users.current(my_idx)
            self._on_user_select(None)
        
        self.entry_date.config(state="normal")
        self.entry_date.insert(0, date.today().isoformat())
        self.entry_date.config(state="readonly")

        # 테이블 컬럼 폭을 현재 배율에 맞추고, 배율 변경 단축키를 등록
        _reapply_treeview_scale(self)
        self._bind_font_scale_shortcuts()
        # 상단 툴바가 잘리지 않도록 요청 폭만큼 창을 넓힌다.
        self._fit_initial_window()

    # ------------------------------------------------------------------
    # 창 크기 도우미
    # ------------------------------------------------------------------
    def _initial_window_size(self):
        """배율이 적용된 시작 창 크기 (화면 크기를 넘지 않도록 제한)."""
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width = min(_px(BASE_WINDOW_SIZE[0]), max(640, screen_w - 80))
        height = min(_px(BASE_WINDOW_SIZE[1]), max(320, screen_h - 160))
        return width, height

    def _min_window_size(self):
        """배율이 적용된 최소 창 크기."""
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        return (
            min(_px(BASE_WINDOW_MIN_SIZE[0]), max(480, screen_w - 80)),
            min(_px(BASE_WINDOW_MIN_SIZE[1]), max(260, screen_h - 160)),
        )

    def _fit_initial_window(self):
        """배율 적용 후 위젯이 요구하는 폭/높이만큼 창을 키운다.

        상단 툴바 버튼이 창 밖으로 잘리는 것을 막기 위한 것으로,
        화면 크기를 넘지 않는 선에서만 늘린다.
        """
        try:
            self.update_idletasks()
            width = max(self.winfo_width(), self.winfo_reqwidth())
            height = max(self.winfo_height(), self.winfo_reqheight())
        except tk.TclError:
            return
        width = min(width, max(640, self.winfo_screenwidth() - 80))
        height = min(height, max(320, self.winfo_screenheight() - 160))
        self.geometry(f"{width}x{height}")

    # ------------------------------------------------------------------
    # 글꼴 크기(화면 배율) 변경
    # ------------------------------------------------------------------
    def _bind_font_scale_shortcuts(self):
        """Ctrl +/- 및 Ctrl+0 으로 글꼴 크기를 바꾸는 전역 단축키."""
        shortcuts = {
            "<Control-plus>": FONT_SCALE_STEP,
            "<Control-equal>": FONT_SCALE_STEP,
            "<Control-KP_Add>": FONT_SCALE_STEP,
            "<Control-minus>": -FONT_SCALE_STEP,
            "<Control-KP_Subtract>": -FONT_SCALE_STEP,
            "<Control-Key-0>": None,
            "<Control-KP_0>": None,
        }
        for sequence, delta in shortcuts.items():
            try:
                self.bind_all(sequence, lambda event, d=delta: self._on_font_scale_shortcut(d))
            except tk.TclError:
                pass

    def _on_font_scale_shortcut(self, delta):
        # 팝업(모달)이 떠 있는 동안에는 팝업 크기가 배율을 따라가지 못하므로
        # 단축키를 무시해 레이아웃이 깨지지 않게 한다.
        try:
            if self.grab_current() is not None:
                return "break"
        except tk.TclError:
            return "break"
        if delta is None:
            self.apply_font_scale(DEFAULT_FONT_SCALE)
        else:
            self.apply_font_scale(_app_font_scale + delta)
        return "break"

    def _sync_font_scale_widget(self):
        """콤보박스 표시값을 현재 배율과 맞춘다."""
        combo = getattr(self, "cbo_font_scale", None)
        if combo is None:
            return
        try:
            combo.set(f"{int(round(_app_font_scale * 100))}%")
        except Exception:
            pass

    def _on_font_scale_select(self, event=None):
        raw = str(self.cbo_font_scale.get()).strip().rstrip("%")
        try:
            scale = float(raw) / 100.0
        except ValueError:
            return
        self.apply_font_scale(scale)

    def apply_font_scale(self, scale, resize_window=True):
        """글꼴 배율을 적용한다.

        네임드 폰트 크기 + ttk 지표 + Treeview 컬럼 폭 + 창 크기를 함께
        조정하고, ui_prefs.json 에 저장해 다음 실행에도 유지한다.
        """
        global _app_font_scale
        new_scale = _clamp_scale(scale)
        old_scale = _app_font_scale
        if abs(new_scale - old_scale) > 1e-9:
            _app_font_scale = new_scale
            setup_modern_ttk_style(self, new_scale)
            _reapply_treeview_scale(self, new_scale)
            if resize_window:
                self._resize_window_for_scale(old_scale, new_scale)
                self._fit_initial_window()
        self._sync_font_scale_widget()
        save_font_scale(new_scale)

    def _resize_window_for_scale(self, old_scale, new_scale):
        """현재 창 크기를 배율 변화 비율만큼 함께 조정한다."""
        try:
            if self.state() == "zoomed":
                self.minsize(*self._min_window_size())
                return
            ratio = (new_scale / old_scale) if old_scale else 1.0
            width = int(self.winfo_width() * ratio)
            height = int(self.winfo_height() * ratio)
        except tk.TclError:
            return
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width = max(480, min(width, max(640, screen_w - 80)))
        height = max(260, min(height, max(320, screen_h - 160)))
        self.geometry(f"{width}x{height}")
        self.minsize(*self._min_window_size())

    def _check_and_load_members(self):
        self._members = []
        if self._session:
            try:
                self._members = fetch_jira_users(self._session)
            except Exception:
                self._members = []

        if not self._members:
            self._members = load_members("members.csv")

    def _on_user_select(self, event):
        idx = self.cbo_users.current()
        if idx >= 0 and idx < len(self._members):
            _, _, email = self._members[idx]
            self._user_email = email

    def _build_top(self):
        frm = ttk.Frame(self, padding=(10, 10, 10, 5))
        frm.pack(side=tk.TOP, fill=tk.X)
        self.btn_select_date = ttk.Button(frm, text="조회날짜", command=self.on_select_query_date)
        self.btn_select_date.pack(side=tk.LEFT)
        self.entry_date = ttk.Entry(frm, width=12, state="readonly")
        self.entry_date.pack(side=tk.LEFT, padx=(6, 10))

        ttk.Label(frm, text="대상자:").pack(side=tk.LEFT)
        self.cbo_users = ttk.Combobox(frm, width=15, state="readonly")
        user_values = [name for name, aid, email in self._members]
        self.cbo_users['values'] = user_values
        if user_values:
            self.cbo_users.current(0)
        self.cbo_users.pack(side=tk.LEFT, padx=(6, 10))
        self.cbo_users.bind("<<ComboboxSelected>>", self._on_user_select)

        self.btn_query = ttk.Button(frm, text="조회", style="Primary.TButton", command=self.on_query)
        self.btn_query.pack(side=tk.LEFT)
        self.btn_log_work = ttk.Button(frm, text="워크로그추가", style="Primary.TButton", command=self.on_log_work)
        self.btn_log_work.pack(side=tk.LEFT, padx=(10, 0))
        self.btn_delete_worklog = ttk.Button(
            frm,
            text="워크로그 삭제",
            style="Danger.TButton",
            command=self.on_delete_worklog,
        )
        self.btn_delete_worklog.pack(side=tk.LEFT, padx=(10, 0))
        self.btn_weekly_draft = ttk.Button(frm, text="주간업무초안", command=self.on_weekly_draft)
        self.btn_weekly_draft.pack(side=tk.LEFT, padx=(10, 0))
        self.btn_weekly = ttk.Button(frm, text="Weekly", command=self.on_weekly)
        self.btn_weekly.pack(side=tk.LEFT, padx=(10, 0))

        self.progress = ttk.Label(frm, text="●", font="AppLarge", foreground="green")
        self.progress.pack(side=tk.RIGHT, padx=(10, 0))

    def _build_table(self):
        frm = ttk.Frame(self, padding=(10, 5, 10, 5))
        frm.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        cols = ("issueKey", "worklogId", "started", "timeSpent", "authorDisplayName", "commentText")
        self.cols = cols
        self.tree = ttk.Treeview(frm, columns=cols, show="headings", height=6, selectmode="extended")
        self.tree.heading("issueKey", text="Issue Key")
        self.tree.heading("worklogId", text="Worklog ID")
        self.tree.heading("started", text="Started")
        self.tree.heading("timeSpent", text="TimeSpent")
        self.tree.heading("authorDisplayName", text="Author")
        self.tree.heading("commentText", text="Comment")
        self.tree.column("issueKey", width=80, anchor=tk.CENTER)
        self.tree.column("worklogId", width=70, anchor=tk.CENTER)
        self.tree.column("started", width=120, anchor=tk.CENTER)
        self.tree.column("timeSpent", width=70, anchor=tk.CENTER)
        self.tree.column("authorDisplayName", width=50, anchor=tk.CENTER)
        self.tree.column("commentText", width=360, anchor=tk.W)
        vsb = ttk.Scrollbar(frm, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(frm, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscroll=vsb.set, xscroll=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        frm.rowconfigure(0, weight=1)
        frm.columnconfigure(0, weight=1)
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.tag_configure("duplicate", foreground="red")

    def _build_bottom(self):
        frm = ttk.Frame(self, padding=(10, 5, 10, 10))
        frm.pack(side=tk.BOTTOM, fill=tk.X)
        self.lbl_status = ttk.Label(frm, text="전체합계시간: 0.00 h", font="AppLarge", foreground="red")
        self.lbl_status.pack(side=tk.LEFT)

        # 글자 크기(배율) 선택: 메인 창 + 팝업 전체에 즉시 적용되고 저장된다.
        self.cbo_font_scale = ttk.Combobox(
            frm,
            width=6,
            state="readonly",
            justify=tk.CENTER,
            values=[f"{pct}%" for pct in FONT_SCALE_CHOICES],
        )
        self.cbo_font_scale.pack(side=tk.RIGHT)
        self.cbo_font_scale.bind("<<ComboboxSelected>>", self._on_font_scale_select)
        self.lbl_font_scale = ttk.Label(frm, text="글자 크기")
        self.lbl_font_scale.pack(side=tk.RIGHT, padx=(12, 4))
        self._sync_font_scale_widget()

        self.lbl_hint = ttk.Label(
            frm,
            text="* Issue Key 셀을 더블클릭하면 해당 이슈의 정보를 확인할 수 있습니다.\n* Started, TimeSpent, Comment 셀을 더블클릭후 수정하면 Jira에 바로 반영됩니다."
        )
        self.lbl_hint.pack(side=tk.RIGHT, padx=(10, 0))

    def on_select_query_date(self):
        current_date_str = self.entry_date.get().strip()
        try:
            initial_d = datetime.strptime(current_date_str, "%Y-%m-%d").date()
        except Exception:
            initial_d = date.today()
            
        dp = DatePickerDialog(self, initial_date=initial_d, title="조회 날짜 선택")
        self.wait_window(dp)
        if dp.result is not None:
            selected_str = dp.result.isoformat()
            self.entry_date.config(state="normal")
            self.entry_date.delete(0, tk.END)
            self.entry_date.insert(0, selected_str)
            self.entry_date.config(state="readonly")

    def on_query(self):
        if self._worker and self._worker.is_alive():
            messagebox.showinfo("안내", "이미 조회 중입니다. 잠시만 기다려주세요.")
            return
        date_str = self.entry_date.get().strip()
        try:
            validate_date_str(date_str)
        except Exception as e:
            messagebox.showerror("날짜 오류", str(e))
            return
            
        selected_idx = self.cbo_users.current()
        if selected_idx < 0:
             messagebox.showwarning("입력 확인", "대상자를 선택해주세요.")
             return
             
        name, target_account_id, target_user_email = self._members[selected_idx]
        self._user_email = target_user_email

        self._lock_ui(True)
        self._clear_table()
        self.lbl_status.config(text="전체합계시간: 0.00 h", foreground="red")
        
        self._worker = threading.Thread(target=self._run_query_worker, args=(date_str, self._auth_email, target_account_id), daemon=True)
        self._worker.start()



    def on_log_work(self):
        if not self._session:
            messagebox.showwarning("경고", "인증 정보가 설정되지 않아 Log Work 기능을 사용할 수 없습니다.")
            return

        self._lock_ui(True)
        self.update_idletasks()

        def do_open():
            try:
                popup = LogWorkPopup(self, self._session, self._api_token, self._auth_email)
                self.wait_window(popup)
            finally:
                self._lock_ui(False)

        self.after(10, do_open)

    def on_delete_worklog(self):
        if self._worker and self._worker.is_alive():
            messagebox.showinfo("안내", "이미 작업 중입니다. 잠시만 기다려주세요.")
            return
        if not self._session or not self._auth_email or not self._api_token:
            messagebox.showwarning("경고", "인증 정보가 설정되지 않아 워크로그를 삭제할 수 없습니다.")
            return

        selected = self.tree.selection()
        if not selected:
            messagebox.showwarning("선택 확인", "삭제할 워크로그를 목록에서 선택해주세요.")
            return

        if self._entry_popup:
            try:
                self._entry_popup.destroy()
            except Exception:
                pass
            self._entry_popup = None

        targets = []
        for rowid in selected:
            vals = self.tree.item(rowid, "values")
            if not vals or len(vals) < 2:
                continue
            issue_key = str(vals[self.cols.index("issueKey")]).strip()
            worklog_id = str(vals[self.cols.index("worklogId")]).strip()
            if not issue_key or not worklog_id:
                continue
            started = str(vals[self.cols.index("started")]) if len(vals) > 2 else ""
            time_spent = str(vals[self.cols.index("timeSpent")]) if len(vals) > 3 else ""
            comment = str(vals[self.cols.index("commentText")]) if len(vals) > 5 else ""
            targets.append((rowid, issue_key, worklog_id, started, time_spent, comment))

        if not targets:
            messagebox.showwarning("선택 확인", "삭제할 수 있는 유효한 워크로그가 선택되지 않았습니다.")
            return

        if len(targets) == 1:
            _, issue_key, worklog_id, started, time_spent, comment = targets[0]
            comment_preview = comment if len(comment) <= 60 else comment[:60] + "..."
            msg = (
                "선택한 워크로그를 삭제하시겠습니까?\n\n"
                f"Issue Key: {issue_key}\n"
                f"Worklog ID: {worklog_id}\n"
                f"Started: {started}\n"
                f"TimeSpent: {time_spent}\n"
                f"Comment: {comment_preview}"
            )
        else:
            lines = [
                f"- {issue_key} / {worklog_id} ({started}, {time_spent})"
                for _, issue_key, worklog_id, started, time_spent, _ in targets[:5]
            ]
            if len(targets) > 5:
                lines.append(f"... 외 {len(targets) - 5}건")
            msg = f"선택한 {len(targets)}개의 워크로그를 삭제하시겠습니까?\n\n" + "\n".join(lines)

        confirmed = messagebox.askyesno(
            "워크로그 삭제 확인",
            msg,
            icon="warning",
            default="no",
            parent=self,
        )
        if not confirmed:
            return

        self._lock_ui(True)
        self._worker = threading.Thread(
            target=self._run_delete_worklog_worker,
            args=(targets,),
            daemon=True,
        )
        self._worker.start()

    def _run_delete_worklog_worker(self, targets):
        deleted = []
        failed = []
        for rowid, issue_key, worklog_id, _, _, _ in targets:
            try:
                delete_worklog_remote(
                    issue_key,
                    worklog_id,
                    api_token=self._api_token,
                    user_email=self._auth_email,
                )
                deleted.append((rowid, issue_key, worklog_id))
            except Exception as e:
                failed.append((issue_key, worklog_id, str(e)))
        self.after(0, self._on_delete_worklog_done, deleted, failed)

    def _on_delete_worklog_done(self, deleted, failed):
        for rowid, _, _ in deleted:
            if self.tree.exists(rowid):
                self.tree.delete(rowid)

        remaining_rows = [
            self.tree.item(item, "values") for item in self.tree.get_children()
        ]
        self._df_display = pd.DataFrame(remaining_rows, columns=list(self.cols))
        self._update_duplicate_tags()
        self._update_total_hours()
        self._lock_ui(False)

        if not failed:
            text = (
                "선택한 워크로그가 삭제되었습니다."
                if len(deleted) == 1
                else f"{len(deleted)}개의 워크로그가 삭제되었습니다."
            )
            messagebox.showinfo("삭제 완료", text, parent=self)
        elif deleted:
            err_lines = [
                f"- {issue_key} / {worklog_id}: {err}"
                for issue_key, worklog_id, err in failed
            ]
            messagebox.showwarning(
                "일부 삭제 실패",
                f"{len(deleted)}개 삭제 완료, {len(failed)}개 삭제 실패:\n\n" + "\n".join(err_lines),
                parent=self,
            )
        else:
            err_lines = [
                f"- {issue_key} / {worklog_id}: {err}"
                for issue_key, worklog_id, err in failed
            ]
            messagebox.showerror(
                "삭제 실패",
                "워크로그 삭제 중 오류가 발생했습니다:\n\n" + "\n".join(err_lines),
                parent=self,
            )

    def on_weekly_draft(self):
        if self._worker and self._worker.is_alive():
            messagebox.showinfo("안내", "이미 작업 중입니다. 잠시만 기다려주세요.")
            return

        date_str = self.entry_date.get().strip()
        try:
            validate_date_str(date_str)
        except Exception as e:
            messagebox.showerror("날짜 오류", str(e))
            return

        selected_idx = self.cbo_users.current()
        if selected_idx < 0:
            messagebox.showwarning("입력 확인", "대상자를 선택해주세요.")
            return

        name, target_account_id, target_user_email = self._members[selected_idx]

        self._lock_ui(True)
        self._worker = threading.Thread(
            target=self._run_weekly_draft_worker,
            args=(date_str, target_account_id),
            daemon=True
        )
        self._worker.start()

    def _run_weekly_draft_worker(self, date_str: str, target_account_id: str):
        try:
            ref_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            bounds = week_bounds(ref_date)

            api_token = read_text("jira_api_token.txt")
            auth_email = self._auth_email or read_text("jira_api_email.txt")
            sess = get_session(auth_email, api_token)

            jql = (
                f"worklogAuthor = '{target_account_id}' "
                f"AND worklogDate >= '{bounds['start_week1'].isoformat()}' "
                f"AND worklogDate <= '{bounds['end_week2'].isoformat()}'"
            )
            issue_keys = enhanced_search_issue_keys(sess, jql=jql, fields=["key"], page_size=100)
            pairs = (
                (key, wl)
                for key in issue_keys
                for wl in iter_issue_worklogs(sess, key, page_size=100)
            )
            rows = build_weekly_draft_rows(pairs, target_account_id, ref_date)

            output_file = Path("output") / f"{date_str}.xlsx"
            write_weekly_excel(rows, output_file)

            self.after(0, self._on_weekly_draft_success, str(output_file))
        except Exception as e:
            self.after(0, self._on_weekly_draft_error, str(e))

    def _on_weekly_draft_success(self, output_filepath: str):
        self._lock_ui(False)
        try:
            open_path(output_filepath)
        except Exception as e:
            messagebox.showwarning("완료 (열기 실패)", f"엑셀 파일이 생성되었으나 열지 못했습니다:\n{e}\n\n파일 경로: {output_filepath}")

    def _on_weekly_draft_error(self, err_msg: str):
        self._lock_ui(False)
        messagebox.showerror("오류", f"주간업무초안 작성 중 오류가 발생했습니다:\n{err_msg}")

    def on_weekly(self):
        try:
            weekly_script = Path(__file__).resolve().parent / "weekly" / "weekly.py"
            if weekly_script.exists():
                subprocess.Popen([sys.executable, str(weekly_script)])
            else:
                messagebox.showerror("오류", "weekly/weekly.py 파일을 찾을 수 없습니다.")
        except Exception as e:
            messagebox.showerror("오류", f"Weekly 실행 실패:\n{e}")

    def _run_query_worker(self, date_str: str, auth_email: str, target_account_id: str = None):
        try:
            api_token = read_text("jira_api_token.txt")
            # auth_email passed as arg (used for login)
            if not auth_email:
                 raise ValueError("인증용 이메일이 설정되지 않았습니다. (jira_api_email.txt)")
                 
            sess = get_session(auth_email, api_token)
            
            my_account_id = get_current_account_id(sess)
            # acountID.txt creation removed as per user request

            
            if not target_account_id:
                # Should not happen with new logic, but fallback
                target_account_id = my_account_id
                jql_author = "currentUser()"
            else:
                jql_author = f"'{target_account_id}'"

            jql = f"worklogAuthor = {jql_author} AND worklogDate = '{date_str}'"
            issue_keys = enhanced_search_issue_keys(sess, jql=jql, fields=["key"], page_size=100)
            if not issue_keys:
                df_display = pd.DataFrame(columns=[
                    "issueKey", "worklogId", "started", "timeSpent", "authorDisplayName", "commentText"
                ])
                total_hours = 0.0
                self.after(0, self._update_result, df_display, total_hours)
                return
            rows = []
            for key in issue_keys:
                for wl in iter_issue_worklogs(sess, key, page_size=100):
                    wl_author = wl.get("author", {}) or {}
                    wl_account = wl_author.get("accountId", "")
                    # 정확한 필터링: JQL로 1차 거르지만, worklogAuthor가 여러명일 수 있는 이슈 내에서
                    # 해당 날짜/해당 작성자의 worklog만 추려야 함.
                    if wl_account != target_account_id:
                        continue
                    started_raw = wl.get("started", "")
                    if not started_raw:
                        continue
                    def parse_started_date(started_str):
                        dt = datetime.strptime(started_str, "%Y-%m-%dT%H:%M:%S.%f%z")
                        return dt.date().isoformat()
                    if parse_started_date(started_raw) != date_str:
                        continue
                    row = {
                        "issueKey": key,
                        "worklogId": wl.get("id"),
                        "started": format_started_kor(started_raw),
                        "timeSpent": wl.get("timeSpent"),
                        "timeSpentSeconds": wl.get("timeSpentSeconds", 0) or 0,
                        "authorDisplayName": wl_author.get("displayName", ""),
                        "authorAccountId": wl_account,
                        "updated": wl.get("updated", ""),
                        "commentText": extract_comment_text(wl.get("comment")),
                    }
                    rows.append(row)
            df = pd.DataFrame(rows, columns=[
                "issueKey", "worklogId", "started", "timeSpent", "timeSpentSeconds",
                "authorDisplayName", "authorAccountId", "updated", "commentText"
            ])
            df_display = df.drop(columns=["timeSpentSeconds", "authorAccountId", "updated"], errors="ignore")
            if df.empty:
                total_hours = 0.0
            else:
                total_seconds = int(df["timeSpentSeconds"].sum())
                total_hours = total_seconds / 3600.0
            self.after(0, self._update_result, df_display, total_hours)
        except Exception as e:
            self.after(0, self._handle_error, e)

    def _update_result(self, df_display: pd.DataFrame, total_hours: float):
        self._df_display = df_display
        self._fill_table_from_df(df_display)
        in_range = 8.0 - 0.001 <= total_hours <= 9.0 + 0.001
        color = "black" if in_range else "red"
        self.lbl_status.config(text=f"전체합계시간: {total_hours:.2f} h", foreground=color)
        self._lock_ui(False)

    def _update_total_hours(self):
        total_hours = 0.0
        import re
        all_items = self.tree.get_children()
        for item in all_items:
            vals = self.tree.item(item, "values")
            if vals and len(vals) >= 4:
                time_spent_str = vals[3]
                tokens = re.findall(r'(\d+(?:\.\d+)?)\s*([wdhm])', time_spent_str.lower())
                if tokens:
                    for val_str, unit in tokens:
                        val = float(val_str)
                        if unit == 'w':
                            total_hours += val * 40
                        elif unit == 'd':
                            total_hours += val * 8
                        elif unit == 'h':
                            total_hours += val
                        elif unit == 'm':
                            total_hours += val / 60.0
                else:
                    try:
                        total_hours += float(time_spent_str)
                    except ValueError:
                        pass
        in_range = 8.0 - 0.001 <= total_hours <= 9.0 + 0.001
        color = "black" if in_range else "red"
        self.lbl_status.config(text=f"전체합계시간: {total_hours:.2f} h", foreground=color)

    def _handle_error(self, e: Exception):
        self._lock_ui(False)
        messagebox.showerror("오류", f"처리 중 오류가 발생했습니다:\n{e}")

    def _start_blinking(self, interval_ms: int = 500):
        """빨간색 인디케이터를 깜빡이기 시작한다 (작업 진행중 표시)."""
        self._stop_blinking()
        self._blink_on = True
        self._blink_tick(interval_ms)

    def _blink_tick(self, interval_ms: int):
        if not self._blink_on:
            return
        try:
            if not self.winfo_exists():
                return
            cur = self.progress.cget("text")
            self.progress.config(text="" if cur == "●" else "●")
            self._blink_after_id = self.after(interval_ms, self._blink_tick, interval_ms)
        except Exception:
            pass

    def _stop_blinking(self):
        """깜빡임을 멈추고 인디케이터를 켜진 상태로 복원한다."""
        self._blink_on = False
        if self._blink_after_id is not None:
            try:
                self.after_cancel(self._blink_after_id)
            except Exception:
                pass
            self._blink_after_id = None
        try:
            if self.winfo_exists():
                self.progress.config(text="●")
        except Exception:
            pass

    def _lock_ui(self, lock: bool):
        state = tk.DISABLED if lock else tk.NORMAL
        self.btn_query.config(state=state)
        self.btn_log_work.config(state=state)
        if hasattr(self, "btn_delete_worklog"):
            self.btn_delete_worklog.config(state=state)
        if lock:
            self.progress.config(foreground="red")
            self._start_blinking()
        else:
            self._stop_blinking()
            self.progress.config(foreground="green")

    def _clear_table(self):
        for item in self.tree.get_children():
            self.tree.delete(item)

    def _fill_table_from_df(self, df_display: pd.DataFrame):
        self._clear_table()
        if df_display is None or df_display.empty:
            return
        for _, row in df_display.iterrows():
            values = (
                row.get("issueKey", ""),
                row.get("worklogId", ""),
                row.get("started", ""),
                row.get("timeSpent", ""),
                row.get("authorDisplayName", ""),
                row.get("commentText", ""),
            )
            self.tree.insert("", tk.END, values=values)
        self._update_duplicate_tags()

    def _update_duplicate_tags(self):
        all_items = self.tree.get_children()
        started_values = []
        item_started_map = {}
        for item in all_items:
            vals = self.tree.item(item, "values")
            if vals and len(vals) >= 3:
                started_val = vals[2]
                started_values.append(started_val)
                item_started_map[item] = started_val
        
        counts = {}
        for val in started_values:
            counts[val] = counts.get(val, 0) + 1
        duplicate_started = {val for val, count in counts.items() if count > 1}
        
        for item, started_val in item_started_map.items():
            if started_val in duplicate_started:
                self.tree.item(item, tags=("duplicate",))
            else:
                self.tree.item(item, tags=())

    def _on_tree_double_click(self, event):
        region = self.tree.identify("region", event.x, event.y)
        if region != "cell":
            return
        rowid = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        if not rowid or not col or col == "#0":
            return
        col_index = int(col[1:]) - 1
        col_name = self.cols[col_index]
        values = self.tree.item(rowid, "values")
        if col_name == "issueKey":  # 이슈 상세 팝업
            issue_key = values[col_index]
            self.show_issue_info_popup(issue_key)
            return
        if col_name == "started":
            # Parse existing cell value for initial value
            initial_dt = None
            original_text = values[col_index]
            try:
                # Format: 2026-06-04(목) 08:32
                parts = original_text.split(")")
                date_part = parts[0].split("(")[0].strip()
                time_part = parts[1].strip()
                initial_dt = datetime.strptime(f"{date_part} {time_part}", "%Y-%m-%d %H:%M")
            except Exception:
                initial_dt = datetime.now()

            # 1. Date Picker
            dp = DatePickerDialog(self, initial_date=initial_dt.date())
            self.wait_window(dp)
            if dp.result is None:
                return # Cancelled

            # 2. Time Picker
            tp = TimePickerDialog(self, initial_time=initial_dt.time())
            self.wait_window(tp)
            if tp.result is None:
                return # Cancelled

            # Combine and format
            sel_date = dp.result
            sel_hour, sel_min = tp.result
            new_dt = datetime(sel_date.year, sel_date.month, sel_date.day, sel_hour, sel_min)
            new_dt_tz = new_dt.astimezone()
            
            display_val = format_started_kor(new_dt_tz.strftime("%Y-%m-%dT%H:%M:%S.000%z"))
            raw_val = new_dt_tz.strftime("%Y-%m-%dT%H:%M:%S.000%z")
            
            self._on_edit_finish(display_val, rowid, col_index, raw_value=raw_val)
            return

        if col_name not in ("timeSpent", "commentText"):
            return
        if self._entry_popup:
            self._entry_popup.destroy()
        x, y, width, height = self.tree.bbox(rowid, col)
        original_text = values[col_index]
        self._entry_popup = EntryPopup(
            self.tree, self.tree, rowid, col_index, original_text, self._on_edit_finish
        )
        self._entry_popup.place(x=x, y=y, width=width, height=height)
 
    def _on_edit_finish(self, new_value, rowid, col_index, raw_value=None):
        item_values = list(self.tree.item(rowid, "values"))
        colname = self.cols[col_index]
        old_value = item_values[col_index]
        item_values[col_index] = new_value
        self.tree.item(rowid, values=item_values)
        self._update_duplicate_tags()
        if colname == "timeSpent":
            self._update_total_hours()
        idx = list(self.tree.get_children()).index(rowid)
        if self._df_display is not None and not self._df_display.empty:
            try:
                self._df_display.at[self._df_display.index[idx], colname] = new_value
            except Exception:
                pass
        issue_key = item_values[self.cols.index("issueKey")]
        worklog_id = item_values[self.cols.index("worklogId")]
 
        def do_update():
            try:
                if colname == "timeSpent":
                    update_worklog_remote(
                        issue_key, worklog_id,
                        time_spent=new_value,
                        comment=None,
                        started=None,
                        api_token=self._api_token,
                        user_email=self._auth_email
                    )
                elif colname == "commentText":
                    update_worklog_remote(
                        issue_key, worklog_id,
                        time_spent=None,
                        comment=new_value,
                        started=None,
                        api_token=self._api_token,
                        user_email=self._auth_email
                    )
                elif colname == "started":
                    started_val = raw_value
                    if not started_val:
                        try:
                            # 2026-06-04(목) 08:32 -> ISO
                            parts = new_value.split(")")
                            date_part = parts[0].split("(")[0].strip()
                            time_part = parts[1].strip()
                            dt = datetime.strptime(f"{date_part} {time_part}", "%Y-%m-%d %H:%M")
                            started_val = dt.astimezone().strftime("%Y-%m-%dT%H:%M:%S.000%z")
                        except Exception:
                            started_val = datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S.000%z")
                    update_worklog_remote(
                        issue_key, worklog_id,
                        time_spent=None,
                        comment=None,
                        started=started_val,
                        api_token=self._api_token,
                        user_email=self._auth_email
                    )
            except Exception as e:
                # 오류 시 롤백
                self.after(0, lambda: messagebox.showerror("Jira 업데이트 실패", f"Jira Worklog 반영 오류: {e}"))
                item_values[col_index] = old_value
                self.after(0, lambda: self.tree.item(rowid, values=item_values))
                self.after(0, self._update_duplicate_tags)
                if colname == "timeSpent":
                    self.after(0, self._update_total_hours)
                if self._df_display is not None and not self._df_display.empty:
                    try:
                        self._df_display.at[self._df_display.index[idx], colname] = old_value
                    except Exception:
                        pass
        threading.Thread(target=do_update, daemon=True).start()
        self._entry_popup = None

    def show_issue_info_popup(self, issue_key):
        email_for_popup = self._user_email


        def extract_adf_text_with_newline(adf) -> str:
            """
            Atlassian Document Format dict에서 순수 텍스트만 추출하고,
            단락(문단, 헤딩, 리스트) 별로 줄바꿈을 삽입한다.
            """
            texts = []
            def walk(node):
                if isinstance(node, dict):
                    ntype = node.get("type")
                    # 텍스트 노드
                    if ntype == "text" and "text" in node:
                        texts.append(node["text"])
                    # 줄바꿈이 들어가는 주요 블록
                    elif ntype in ("paragraph", "heading", "listItem"):
                        for key in ("content", "children"):
                            if key in node and isinstance(node[key], list):
                                for child in node[key]:
                                    walk(child)
                        texts.append("\n")
                    # 일반 블록(리스트, 도큐먼트, etc)
                    else:
                        for key in ("content", "children"):
                            if key in node and isinstance(node[key], list):
                                for child in node[key]:
                                    walk(child)
                elif isinstance(node, list):
                    for child in node:
                        walk(child)
            walk(adf)
            # 줄바꿈 연속, 앞/뒤 공백 제거
            return "\n".join(line.strip() for line in "".join(texts).splitlines() if line.strip())

        def worker():
            try:
                # Ensure we have the email from entry if distinct from last query, 
                # but accessing entry from thread is bad practice. 
                # However, this worker is short lived.
                # Better to use self._user_email assuming query was run or user entered it.
                # For safety, let's capture it in show_issue_info_popup scope
                sess = get_session(self._auth_email, self._api_token)
                info = fetch_issue_info_enhanced(sess, issue_key)
                fields = []
                if info:
                    project = (info.get("project", "")).get("name", "")
                    summary = info.get("summary", "")
                    status = (info.get("status") or {}).get("name", "")
                    assignee = ((info.get("assignee") or {}).get("displayName", "")
                                if info.get("assignee") else "")
                    updated = info.get("updated", "")
                    creator = ((info.get("creator") or {}).get("displayName", "")
                                if info.get("creator") else "")
                    reporter = ((info.get("reporter") or {}).get("displayName", "")
                                if info.get("reporter") else "")
                    startdate = "Not Known" #info[0]["fields"].get("customfield_10429") if issues else None
                    duedate = info.get("duedate", "")
                    description = extract_adf_text_with_newline(info.get("description", ""))
                    fields = [
                        f"# Project: {project}",
                        f"",
                        f"Issue Key: {issue_key}",
                        f"Summary: {summary}",
                        f"Status: {status}",
                        f"Assignee: {assignee}",
                        f"Reporter: {reporter}",
                        f"Creator: {creator}",
                        f"Updated: {updated}",
                        f"Start Date: {startdate}",
                        f"Due Date: {duedate}",
                        f"",
                        f"",
                        f"# Description:",
                        f"",
                        f"{description}"
                    ]
                else:
                    fields = [f"Issue Key: {issue_key}", "이슈 상세 정보를 찾을 수 없습니다."]
                msg = "\n".join(fields)
                self.after(0, lambda: self._show_info_text_popup(f"Issue Info: {issue_key}", msg))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("이슈 정보 오류", str(e)))
        threading.Thread(target=worker, daemon=True).start()

    def _show_info_text_popup(self, title, msg):
        win = tk.Toplevel(self)
        win.title(title)
        width, height = _scaled_dialog_size(win, 400, 350)
        win.geometry(f"{width}x{height}")
        win.configure(bg=APP_BG)
        text = tk.Text(win, wrap="word", height=14, width=46, font="AppDefault",
                       relief="flat", highlightthickness=1,
                       highlightbackground=APP_BORDER, highlightcolor=APP_ACCENT,
                       background=APP_CARD_BG, foreground=APP_TEXT)
        text.insert(1.0, msg)
        text.configure(state=tk.DISABLED)
        text.pack(fill=tk.BOTH, expand=True, padx=12, pady=9)
        btn = ttk.Button(win, text="닫기", command=win.destroy)
        btn.pack(pady=(0, 10))

if __name__ == "__main__":
    app = JiraWorklogGUI()
    app.iconbitmap('robot_1211_V01.ico')
    app.mainloop()
