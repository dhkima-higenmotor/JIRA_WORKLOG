# -*- coding: utf-8 -*-
"""
higen_attd_cui.py — HIGEN 인사정보시스템 근태 원클릭 승인 도구 (CUI / CLI)

GUI(higen_attd.py)의 모든 기능을 터미널(대화형 CUI 및 원샷 서브커맨드 CLI)에서
동일한 DB 저장 프로시저·자격증명(CredMan)·안전장치(DRY-RUN/LIVE)·감사로그로
수행한다.

실행 예:
  대화형 CUI : run_higen_attd_cui.bat  (또는 higen_attd.py cui)
  근태 조회  : higen_attd.py list [--ym 2026/12] [-1 Y] [-2 all] [--sort status_pending]
  행 상세    : higen_attd.py detail 1
  원클릭 승인: higen_attd.py approve --rows 1,2,3 [--apply]
  부서 관리  : higen_attd.py depts [--refresh] / higen_attd.py dept 기구1팀
  모드 전환  : higen_attd.py mode [live|dry-run]
  코드 안내  : higen_attd.py codes [--columns|--attd|--status|--search 휴가]
  진단 파일  : higen_attd.py diag
  자격증명   : higen_attd.py login [--logout]
"""
from __future__ import annotations

import argparse
import getpass
import json
import re
import shlex
import sys
import unicodedata
from datetime import datetime
from typing import Sequence

import higen_attd as core


# ---------------------------------------------------------------- CJK 테이블 유틸
def disp_width(text: str) -> int:
    """터미널 표시 폭 계산 (한글/전각=2, ASCII=1)."""
    w = 0
    for ch in text:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            w += 2
        else:
            w += 1
    return w


def truncate_cjk(text: str, max_width: int) -> str:
    """표시 폭 기준으로 문자열을 안전하게 자른다."""
    if max_width <= 0 or disp_width(text) <= max_width:
        return text
    if max_width == 1:
        return "…"
    out = []
    cur = 0
    for ch in text:
        cw = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if cur + cw > max_width - 1:
            break
        out.append(ch)
        cur += cw
    return "".join(out) + "…"


def pad_cjk(text: str, width: int, align: str = "left") -> str:
    """표시 폭을 고려한 좌/우/가운데 정렬 패딩."""
    s = truncate_cjk(text, width)
    pad = max(0, width - disp_width(s))
    if align == "right":
        return (" " * pad) + s
    if align == "center":
        left = pad // 2
        return (" " * left) + s + (" " * (pad - left))
    return s + (" " * pad)


def format_table(
    headers: list[str],
    rows: list[list[str]],
    aligns: list[str] | None = None,
    max_col_widths: list[int] | None = None,
) -> str:
    """한글 폭 보정이 적용된 깔끔한 CUI 테이블 문자열 생성."""
    ncols = len(headers)
    if aligns is None:
        aligns = ["left"] * ncols
    widths = [disp_width(h) for h in headers]
    for row in rows:
        for i in range(min(ncols, len(row))):
            w = disp_width(row[i])
            if w > widths[i]:
                widths[i] = w
    if max_col_widths:
        for i, mw in enumerate(max_col_widths):
            if mw and i < ncols:
                widths[i] = min(widths[i], mw)

    sep = "-+-".join("-" * w for w in widths)
    hdr_line = " | ".join(
        pad_cjk(headers[i], widths[i], "center") for i in range(ncols)
    )
    lines = [hdr_line, sep]
    for row in rows:
        cells = [
            pad_cjk(row[i] if i < len(row) else "", widths[i], aligns[i])
            for i in range(ncols)
        ]
        lines.append(" | ".join(cells))
    return "\n".join(lines)


# ---------------------------------------------------------------- 입력 파싱 헬퍼
_FILTER_ALIASES = {
    "": "",
    "all": "",
    "전체": "",
    "*": "",
    "a": "A",
    "미승인": "A",
    "a (미승인)": "A",
    "y": "Y",
    "승인": "Y",
    "y (승인)": "Y",
    "n": "N",
    "부결": "N",
    "n (부결)": "N",
}

_SORT_ALIASES = {
    "default": "default",
    "기본": "default",
    "date": "date",
    "날짜": "date",
    "일자": "date",
    "name": "name",
    "이름": "name",
    "성명": "name",
    "empno": "empno",
    "사번": "empno",
    "status_pending": "status_pending",
    "pending": "status_pending",
    "상태": "status_pending",
    "미승인": "status_pending",
    "status_1st": "status_1st",
    "1st": "status_1st",
    "1차": "status_1st",
    "status_2nd": "status_2nd",
    "2nd": "status_2nd",
    "2차": "status_2nd",
    "datatcd1": "datatcd1",
    "code": "datatcd1",
    "근태코드": "datatcd1",
    "tottime": "tottime",
}


def normalize_filter_arg(value: str | None, default: str = "") -> str:
    """CUI 필터 인자(Y/A/N/all/전체 등)를 SP 코드('', 'A', 'Y', 'N')로 변환."""
    if value is None:
        return default
    key = value.strip().lower()
    if key in _FILTER_ALIASES:
        return _FILTER_ALIASES[key]
    raise ValueError(
        f"지원하지 않는 승인 상태 필터입니다: {value!r} "
        "(가능 값: all/전체, A/미승인, Y/승인, N/부결)"
    )


def normalize_sort_arg(value: str | None, default: str = "status_pending") -> str:
    """CUI 정렬 인자(프리셋, 별칭, 또는 col:<컬럼명>)를 sort_rows 키로 변환."""
    if value is None or not value.strip():
        return default
    raw = value.strip()
    low = raw.lower()
    if low in _SORT_ALIASES:
        return _SORT_ALIASES[low]
    if low.startswith("col:"):
        col_part = raw[4:].strip()
        if not col_part:
            raise ValueError("col:<컬럼명> 형식으로 컬럼명을 지정하십시오.")
        hit = core._COLUMN_META_LOWER.get(col_part.lower())
        return f"col:{hit[0]}" if hit else f"col:{col_part}"
    hit = core._COLUMN_META_LOWER.get(low)
    if hit:
        return f"col:{hit[0]}"
    valid = ", ".join(k for k, _, _ in core.SORT_PRESETS)
    raise ValueError(
        f"지원하지 않는 정렬 기준입니다: {value!r} "
        f"(가능 값: {valid} 또는 col:<컬럼명>)"
    )


