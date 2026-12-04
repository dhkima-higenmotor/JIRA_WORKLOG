"""JIRA_WORKLOG GUI/CLI 공용 도메인 로직.

이 모듈에는 화면(tkinter)에 의존하지 않는 순수 함수만 둔다. GUI와 CLI가
날짜 변환, 텍스트 추출, 주간업무초안 행 생성, 엑셀 저장을 **같은 코드**로
수행하도록 하기 위한 것이다. CLI의 일일 Worklog 집계
(``build_daily_rows``/``summarize_daily``)도 여기서 만든다.

설계 원칙
---------
* import 시 네트워크/엑셀(pandas) 모듈을 읽지 않는다. ``write_weekly_excel``
  호출 시점에만 pandas/openpyxl 을 가져온다 (CLI 조회 명령의 시작 속도 유지).
* Jira 응답의 started 표기는 환경에 따라 다르므로 ``parse_started`` 하나로
  ISO8601(``+0900``/``+09:00``/``Z``), GUI 표시형(``2026-12-04(금) 09:00``),
  단순 날짜/시간 문자열을 모두 받아들인다.
* 주간업무초안의 주차 경계/문구/정렬은 기존 GUI 동작과 동일하게 유지한다.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

# ─── 상수 ─────────────────────────────────────────────────────────────────────

WEEKDAYS_KOR = ("월", "화", "수", "목", "금", "토", "일")

WEEKLY_DRAFT_COLUMNS = ("주차", "업무내용", "작업날짜", "작성자")
TARGET_DAY_HOURS = (8.0, 9.0)

_TIME_TOKEN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(w|d|h|m)", re.IGNORECASE)
_KOR_DATETIME_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})\s*\([^)]*\)\s*(\d{1,2}):(\d{2})"
)


# ─── ADF / 텍스트 ─────────────────────────────────────────────────────────────

def extract_comment_text(adf: Any) -> str:
    """Jira ADF(worklog comment)에서 사람이 읽을 평문을 뽑는다.

    ``main.py`` GUI가 표에 표시하던 동작과 동일하게 텍스트/이모지/멘션을
    공백으로 이어 붙인다. 문자열이면 그대로 strip 해서 돌려준다.
    """
    try:
        if isinstance(adf, str):
            return adf.strip()
        texts: list[str] = []

        def walk(node: Any) -> None:
            if isinstance(node, dict):
                ntype = node.get("type")
                if ntype == "text" and "text" in node:
                    texts.append(str(node["text"]))
                elif ntype == "emoji":
                    short = (node.get("attrs") or {}).get("shortName")
                    if short:
                        texts.append(str(short))
                elif ntype == "mention":
                    m = node.get("attrs") or {}
                    label = m.get("text") or m.get("displayName") or m.get("id")
                    if label:
                        texts.append(str(label))
                for key in ("content", "children"):
                    if key in node and isinstance(node[key], list):
                        for child in node[key]:
                            walk(child)
            elif isinstance(node, list):
                for child in node:
                    walk(child)

        walk(adf)
        return " ".join(texts).strip()
    except Exception:
        return ""


# ─── 날짜/시간 ────────────────────────────────────────────────────────────────

def _local_tz():
    """현재 로컬 시간대 정보를 반환한다."""
    return datetime.now().astimezone().tzinfo


def parse_started(value: Any) -> datetime:
    """다양한 started 표기를 timezone-aware ``datetime`` 으로 변환한다.

    지원 형식::

        2026-12-04T09:00:00.000+0900   (Jira Cloud 기본)
        2026-12-04T09:00:00+09:00
        2026-12-04T09:00:00.000Z
        2026-12-04 09:00
        2026-12-04(금) 09:00           (GUI 표시형)
        2026-12-04                     (00:00)
        now / today                    (현재 / 오늘 00:00)

    timezone 이 없는 값은 로컬 시간대로 해석한다.
    """
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime.combine(value, time.min)
    else:
        text = str(value or "").strip()
        if not text:
            raise ValueError("started 값이 비어 있습니다.")
        lowered = text.lower()
        if lowered in {"now", "현재"}:
            dt = datetime.now()
        elif lowered in {"today", "오늘"}:
            dt = datetime.combine(date.today(), time.min)
        else:
            m = _KOR_DATETIME_RE.match(text)
            if m:
                text = f"{m.group(1)} {int(m.group(2)):02d}:{m.group(3)}"
            text = text.replace("Z", "+00:00")
            # +0900 처럼 콜론 없는 오프셋도 fromisoformat 이 처리하지만,
            # 공백으로 구분된 오프셋 등 변형을 위해 한 번 더 정규화한다.
            try:
                dt = datetime.fromisoformat(text)
            except ValueError:
                dt = _parse_with_formats(text)

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_local_tz())
    return dt


def _parse_with_formats(text: str) -> datetime:
    """fromisoformat 이 실패할 때 시도하는 보조 형식 목록."""
    formats = (
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d",
    )
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(
        "started 형식을 해석할 수 없습니다: "
        f"{text!r} (예: 2026-12-04T09:00:00.000+0900, '2026-12-04 09:00')"
    )


def normalize_started(value: Any) -> str:
    """Jira worklog API 가 받는 ISO8601 문자열로 정규화한다.

    GUI가 보내던 ``2026-12-04T09:00:00.000+0900`` 형식(밀리초 3자리)과
    동일하게 맞춘다.
    """
    dt = parse_started(value).replace(microsecond=0)
    return f"{dt.strftime('%Y-%m-%dT%H:%M:%S')}.000{dt.strftime('%z')}"


def format_started_kor(value: Any) -> str:
    """``2026-12-04(금) 09:00`` 형태로 표시한다 (해석 실패 시 원문)."""
    try:
        dt = parse_started(value)
        return (
            f"{dt.year:04d}-{dt.month:02d}-{dt.day:02d}"
            f"({WEEKDAYS_KOR[dt.weekday()]}) {dt.hour:02d}:{dt.minute:02d}"
        )
    except Exception:
        return str(value or "")


def week_bounds(ref_date: Any) -> dict[str, date]:
    """기준 날짜가 속한 주(월~일)와 다음 주의 시작/종료일을 반환한다."""
    if isinstance(ref_date, datetime):
        ref = ref_date.date()
    elif isinstance(ref_date, date):
        ref = ref_date
    else:
        ref = datetime.strptime(str(ref_date), "%Y-%m-%d").date()

    start_week1 = ref - timedelta(days=ref.weekday())
    end_week1 = start_week1 + timedelta(days=6)
    start_week2 = start_week1 + timedelta(days=7)
    end_week2 = start_week2 + timedelta(days=6)
    return {
        "start_week1": start_week1,
        "end_week1": end_week1,
        "start_week2": start_week2,
        "end_week2": end_week2,
    }


def validate_date_str(date_str: Any) -> str:
    """``YYYY-MM-DD`` 형식인지 검증하고 그대로 돌려준다."""
    text = str(date_str or "").strip()
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(
            f"날짜 형식이 올바르지 않습니다: {text!r} (예: 2026-12-04)"
        ) from exc
    return text


# ─── 시간 문자열 ──────────────────────────────────────────────────────────────

def time_spent_to_seconds(value: Any) -> float:
    """``2h``, ``1d 4h``, ``30m``, ``1.5h`` 같은 표기를 초로 환산한다.

    Jira 가 ``timeSpentSeconds`` 를 주지 않는 경우의 보조 계산이며, GUI의
    합계 계산과 같은 단위(주 40h, 일 8h)를 사용한다.
    """
    if value is None:
        return 0.0
    text = str(value).strip().lower()
    if not text:
        return 0.0
    tokens = _TIME_TOKEN_RE.findall(text)
    if not tokens:
        try:
            return max(0.0, float(text) * 3600.0)  # 숫자만 있으면 시간(h) 취급
        except ValueError:
            return 0.0

    total = 0.0
    for raw, unit in tokens:
        try:
            val = float(raw)
        except ValueError:
            continue
        if unit == "w":
            total += val * 40 * 3600
        elif unit == "d":
            total += val * 8 * 3600
        elif unit == "h":
            total += val * 3600
        elif unit == "m":
            total += val * 60
    return total


# ─── 워크로그 수집/행 생성 ────────────────────────────────────────────────────

def iter_issue_worklog_pairs(
    issue_keys: Iterable[str], iter_issue_worklogs: Any
) -> Iterator[tuple[str, dict]]:
    """이슈 키 목록과 worklog 이터레이터를 ``(issue_key, worklog)`` 로 편다.

    ``iter_issue_worklogs(issue_key)`` 는 GUI의 ``iter_issue_worklogs`` 처럼
    worklog dict 를 yield 하는 호출 가능 객체면 된다. 네트워크 로직을 이 모듈
    밖에 두어 GUI/CLI 가 각자의 세션 구현을 그대로 사용하게 한다.
    """
    for key in issue_keys:
        for wl in iter_issue_worklogs(key):
            yield key, wl


def build_daily_rows(
    pairs: Iterable[tuple[str, dict]],
    account_id: str,
    date_str: str,
) -> list[dict]:
    """특정 사용자/날짜의 worklog 행을 만든다 (GUI 조회 표와 같은 필드).

    반환 행은 ``issueKey``, ``worklogId``, ``started``, ``started_raw``,
    ``timeSpent``, ``timeSpentSeconds``, ``authorDisplayName``,
    ``authorAccountId``, ``commentText``, ``started_dt`` 를 가진다.
    """
    target_date = validate_date_str(date_str)
    rows: list[dict] = []
    for key, wl in pairs:
        author = wl.get("author") or {}
        if author.get("accountId") != account_id:
            continue
        started_raw = wl.get("started") or ""
        if not started_raw:
            continue
        try:
            started_dt = parse_started(started_raw)
        except ValueError:
            continue
        if started_dt.date().isoformat() != target_date:
            continue

        seconds = wl.get("timeSpentSeconds")
        if seconds is None:
            seconds = int(time_spent_to_seconds(wl.get("timeSpent")))
        rows.append(
            {
                "issueKey": key,
                "worklogId": wl.get("id"),
                "started": format_started_kor(started_dt),
                "started_raw": started_raw,
                "started_dt": started_dt,
                "timeSpent": wl.get("timeSpent") or "",
                "timeSpentSeconds": int(seconds or 0),
                "authorDisplayName": author.get("displayName", ""),
                "authorAccountId": author.get("accountId", ""),
                "commentText": extract_comment_text(wl.get("comment")),
            }
        )

    rows.sort(key=lambda r: (r["started_dt"], str(r["issueKey"]), str(r["worklogId"])))
    return rows


def duplicate_started_groups(rows: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    """시작 시간이 겹치는 worklog 그룹을 반환한다 (GUI 빨간색 표시와 동일)."""
    groups: dict[str, list[str]] = {}
    for row in rows:
        started = str(row.get("started") or "")
        if not started:
            continue
        groups.setdefault(started, []).append(str(row.get("worklogId") or ""))
    return {k: v for k, v in groups.items() if len(v) > 1}


def summarize_daily(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """일일 행의 합계/8~9시간 범위/중복 여부를 계산한다."""
    total_seconds = sum(int(row.get("timeSpentSeconds") or 0) for row in rows)
    total_hours = total_seconds / 3600.0
    low, high = TARGET_DAY_HOURS
    duplicates = duplicate_started_groups(rows)
    return {
        "total_seconds": total_seconds,
        "total_hours": total_hours,
        "in_range": (low - 0.001) <= total_hours <= (high + 0.001),
        "target_range": {"min": low, "max": high},
        "duplicate_started": duplicates,
        "has_duplicates": bool(duplicates),
    }


def build_weekly_draft_rows(
    pairs: Iterable[tuple[str, dict]],
    account_id: str,
    ref_date: Any,
) -> list[dict]:
    """주간업무초안(금주/다음주) 행을 만든다.

    GUI ``_run_weekly_draft_worker`` 와 동일하게 금주는 `` 완료``, 다음주는
    `` 목표`` 접미사를 붙이고 업무내용 문자열 기준으로 정렬한다.
    """
    bounds = week_bounds(ref_date)
    start_week1 = bounds["start_week1"]
    end_week1 = bounds["end_week1"]
    end_week2 = bounds["end_week2"]

    rows: list[dict] = []
    for _key, wl in pairs:
        author = wl.get("author") or {}
        if author.get("accountId") != account_id:
            continue
        started_raw = wl.get("started") or ""
        if not started_raw:
            continue
        try:
            dt = parse_started(started_raw)
        except ValueError:
            continue
        wl_date = dt.date()
        if not (start_week1 <= wl_date <= end_week2):
            continue

        is_this_week = start_week1 <= wl_date <= end_week1
        week_label = "금주" if is_this_week else "다음주"
        suffix = " 완료" if is_this_week else " 목표"
        rows.append(
            {
                "주차": week_label,
                "업무내용": extract_comment_text(wl.get("comment")),
                "작업날짜": dt.strftime("%m/%d") + suffix,
                "작성자": author.get("displayName", ""),
            }
        )

    rows.sort(key=lambda row: str(row.get("업무내용") or ""))
    return rows


# ─── 엑셀 출력 ────────────────────────────────────────────────────────────────

def write_weekly_excel(rows: Sequence[Mapping[str, Any]], output_path: str | Path) -> Path:
    """주간업무초안 행을 ``output/<날짜>.xlsx`` 로 저장한다.

    기존 GUI와 같은 pandas/openpyxl 서식(컬럼 순서, 자동 너비)을 사용한다.
    """
    import pandas as pd
    from openpyxl.utils import get_column_letter

    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    columns = list(WEEKLY_DRAFT_COLUMNS)
    if rows:
        df = pd.DataFrame(list(rows))[columns]
    else:
        df = pd.DataFrame(columns=columns)

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        df.to_excel(writer, index=False)
        ws = writer.sheets["Sheet1"]
        for col in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col[0].column)
            for cell in col:
                if cell.value is not None:
                    for line in str(cell.value).split("\n"):
                        line_len = sum(2 if ord(ch) > 127 else 1 for ch in line)
                        if line_len > max_len:
                            max_len = line_len
            ws.column_dimensions[col_letter].width = max(max_len + 4, 10)

    return path


# ─── 기타 ─────────────────────────────────────────────────────────────────────

def open_path(path: str | Path) -> None:
    """OS 기본 연결 프로그램으로 파일/폴더를 연다 (GUI의 즉시 열기와 동일)."""
    target = str(Path(path))
    if sys.platform == "win32":
        os.startfile(target)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])