def parse_row_indices(spec: str, total: int) -> list[int]:
    """1-based 행 번호/범위 문자열('1,3,5-7' 또는 'all')을 0-based 인덱스 목록으로 변환."""
    s = (spec or "").strip()
    if not s:
        raise ValueError("행 번호를 입력하십시오. (예: 1,2,5-7 또는 all)")
    if total <= 0:
        raise ValueError("조회된 행이 없습니다.")
    if s.lower() in ("all", "*", "전체"):
        return list(range(total))
    indices: set[int] = set()
    tokens = [t for t in re.split(r"[\s,]+", s) if t]
    for tok in tokens:
        if "-" in tok:
            parts = tok.split("-", 1)
            if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
                raise ValueError(f"잘못된 행 범위입니다: {tok!r}")
            start, end = int(parts[0]), int(parts[1])
            if start > end:
                start, end = end, start
            if start < 1 or end > total:
                raise ValueError(f"행 번호 범위 초과({tok}): 1 ~ {total} 사이여야 합니다.")
            indices.update(range(start - 1, end))
        else:
            if not tok.isdigit():
                raise ValueError(f"잘못된 행 번호입니다: {tok!r}")
            idx = int(tok)
            if idx < 1 or idx > total:
                raise ValueError(f"행 번호 범위 초과({idx}): 1 ~ {total} 사이여야 합니다.")
            indices.add(idx - 1)
    return sorted(indices)


def filter_rows_extra(
    rows: list[dict],
    empno: str = "",
    name: str = "",
    ymd: str = "",
    pending_only: bool = False,
) -> list[dict]:
    """사번/이름/일자/미승인여부 클라이언트 추가 필터."""
    out = list(rows)
    if empno:
        e = empno.strip()
        out = [r for r in out if e in str(r.get("SWEMPNO", "")).strip()]
    if name:
        n = name.strip()
        out = [r for r in out if n in str(r.get("SWKORNAME", "")).strip()]
    if ymd:
        d = re.sub(r"\D", "", ymd)
        out = [
            r for r in out
            if d in re.sub(r"\D", "", str(r.get("DATYMD", "")))
        ]
    if pending_only:
        out = [
            r for r in out
            if str(r.get("ATD1STAPP", "")).strip().upper() == "A"
            or str(r.get("ATD2NDAPP", "")).strip().upper() == "A"
        ]
    return out


def format_sort_label(sort_mode: str, sort_desc: bool) -> str:
    arrow = "▼ 내림차순" if sort_desc else "▲ 오름차순"
    if sort_mode in core._SORT_KEY_TO_LABEL:
        base = core._SORT_KEY_TO_LABEL[sort_mode]
    elif sort_mode.startswith("col:"):
        col = sort_mode[4:]
        base = f"직접정렬: {core.get_column_meta(col)['title']}({col})"
    else:
        base = sort_mode
    return f"{base} ({arrow})"


# ---------------------------------------------------------------- 인증 & 조회 공통
def cui_authenticate(
    cfg: dict,
    force_prompt: bool = False,
    quiet: bool = False,
) -> tuple[object, str, dict, dict[str, str], str]:
    """CredMan 자동 로그인 또는 콘솔 입력으로 접속·검증 후 (conn, user, info, depts, updated) 반환."""
    conn = core.connect(cfg)
    user = ""
    info: dict = {}

    if not force_prompt:
        saved_user, saved_pw = core.cred_read()
        if saved_user and saved_pw:
            ok, _msg, info = core.verify_login(conn, saved_user, saved_pw)
            if ok:
                user = saved_user
                core.audit(
                    "LOGIN", "OK",
                    f"cui server={cfg['server']} level={info.get('level', '?')}",
                    user=user,
                )
            else:
                try:
                    core.cred_delete()
                except Exception:
                    pass
                if not quiet:
                    print("[안내] 저장된 자격증명이 유효하지 않아 재로그인이 필요합니다.",
                          file=sys.stderr)

    if not user:
        if not sys.stdin.isatty():
            conn.close()
            raise RuntimeError(
                "저장된 자격증명이 없습니다. 터미널에서 'higen_attd.py login'으로 먼저 로그인하십시오."
            )
        for attempt in range(3):
            u = input("사번: ").strip()
            pw = getpass.getpass("비밀번호: ")
            if not u or not pw:
                print("사번과 비밀번호를 모두 입력하십시오.", file=sys.stderr)
                continue
            ok, msg, info = core.verify_login(conn, u, pw)
            if ok:
                user = u
                core.audit(
                    "LOGIN", "OK",
                    f"cui server={cfg['server']} level={info.get('level', '?')}",
                    user=user,
                )
                save_ans = input("이 기기(Windows 자격증명 관리자)에 저장하시겠습니까? [Y/n]: ").strip().lower()
                if save_ans in ("", "y", "yes"):
                    try:
                        core.cred_write(u, pw)
                        if not quiet:
                            print("자격증명을 Windows 자격증명 관리자에 저장했습니다.")
                    except Exception as e:
                        print(f"[경고] 자격증명 저장 실패: {e}", file=sys.stderr)
                break
            core.audit("LOGIN", "FAIL", f"cui {msg}", user=u)
            print(f"로그인 실패({attempt + 1}/3): {msg}", file=sys.stderr)
        if not user:
            conn.close()
            raise RuntimeError("로그인에 실패했습니다.")

    try:
        core.load_attendance_codes(conn)
    except Exception:
        pass

    depts, updated = core.load_departments()
    if not depts or not core.resolve_dept_code(cfg.get("dept_name", ""), depts):
        try:
            scanned = core.scan_departments(conn)
            if scanned:
                depts = scanned
                updated = core.save_departments(scanned)
        except Exception as e:
            if not quiet:
                print(f"[경고] 부서 목록 스캔 실패: {str(e).splitlines()[0]}",
                      file=sys.stderr)

    code = core.resolve_dept_code(cfg.get("dept_name", ""), depts)
    if code:
        cfg["dept_code"] = code

    return conn, user, info, depts, updated


def run_query_once(
    conn,
    cfg: dict,
    departments: dict[str, str],
    ym: str,
    f1: str,
    f2: str,
    sort_mode: str,
    sort_desc: bool,
    dept_override: str = "",
    empno: str = "",
    name: str = "",
    ymd: str = "",
    pending_only: bool = False,
) -> tuple[list[str], list[dict], int, str, str, str]:
    """조회 SP 실행 + 부서 필터 + 추가 필터 + 정렬."""
    ym_clean = (ym or datetime.now().strftime("%Y/%m")).strip().replace("-", "/")
    if not re.match(r"^\d{4}/\d{2}$", ym_clean):
        raise ValueError("기준월 형식은 YYYY/MM 이어야 합니다. (예: 2026/12)")

    q_cfg = dict(cfg)
    if dept_override:
        q_cfg["dept_name"] = dept_override.strip()
    resolved = core.resolve_dept_code(q_cfg.get("dept_name", ""), departments)
    if resolved:
        q_cfg["dept_code"] = resolved
    elif departments:
        q_cfg["dept_code"] = ""

    f_ymd, t_ymd = core.month_range(ym_clean, core.DATE_FMT)
    sql = core.build_sel_sql(q_cfg, f_ymd, t_ymd, f1, f2)
    cols, raw = core.fetch_rows(conn, sql)
    filtered = core.dept_filter(q_cfg, raw)
    filtered = filter_rows_extra(
        filtered, empno=empno, name=name, ymd=ymd, pending_only=pending_only
    )
    sorted_rows = core.sort_rows(filtered, sort_mode, sort_desc)
    core.audit("QUERY", "OK", f"cui rows={len(sorted_rows)}", sql=sql)
    return cols, sorted_rows, len(raw), f_ymd, t_ymd, sql


# ---------------------------------------------------------------- 출력 포맷터
def render_attendance_table(rows: list[dict], cols: list[str] | None = None) -> str:
    """GUI 기본 표시 컬럼(8개) + 1-based 행 번호로 CUI 테이블 렌더링."""
    show = [c for c in core.DEFAULT_SHOW_COLS if not cols or c in cols]
    if not show:
        show = list(core.DEFAULT_SHOW_COLS)

    headers = ["#"] + [core.get_column_meta(c)["header"] for c in show]
    aligns = ["right"] + [
        "right" if core.get_column_meta(c)["anchor"] == "e"
        else ("center" if core.get_column_meta(c)["anchor"] == "center" else "left")
        for c in show
    ]
    table_rows = []
    for idx, r in enumerate(rows, start=1):
        vals = [str(idx)] + [core.format_display_cell(c, r.get(c, "")) for c in show]
        table_rows.append(vals)
    return format_table(headers, table_rows, aligns=aligns)


def render_row_detail(row: dict, idx: int | None = None) -> str:
    """특정 근태 행의 전체 SP 컬럼 상세 표 생성."""
    name = str(row.get("SWKORNAME", "")).strip()
    emp = str(row.get("SWEMPNO", "")).strip()
    ymd = core.format_display_cell("DATYMD", row.get("DATYMD", ""))
    prefix = f"[#{idx}] " if idx is not None else ""
    title = f"=== {prefix}근태 상세: {name}({emp}) {ymd} ==="

    headers = ["DB 컬럼명", "한글명", "값", "설명"]
    aligns = ["left", "center", "left", "left"]
    data = []
    for k, v in row.items():
        col_name = k if k else "DATBAKCD"
        meta = core.get_column_meta(col_name)
        data.append([
            col_name,
            meta["title"],
            core.format_display_cell(col_name, v),
            meta["desc"].replace("\n", " "),
        ])
    return title + "\n" + format_table(headers, data, aligns=aligns, max_col_widths=[14, 14, 24, 58])


def render_codes_help(
    section: str = "all",
    search: str = "",
) -> str:
    """컬럼·승인상태·근태코드 안내 텍스트 생성."""
    parts: list[str] = []
    kw = (search or "").strip().lower()

    if section in ("all", "status"):
        parts.append(
            "[승인 상태 코드 (ATD1STAPP / ATD2NDAPP)]\n"
            "  • A = 미승인 : 아직 승인 처리되지 않은 대기 상태\n"
            "  • Y = 승인   : 승인 완료 상태\n"
            "  • N = 부결   : 반려/부결 상태\n"
            "  ※ 앱 규칙: '1차 승인(Y)이 완료된 자료만 2차 승인을 진행' — "
            "원클릭 승인 시 1차(Y)→2차(Y) 순서로 자동 처리됩니다."
        )

    if section in ("all", "columns"):
        default_set = set(core.DEFAULT_SHOW_COLS)
        col_rows = []
        for col, meta in core.COLUMN_META.items():
            desc_1 = meta["desc"].replace("\n", " ")
            if kw and kw not in col.lower() and kw not in meta["title"].lower() and kw not in desc_1.lower():
                continue
            scope = "기본표시" if col in default_set else "상세조회"
            col_rows.append([scope, col, meta["title"], desc_1])
        parts.append(
            f"[테이블 컬럼 설명 (기본 표시 {len(core.DEFAULT_SHOW_COLS)}개 + SP 전체 컬럼)]\n"
            + (
                format_table(
                    ["구분", "DB 컬럼명", "한글명", "의미 설명"],
                    col_rows,
                    aligns=["center", "left", "center", "left"],
                    max_col_widths=[10, 14, 14, 64],
                )
                if col_rows else "  (일치하는 컬럼 없음)"
            )
        )

    if section in ("all", "attd"):
        atcd_rows = []
        for code, (gunm, cdnm) in sorted(
            core.ATTENDANCE_CODE_MAP.items(),
            key=lambda kv: (0 if kv[0].isalpha() else 1, kv[0]),
        ):
            if kw and kw not in code.lower() and kw not in gunm.lower() and kw not in cdnm.lower():
                continue
            atcd_rows.append([code, gunm, cdnm])
        parts.append(
            f"[근태코드 목록 (DATATCD1 — gisinsq0..INSTC05, {len(atcd_rows)}건)]\n"
            + (
                format_table(
                    ["코드", "분류(ATGUNM)", "의미(ATCDNM)"],
                    atcd_rows,
                    aligns=["center", "center", "left"],
                )
                if atcd_rows else "  (일치하는 근태코드 없음)"
            )
        )

    return "\n\n".join(parts)


# ---------------------------------------------------------------- 대화형 CUI
class InteractiveCUI:
    """GUI의 모든 동작을 그대로 수행하는 대화형 터미널 세션."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.conn = None
        self.user = ""
        self.info: dict = {}
        self.departments: dict[str, str] = {}
        self.departments_updated = ""

        # GUI 최초 기동 디폴트 상태와 동일
        self.ym = datetime.now().strftime("%Y/%m")
        self.f1 = "Y"
        self.f2 = ""
        self.sort_mode = "status_pending"
        self.sort_desc = False

        self.last_cols: list[str] = []
        self.raw_rows: list[dict] = []
        self.rows: list[dict] = []

    def _mode(self) -> str:
        return "LIVE" if self.cfg.get("live_mode") else "DRY-RUN"

    def _prompt(self) -> str:
        f1_disp = self.f1 if self.f1 else "전체"
        f2_disp = self.f2 if self.f2 else "전체"
        arrow = "▼" if self.sort_desc else "▲"
        sort_short = core._SORT_KEY_TO_LABEL.get(self.sort_mode, self.sort_mode)
        return (
            f"\n[{self.cfg['dept_name']} | {self.ym} | "
            f"1차:{f1_disp} 2차:{f2_disp} | {sort_short} {arrow} | {self._mode()}] > "
        )

    def _print_help(self) -> None:
        print(
            "\n=== CUI 명령어 안내 ===\n"
            "  l, list                 현재 조건으로 DB 재조회 (GUI F5)\n"
            "  show                    현재 조회된 테이블 다시 표시\n"
            "  ym <YYYY/MM>            기준월 변경 후 재조회 (예: ym 2026/11)\n"
            "  f1 <all|A|Y|N>          1차 승인 필터 변경 후 재조회 (기본: Y)\n"
            "  f2 <all|A|Y|N>          2차 승인 필터 변경 후 재조회 (기본: all)\n"
            "  sort [기준] [asc|desc]  정렬 변경 (date, name, empno, pending, 1st, 2nd, code, default, col:<컬럼>)\n"
            "  dir                     오름차순(▲) / 내림차순(▼) 전환\n"
            "  d <번호>, detail <번호>  해당 행의 전체 20개 컬럼 상세 보기\n"
            "  a <번호/범위/all>       원클릭 승인 (예: a 1 3 5-7 / a all)\n"
            "  dept [부서명|번호]      부서 목록 표시 및 기본 부서 변경 (GUI 설정)\n"
            "  refresh                 DB에서 부서 목록 재스캔·저장 (GUI Refresh)\n"
            "  mode [live|dry]         LIVE / DRY-RUN 모드 확인 또는 전환\n"
            "  codes [status|columns|attd|<검색어>]  컬럼·승인상태·근태코드 안내 (GUI F1)\n"
            "  diag                    진단 JSON 내보내기\n"
            "  h, help, ?              이 도움말 표시\n"
            "  q, quit, exit           종료"
        )

    def _print_table(self) -> None:
        print(
            "\n승인 코드: [A] 미승인 · [Y] 승인 · [N] 부결  |  "
            "정렬: " + format_sort_label(self.sort_mode, self.sort_desc)
        )
        if not self.rows:
            print("(조회된 근태 행이 없습니다.)")
            return
        print(render_attendance_table(self.rows, self.last_cols))
        print(f"총 {len(self.rows)}행  (상세: 'd 번호', 승인: 'a 번호/범위', 도움말: 'h')")

    def _do_query(self) -> None:
        try:
            cols, rows, raw_cnt, f_ymd, t_ymd, _sql = run_query_once(
                self.conn, self.cfg, self.departments,
                self.ym, self.f1, self.f2,
                self.sort_mode, self.sort_desc,
            )
            self.last_cols = cols
            self.raw_rows = list(rows)
            self.rows = rows
            print(
                f"조회 완료: {len(self.rows)}행 (전체 {raw_cnt}행) — "
                f"{f_ymd} ~ {t_ymd}  [{self._mode()}]"
            )
            self._print_table()
        except Exception as e:
            msg = str(e).splitlines()[0]
            print(f"[오류] 조회 실패: {msg}")
            core.audit("QUERY", "FAIL", f"cui {msg}")

    def _do_approve(self, args: list[str]) -> None:
        if not args:
            print("사용법: a <행번호/범위/all>  (예: a 1,2,5-7 또는 a all)")
            return
        try:
            indices = parse_row_indices(" ".join(args), len(self.rows))
        except ValueError as e:
            print(f"[오류] {e}")
            return
        sel = [self.rows[i] for i in indices]
        stmts = core.build_approve_stmts(self.cfg, sel, self.user)
        actionable = [s for s in stmts if not s[2]]
        if not actionable:
            print("승인할 항목이 없습니다 (선택된 행이 모두 승인 완료 상태입니다).")
            return

        mode = self._mode()
        print(f"\n=== 승인 미리보기 (모드: {mode}, 실행 대상: {len(actionable)}건) ===")
        for s in actionable[:15]:
            print(f"  • {s[0]}")
        if len(actionable) > 15:
            print(f"  ... 외 {len(actionable) - 15}건")
        if mode == "LIVE":
            ans = input("\n[LIVE] 실제 DB에 반영합니다. 계속하시겠습니까? [y/N]: ").strip().lower()
        else:
            ans = input("\n[DRY-RUN] DB에 쓰지 않고 SQL 미리보기·로그만 기록합니다. 진행? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            print("승인을 취소했습니다.")
            return
        ok, fail = core.execute_approvals(self.cfg, self.conn, stmts, self.user)
        print(f"승인 완료: 성공 {ok}, 실패 {fail}  [{mode}]")
        if mode == "LIVE":
            self._do_query()

    def _do_dept(self, args: list[str]) -> None:
        names = sorted(self.departments.keys())
        if not args:
            print(
                f"\n현재 부서: {self.cfg.get('dept_name')} "
                f"(저장 목록: {len(names)}개"
                f"{', 갱신: ' + self.departments_updated if self.departments_updated else ''})"
            )
            if not names:
                print("저장된 부서 목록이 없습니다. 'refresh' 명령으로 DB에서 스캔하십시오.")
                return
            rows = [
                [str(i), nm, "◀ 현재" if nm == self.cfg.get("dept_name") else ""]
                for i, nm in enumerate(names, start=1)
            ]
            print(format_table(["#", "부서명", "선택"], rows, aligns=["right", "left", "center"]))
            print("변경: 'dept <번호>' 또는 'dept <부서명>'  |  재스캔: 'refresh'")
            return

        target = " ".join(args).strip()
        if target.isdigit():
            idx = int(target)
            if idx < 1 or idx > len(names):
                print(f"[오류] 부서 번호 범위 초과: 1 ~ {len(names)}")
                return
            selected = names[idx - 1]
        else:
            if target not in self.departments:
                matches = [nm for nm in names if target in nm]
                if len(matches) == 1:
                    selected = matches[0]
                elif matches:
                    print(f"여러 부서가 일치합니다: {', '.join(matches)}")
                    return
                else:
                    print(f"[오류] 저장된 목록에 없는 부서입니다: {target!r} ('dept'로 목록 확인 또는 'refresh')")
                    return
            else:
                selected = target

        self.cfg["dept_name"] = selected
        self.cfg["dept_code"] = core.resolve_dept_code(selected, self.departments)
        self.cfg["paydivcd"] = ""
        self.cfg["date_fmt"] = core.DATE_FMT
        core.save_config(self.cfg)
        print(f"기본 부서를 '{selected}'(으)로 저장했습니다.")
        self._do_query()

    def _do_refresh_depts(self) -> None:
        try:
            scanned = core.scan_departments(self.conn)
            if not scanned:
                print("[경고] DB에서 활성 부서 목록을 찾지 못했습니다.")
                return
            self.departments = scanned
            self.departments_updated = core.save_departments(scanned)
            code = core.resolve_dept_code(self.cfg.get("dept_name", ""), self.departments)
            if code:
                self.cfg["dept_code"] = code
            print(f"부서 목록 갱신 완료: {len(scanned)}개 부서 저장 ({self.departments_updated})")
        except Exception as e:
            print(f"[오류] 부서 목록 갱신 실패: {str(e).splitlines()[0]}")

    def _do_mode(self, args: list[str]) -> None:
        if not args:
            print(f"현재 모드: {self._mode()}  (변경: 'mode live' 또는 'mode dry')")
            return
        arg = args[0].lower()
        if arg in ("live", "on"):
            if self.cfg.get("live_mode"):
                print("이미 LIVE 모드입니다.")
                return
            ans = input(
                "LIVE 모드로 전환하면 승인이 실제 DB에 반영됩니다. 전환하시겠습니까? [y/N]: "
            ).strip().lower()
            if ans not in ("y", "yes"):
                print("전환을 취소했습니다.")
                return
            self.cfg["live_mode"] = True
            core.save_config(self.cfg)
            print("모드 변경: LIVE")
        elif arg in ("dry", "dry-run", "dryrun", "off"):
            self.cfg["live_mode"] = False
            core.save_config(self.cfg)
            print("모드 변경: DRY-RUN")
        else:
            print("사용법: mode [live|dry]")

    def run(self) -> int:
        print("=== HIGEN 인사정보시스템 근태 승인 (CUI) ===")
        try:
            self.conn, self.user, self.info, self.departments, self.departments_updated = (
                cui_authenticate(self.cfg)
            )
        except Exception as e:
            print(f"[오류] {e}", file=sys.stderr)
            return 1

        try:
            print(
                f"로그인 성공: {self.user} (레벨 {self.info.get('level', '?')})  "
                f"부서: {self.cfg['dept_name']}  [{self._mode()}]"
            )
            self._do_query()

            while True:
                try:
                    line = input(self._prompt()).strip()
                except (EOFError, KeyboardInterrupt):
                    print("\n종료합니다.")
                    break
                if not line:
                    continue
                try:
                    parts = shlex.split(line)
                except ValueError:
                    parts = line.split()
                cmd = parts[0].lower()
                args = parts[1:]

                if cmd in ("q", "quit", "exit"):
                    print("종료합니다.")
                    break
                elif cmd in ("h", "help", "?"):
                    self._print_help()
                elif cmd in ("l", "list", "query"):
                    self._do_query()
                elif cmd == "show":
                    self._print_table()
                elif cmd == "ym":
                    if not args:
                        print(f"현재 기준월: {self.ym}  (변경 예: ym 2026/11)")
                    else:
                        new_ym = args[0].strip().replace("-", "/")
                        if not re.match(r"^\d{4}/\d{2}$", new_ym):
                            print("[오류] 기준월 형식: YYYY/MM")
                        else:
                            self.ym = new_ym
                            self._do_query()
                elif cmd in ("f1", "1차"):
                    if not args:
                        print(f"현재 1차 필터: {self.f1 or '전체'}  (변경: f1 all|A|Y|N)")
                    else:
                        try:
                            self.f1 = normalize_filter_arg(args[0])
                            self._do_query()
                        except ValueError as e:
                            print(f"[오류] {e}")
                elif cmd in ("f2", "2차"):
                    if not args:
                        print(f"현재 2차 필터: {self.f2 or '전체'}  (변경: f2 all|A|Y|N)")
                    else:
                        try:
                            self.f2 = normalize_filter_arg(args[0])
                            self._do_query()
                        except ValueError as e:
                            print(f"[오류] {e}")
                elif cmd == "sort":
                    if not args:
                        print("사용 가능한 정렬 기준:")
                        for k, lab, _ in core.SORT_PRESETS:
                            mark = "◀" if k == self.sort_mode else " "
                            print(f"  {mark} {k:15} : {lab}")
                        print("  (직접 컬럼 정렬: sort col:<컬럼명> [asc|desc])")
                    else:
                        try:
                            self.sort_mode = normalize_sort_arg(args[0])
                            if len(args) >= 2:
                                d = args[1].lower()
                                if d in ("desc", "내림", "내림차순"):
                                    self.sort_desc = True
                                elif d in ("asc", "오름", "오름차순"):
                                    self.sort_desc = False
                            self.rows = core.sort_rows(self.raw_rows, self.sort_mode, self.sort_desc)
                            self._print_table()
                        except ValueError as e:
                            print(f"[오류] {e}")
                elif cmd == "dir":
                    self.sort_desc = not self.sort_desc
                    self.rows = core.sort_rows(self.raw_rows, self.sort_mode, self.sort_desc)
                    self._print_table()
                elif cmd in ("d", "detail"):
                    if not args or not args[0].isdigit():
                        print("사용법: d <행번호>  (예: d 1)")
                    else:
                        idx = int(args[0])
                        if idx < 1 or idx > len(self.rows):
                            print(f"[오류] 행 번호 범위 초과: 1 ~ {len(self.rows)}")
                        else:
                            print("\n" + render_row_detail(self.rows[idx - 1], idx=idx))
                elif cmd in ("a", "approve"):
                    self._do_approve(args)
                elif cmd == "dept":
                    self._do_dept(args)
                elif cmd == "refresh":
                    self._do_refresh_depts()
                elif cmd == "mode":
                    self._do_mode(args)
                elif cmd == "codes":
                    if not args:
                        print("\n" + render_codes_help("all"))
                    elif args[0].lower() in ("status", "columns", "attd", "all"):
                        search = " ".join(args[1:])
                        print("\n" + render_codes_help(args[0].lower(), search=search))
                    else:
                        print("\n" + render_codes_help("all", search=" ".join(args)))
                elif cmd == "diag":
                    try:
                        p = core.export_diag(self.conn, self.cfg, self.user)
                        print(f"진단 내보내기 완료: {p}")
                    except Exception as e:
                        print(f"[오류] 진단 실패: {str(e).splitlines()[0]}")
                else:
                    print(f"알 수 없는 명령입니다: {cmd!r}  ('h' 입력 시 도움말)")
            return 0
        finally:
            if self.conn is not None:
                try:
                    self.conn.close()
                except Exception:
                    pass


# ---------------------------------------------------------------- 서브커맨드 CLI
def _add_query_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--ym", default=datetime.now().strftime("%Y/%m"),
        help="기준월 YYYY/MM (기본: 현재 월)",
    )
    p.add_argument("--dept", default="", help="조회할 부서명 (기본: 설정된 부서)")
    p.add_argument(
        "-1", "--first", default="Y",
        help="1차 승인 필터: all|A|Y|N (기본: Y, GUI 디폴트와 동일)",
    )
    p.add_argument(
        "-2", "--second", default="all",
        help="2차 승인 필터: all|A|Y|N (기본: all, GUI 디폴트와 동일)",
    )
    p.add_argument(
        "--sort", default="status_pending",
        help="정렬 기준: default|date|name|empno|status_pending|status_1st|status_2nd|datatcd1|col:<컬럼명> (기본: status_pending)",
    )
    p.add_argument("--desc", action="store_true", help="내림차순 정렬 (기본: 오름차순)")
    p.add_argument("--empno", default="", help="사번 부분 필터")
    p.add_argument("--name", default="", help="성명 부분 필터")
    p.add_argument("--date", default="", help="근태일자 필터 (예: 20261208 또는 2026-12-08)")
    p.add_argument("--pending", action="store_true", help="미승인(A) 포함 행만 필터")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="higen_attd.py",
        description="HIGEN 인사정보시스템 근태 원클릭 승인 도구 (GUI / CUI 겸용)",
        epilog="인자 없이 실행하면 GUI가 열리며, 'cui' 또는 서브커맨드로 CUI/CLI를 실행합니다.",
    )
    parser.add_argument("--cui", action="store_true", help="대화형 CUI 모드 실행")
    parser.add_argument("--selftest", action="store_true", help="자체 점검 (무위험)")
    parser.add_argument("--conn-test", action="store_true", help="DB 서비스 계정 연결 점검")

    sub = parser.add_subparsers(dest="command")

    # cui
    sub.add_parser("cui", help="대화형 CUI 세션 실행 (GUI와 동일한 전체 기능)")

    # list
    p_list = sub.add_parser("list", aliases=["query"], help="근태 목록 조회")
    _add_query_args(p_list)
    p_list.add_argument("--json", action="store_true", help="JSON 형식으로 출력")

    # detail
    p_det = sub.add_parser("detail", help="조회 결과 중 특정 행(1-based 번호) 전체 20개 컬럼 상세 보기")
    p_det.add_argument("row_num", type=int, help="조회 결과의 1-based 행 번호")
    _add_query_args(p_det)
    p_det.add_argument("--json", action="store_true", help="JSON 형식으로 출력")

    # approve
    p_app = sub.add_parser(
        "approve",
        help="선택 행 원클릭 승인 (기본: DRY-RUN 미리보기, --apply 시 실제 DB 반영)",
    )
    _add_query_args(p_app)
    p_app.add_argument(
        "--rows", default="",
        help="승인할 1-based 행 번호/범위 (예: 1,2,5-7 또는 all)",
    )
    p_app.add_argument("--all", action="store_true", help="조회된 모든 행 대상")
    p_app.add_argument(
        "--apply", action="store_true",
        help="실제 DB에 승인 반영 (config의 live_mode=true 필요)",
    )
    p_app.add_argument("-y", "--yes", action="store_true", help="확인 프롬프트 생략")

    # depts
    p_depts = sub.add_parser("depts", help="저장된 부서 목록 조회 및 DB 재스캔(Refresh)")
    p_depts.add_argument("--refresh", action="store_true", help="DB에서 부서 목록 재스캔·저장")
    p_depts.add_argument("--json", action="store_true", help="JSON 형식으로 출력")

    # dept
    p_dept = sub.add_parser("dept", help="현재 기본 부서 확인 또는 변경 (GUI 설정과 동일)")
    p_dept.add_argument("name", nargs="?", default="", help="변경할 부서명 (생략 시 현재 설정 출력)")

    # mode
    p_mode = sub.add_parser("mode", help="LIVE / DRY-RUN 모드 확인 또는 전환")
    p_mode.add_argument(
        "target", nargs="?", choices=["live", "dry-run", "dry"],
        help="전환할 모드 (생략 시 현재 모드 출력)",
    )

    # codes
    p_codes = sub.add_parser("codes", help="컬럼 설명 · 승인상태 코드(A/Y/N) · 근태코드(DATATCD1) 안내")
    grp = p_codes.add_mutually_exclusive_group()
    grp.add_argument("--status", action="store_true", help="승인 상태 코드(A/Y/N)만 표시")
    grp.add_argument("--columns", action="store_true", help="테이블 컬럼 설명만 표시")
    grp.add_argument("--attd", action="store_true", help="근태코드(DATATCD1) 목록만 표시")
    p_codes.add_argument("--search", default="", help="코드/한글명/설명 키워드 검색")
    p_codes.add_argument("--json", action="store_true", help="JSON 형식으로 출력")

    # diag
    sub.add_parser("diag", help="진단 JSON 파일 내보내기 (읽기 전용)")

    # login
    p_login = sub.add_parser("login", help="자격증명 로그인/재등록 또는 삭제")
    p_login.add_argument("--logout", action="store_true", help="저장된 자격증명 삭제")
    p_login.add_argument("--status", action="store_true", help="저장된 자격증명 상태 확인")

    return parser


def _cmd_codes(args: argparse.Namespace) -> int:
    section = "all"
    if args.status:
        section = "status"
    elif args.columns:
        section = "columns"
    elif args.attd:
        section = "attd"

    if args.json:
        payload = {
            "approval_status": core.APPROVAL_STATUS_LABELS,
            "default_show_cols": list(core.DEFAULT_SHOW_COLS),
            "columns": core.COLUMN_META,
            "attendance_codes": {
                k: {"group": v[0], "name": v[1]}
                for k, v in sorted(core.ATTENDANCE_CODE_MAP.items())
            },
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(render_codes_help(section=section, search=args.search))
    return 0


def _cmd_mode(args: argparse.Namespace, cfg: dict) -> int:
    if not args.target:
        mode = "LIVE" if cfg.get("live_mode") else "DRY-RUN"
        print(f"현재 모드: {mode}")
        return 0
    if args.target == "live":
        cfg["live_mode"] = True
    else:
        cfg["live_mode"] = False
    core.save_config(cfg)
    print(f"모드 변경 완료: {'LIVE' if cfg['live_mode'] else 'DRY-RUN'}")
    return 0


def _cmd_dept(args: argparse.Namespace, cfg: dict) -> int:
    depts, updated = core.load_departments()
    if not args.name:
        cur = cfg.get("dept_name", "")
        code = core.resolve_dept_code(cur, depts) or cfg.get("dept_code", "")
        print(f"현재 기본 부서: {cur} (매핑 코드: {code or '미지정'}, 저장 목록: {len(depts)}개)")
        return 0

    target = args.name.strip()
    if not depts:
        print("[오류] 저장된 부서 목록이 없습니다. 먼저 'higen_attd.py depts --refresh'를 실행하십시오.",
              file=sys.stderr)
        return 1
    if target not in depts:
        matches = [nm for nm in sorted(depts.keys()) if target in nm]
        if len(matches) == 1:
            target = matches[0]
        elif matches:
            print(f"[오류] 여러 부서가 일치합니다: {', '.join(matches)}", file=sys.stderr)
            return 1
        else:
            print(f"[오류] 저장된 목록에 없는 부서입니다: {target!r} ('depts'로 목록 확인)",
                  file=sys.stderr)
            return 1

    cfg["dept_name"] = target
    cfg["dept_code"] = core.resolve_dept_code(target, depts)
    cfg["paydivcd"] = ""
    cfg["date_fmt"] = core.DATE_FMT
    core.save_config(cfg)
    print(f"기본 부서 저장 완료: {target} (자동 매핑 코드: {cfg['dept_code']})")
    return 0


def _cmd_depts(args: argparse.Namespace, cfg: dict) -> int:
    if args.refresh:
        conn = core.connect(cfg)
        try:
            depts = core.scan_departments(conn)
        finally:
            conn.close()
        if not depts:
            print("[오류] DB에서 활성 부서 목록을 찾지 못했습니다.", file=sys.stderr)
            return 1
        updated = core.save_departments(depts)
        if not args.json:
            print(f"DB 재스캔 완료: {len(depts)}개 부서를 저장했습니다. ({updated})")
    else:
        depts, updated = core.load_departments()

    if args.json:
        print(json.dumps({"updated": updated, "departments": depts}, ensure_ascii=False, indent=2))
        return 0

    if not depts:
        print("저장된 부서 목록이 없습니다. '--refresh' 옵션으로 DB에서 스캔하십시오.")
        return 0

    cur = cfg.get("dept_name", "")
    rows = [
        [str(i), nm, "◀ 현재" if nm == cur else ""]
        for i, nm in enumerate(sorted(depts.keys()), start=1)
    ]
    print(f"저장된 부서 목록 ({len(depts)}개{', 갱신: ' + updated if updated else ''}):")
    print(format_table(["#", "부서명", "현재"], rows, aligns=["right", "left", "center"]))
    return 0


def _cmd_login(args: argparse.Namespace, cfg: dict) -> int:
    if args.logout:
        core.cred_delete()
        print("저장된 자격증명을 삭제했습니다.")
        return 0
    if args.status:
        u, pw = core.cred_read()
        if u and pw:
            print(f"저장된 자격증명 있음: 사번 {u}")
        else:
            print("저장된 자격증명 없음")
        return 0
    conn, user, info, _depts, _upd = cui_authenticate(cfg, force_prompt=True)
    conn.close()
    print(f"로그인 확인 완료: {user} (레벨 {info.get('level', '?')})")
    return 0


def _cmd_list(args: argparse.Namespace, cfg: dict) -> int:
    f1 = normalize_filter_arg(args.first, default="Y")
    f2 = normalize_filter_arg(args.second, default="")
    sort_mode = normalize_sort_arg(args.sort, default="status_pending")
    conn, _user, _info, depts, _upd = cui_authenticate(cfg, quiet=args.json)
    try:
        cols, rows, raw_cnt, f_ymd, t_ymd, _sql = run_query_once(
            conn, cfg, depts, args.ym, f1, f2, sort_mode, args.desc,
            dept_override=args.dept, empno=args.empno, name=args.name,
            ymd=args.date, pending_only=args.pending,
        )
    finally:
        conn.close()

    if args.json:
        out_rows = []
        for idx, r in enumerate(rows, start=1):
            item = {"row_num": idx}
            for k, v in r.items():
                col_k = k if k else "DATBAKCD"
                item[col_k] = "" if v is None else str(v).strip()
            item["DATATCD1_DISPLAY"] = core.format_display_cell("DATATCD1", r.get("DATATCD1", ""))
            item["ATD1STAPP_DISPLAY"] = core.format_display_cell("ATD1STAPP", r.get("ATD1STAPP", ""))
            item["ATD2NDAPP_DISPLAY"] = core.format_display_cell("ATD2NDAPP", r.get("ATD2NDAPP", ""))
            out_rows.append(item)
        print(json.dumps({
            "dept": args.dept or cfg["dept_name"],
            "range": [f_ymd, t_ymd],
            "filter": {"first": f1, "second": f2},
            "sort": {"mode": sort_mode, "desc": args.desc},
            "count": len(rows),
            "total_raw": raw_cnt,
            "rows": out_rows,
        }, ensure_ascii=False, indent=2, default=str))
        return 0

    dept_disp = args.dept or cfg["dept_name"]
    mode = "LIVE" if cfg.get("live_mode") else "DRY-RUN"
    print(
        f"[{dept_disp}] {f_ymd} ~ {t_ymd}  |  1차:{f1 or '전체'} 2차:{f2 or '전체'}  |  "
        f"정렬: {format_sort_label(sort_mode, args.desc)}  |  {len(rows)}행 (전체 {raw_cnt}행)  [{mode}]"
    )
    print("승인 코드: [A] 미승인 · [Y] 승인 · [N] 부결")
    if not rows:
        print("(조회된 근태 행이 없습니다.)")
        return 0
    print(render_attendance_table(rows, cols))
    return 0


def _cmd_detail(args: argparse.Namespace, cfg: dict) -> int:
    f1 = normalize_filter_arg(args.first, default="Y")
    f2 = normalize_filter_arg(args.second, default="")
    sort_mode = normalize_sort_arg(args.sort, default="status_pending")
    conn, _user, _info, depts, _upd = cui_authenticate(cfg, quiet=args.json)
    try:
        _cols, rows, _raw_cnt, _f, _t, _sql = run_query_once(
            conn, cfg, depts, args.ym, f1, f2, sort_mode, args.desc,
            dept_override=args.dept, empno=args.empno, name=args.name,
            ymd=args.date, pending_only=args.pending,
        )
    finally:
        conn.close()

    if args.row_num < 1 or args.row_num > len(rows):
        print(f"[오류] 행 번호 범위 초과({args.row_num}): 1 ~ {len(rows)}", file=sys.stderr)
        return 1
    row = rows[args.row_num - 1]
    if args.json:
        clean = {(k if k else "DATBAKCD"): ("" if v is None else str(v).strip()) for k, v in row.items()}
        print(json.dumps(clean, ensure_ascii=False, indent=2, default=str))
        return 0
    print(render_row_detail(row, idx=args.row_num))
    return 0


def _cmd_approve(args: argparse.Namespace, cfg: dict) -> int:
    if not args.rows and not args.all:
        print("[오류] 승인할 대상을 '--rows 1,2,5-7' 또는 '--all'로 지정하십시오.", file=sys.stderr)
        return 1
    f1 = normalize_filter_arg(args.first, default="Y")
    f2 = normalize_filter_arg(args.second, default="")
    sort_mode = normalize_sort_arg(args.sort, default="status_pending")

    conn, user, _info, depts, _upd = cui_authenticate(cfg)
    try:
        _cols, rows, _raw_cnt, _f, _t, _sql = run_query_once(
            conn, cfg, depts, args.ym, f1, f2, sort_mode, args.desc,
            dept_override=args.dept, empno=args.empno, name=args.name,
            ymd=args.date, pending_only=args.pending,
        )
        spec = "all" if args.all else args.rows
        indices = parse_row_indices(spec, len(rows))
        sel = [rows[i] for i in indices]

        exec_cfg = dict(cfg)
        if args.apply:
            if not cfg.get("live_mode"):
                print(
                    "[차단] config.json이 DRY-RUN 상태입니다. "
                    "실제 DB 반영을 위해 먼저 'higen_attd.py mode live'로 LIVE 모드를 켜십시오.",
                    file=sys.stderr,
                )
                return 1
            exec_cfg["live_mode"] = True
        else:
            # 원샷 CLI는 --apply 없이는 항상 DRY-RUN 미리보기 (오작동 방지)
            exec_cfg["live_mode"] = False

        stmts = core.build_approve_stmts(exec_cfg, sel, user)
        actionable = [s for s in stmts if not s[2]]
        if not actionable:
            print("승인할 항목이 없습니다 (선택된 행이 모두 승인 완료 상태입니다).")
            return 0

        mode_label = "LIVE" if exec_cfg["live_mode"] else "DRY-RUN"
        print(f"=== 승인 대상 ({mode_label}, 실행 {len(actionable)}건) ===")
        for s in actionable[:20]:
            print(f"  • {s[0]}")
        if len(actionable) > 20:
            print(f"  ... 외 {len(actionable) - 20}건")

        if exec_cfg["live_mode"] and not args.yes:
            if not sys.stdin.isatty():
                print("[차단] 비대화형 환경에서 LIVE 승인 시 '--yes' 확인 플래그가 필요합니다.",
                      file=sys.stderr)
                return 1
            ans = input("\n[LIVE] 실제 DB에 반영합니다. 계속하시겠습니까? [y/N]: ").strip().lower()
            if ans not in ("y", "yes"):
                print("승인을 취소했습니다.")
                return 0

        ok, fail = core.execute_approvals(exec_cfg, conn, stmts, user)
        print(f"승인 완료: 성공 {ok}, 실패 {fail}  [{mode_label}]")
        if not exec_cfg["live_mode"]:
            print("(DRY-RUN 미리보기입니다. 실제 DB 반영은 '--apply' 옵션을 추가하십시오.)")
        return 0 if fail == 0 else 1
    finally:
        conn.close()


def _cmd_diag(cfg: dict) -> int:
    conn, user, _info, _depts, _upd = cui_authenticate(cfg)
    try:
        p = core.export_diag(conn, cfg, user)
        print(f"진단 내보내기 완료: {p}")
        return 0
    finally:
        conn.close()


def run_cui(argv: Sequence[str] | None = None) -> int:
    """CUI / CLI 진입점."""
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else sys.argv[1:])

    if args.selftest:
        return core.selftest()
    if args.conn_test:
        return core.conn_test()

    cfg = core.load_config()
    if args.cui or args.command == "cui":
        return InteractiveCUI(cfg).run()

    try:
        if args.command in ("list", "query"):
            return _cmd_list(args, cfg)
        if args.command == "detail":
            return _cmd_detail(args, cfg)
        if args.command == "approve":
            return _cmd_approve(args, cfg)
        if args.command == "depts":
            return _cmd_depts(args, cfg)
        if args.command == "dept":
            return _cmd_dept(args, cfg)
        if args.command == "mode":
            return _cmd_mode(args, cfg)
        if args.command == "codes":
            return _cmd_codes(args)
        if args.command == "diag":
            return _cmd_diag(cfg)
        if args.command == "login":
            return _cmd_login(args, cfg)
    except ValueError as e:
        print(f"[오류] {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"[오류] {str(e).splitlines()[0]}", file=sys.stderr)
        return 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(run_cui())
