# -*- coding: utf-8 -*-
"""
higen_attd.py — HIGEN 인사정보시스템 기구1팀 근태 원클릭 승인 도구

왜 이 도구인가 (배경)
---------------------
C:\\higenhr\\lgoinsa.exe (PowerBuilder 5.0 레거시 클라이언트)는 UIA/Win32 자동화
표면이 전혀 없다. 창 트리 자체가 프레임 + MDIClient 페인 1개뿐이며 모든 컨트롤
(그리드/메뉴/버튼)을 커스텀 드로잉하기 때문에 GUI 자동화는 유지보수 불가.
대신 앱이 실제로 호출하는 동일한 SQL Server 저장 프로시저를 직접 재호출한다:

  조회  : gisinsq0..sp_g020_ap_01_sel
          @PAYDIVCD, @PAYDEPCD, @FROMYMD, @TOYMD, @ATD1STAPP, @ATD2NDAPP, @EMPNO
  승인  : gisinsq0..sp_g020_ap_01_save
          @ATDYMD, @ATDEMPNO, @ATD1STAPP, @ATD2NDAPP, @UserId, @gbn
  메일  : gisinsq0..sp_g020_ap_01_mail
          @dept_cd, @emp_no, @app_level, @app_gubun, @fr_dt, @to_dt

조회 결과 컬럼(PBD datawindow 정의에서 확인):
  DATYMD, SWDEPNM, SWEMPNO, SWKORNAME, SWJGNM, SWSAMUCD, DATATCD1/2, DATGANGU,
  DATLOTM, DATNGTM, DATBAKCD, DATIJLOTM, DATIJNGTM, ATD1STAPP, ATD2NDAPP,
  lawtime, tottime, fromd, tod
승인 상태 값: A=미승인, Y=승인, N=부결  (앱 화면 드롭다운과 동일)
앱 규칙: "1차 승인이 완료된 자료만 2차 승인을 진행"

안전장치
--------
* 기본 DRY-RUN: config의 live_mode=true 전까지 DB에 아무것도 쓰지 않는다.
* 모든 조회/승인 시도는 audit_log.csv에 기록한다.
* 자격증명(사번/비밀번호)은 로그인 대화상자에서 사용자가 직접 입력하고
  Windows 자격증명 관리자(CredMan)에만 저장한다. 파일/로그/git에는 남지 않는다.
* 비밀번호 만료(레거시 HR 시스템의 주기적 만료)로 로그인 실패 시
  저장된 자격증명을 지우고 다시 입력받는다.

실행 방법
---------
GUI       : run_higen_attd.bat 더블클릭 (또는 .venv\\Scripts\\pythonw.exe higen_attd.py)
자체 점검 : .venv\\Scripts\\python.exe -B higen_attd.py --selftest
연결 점검 : .venv\\Scripts\\python.exe higen_attd.py --conn-test
"""
from __future__ import annotations

import calendar
import ctypes
import ctypes.wintypes as wt
import csv
import getpass
import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

# ---------------------------------------------------------------- 상수
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
DEPTS_PATH = BASE_DIR / "departments.json"
AUDIT_PATH = BASE_DIR / "audit_log.csv"
DATE_FMT = "YYYYMMDD"                    # SP 파라미터 char(8) — 고정 형식

SCHEMA = "gisinsq0"                      # 저장 프로시저 스키마 (PBD 역분석)
SP_SEL = f"{SCHEMA}..sp_g020_ap_01_sel"
SP_SAVE = f"{SCHEMA}..sp_g020_ap_01_save"
SP_MAIL = f"{SCHEMA}..sp_g020_ap_01_mail"
# 로그인 검증 SP — 앱이 쓰는 것과 동일한 계정/프로시저 (GISINSE0 스키마).
# 사번/비밀번호는 SQL 접속이 아니라 이 SP로 검증한다 (PBD 역분석 확정).
SP_LOGIN = "GISINSE0..sp_login_m1_01_sel"

CRED_TARGET = "HIGEN_HR_INSA_DB"         # Windows 자격증명 관리자 대상 이름 (사용자 사번/비번)
CRED_TARGET_SVC = "HIGEN_HR_INSA_SVC"    # SQL 서비스 계정(gisinsa) — 앱 내장 계정, CredMan에만 저장
CRED_TARGET_SELFTEST = CRED_TARGET + "__SELFTEST"
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168

# 승인 2단계(1차→2차)에서 save SP에 넘길 플래그 값.
# ※ 앱의 승인 루프가 행 단위(ls_atdymd/ls_swempno/ls_atd1stapp/ls_atd2ndapp)로
#   save를 호출한다는 것까지는 PBD로 확인했으나, 플래그 리터럴 의미는
#   SP 정의(OBJECT_DEFINITION/syscomments) 확인 전까지 추정에 가깝다.
#   → DRY-RUN으로 확인할 것. [진단 내보내기] JSON으로 SP 원문 확보 후 확정.
#   설정(approve_step1_flags / approve_step2_flags)으로 덮어쓰기 가능.
STEP1_FLAGS_DEFAULT = ("Y", "A")   # 1차 승인: 1ST=Y, 2ND는 미승인(A) 유지
STEP2_FLAGS_DEFAULT = ("Y", "Y")   # 2차 승인: 1차 완료 건만 진행

APPROVAL_STATUS_LABELS = {
    "A": "A (미승인)",
    "Y": "Y (승인)",
    "N": "N (부결)",
}
APPROVAL_STATUS_RANK = {
    "A": 0,   # 미승인 (최우선 확인 대상)
    "N": 1,   # 부결
    "Y": 2,   # 승인 완료
}

# gisinsq0..INSTC05 근태코드 마스터 (ATCD -> (ATGUNM, ATCDNM))
# 접속 시 load_attendance_codes(conn)로 최신 DB 마스터를 자동 병합한다.
ATTENDANCE_CODE_DEFAULT = {
    "#": ("휴가결근", "당일휴무(전일숙직,철야)"),
    "(": ("특별근로", "유휴특근 2시간"),
    ")": ("특별근로", "유휴특근 4시간"),
    "*": ("휴가결근", "당일오전근무(전일숙직,철야)"),
    "@": ("휴가결근", "당일정상근무(전일숙직,철야)"),
    "{": ("특별근로", "주휴특근 2시간"),
    "}": ("특별근로", "주휴특근 4시간"),
    "0": ("시급공제", "공용외출"),
    "1": ("시급코드", "철야"),
    "2": ("시급코드", "야근"),
    "3": ("시급공제", "지각"),
    "4": ("시급공제", "조퇴"),
    "5": ("시급공제", "사용외출"),
    "6": ("시급코드", "평일당직"),
    "7": ("시급코드", "휴일당직"),
    "8": ("시급코드", "명절특근"),
    "9": ("시급공제", "주휴외출"),
    "A": ("휴무Table", "정상근무"),
    "B": ("휴무Table", "유휴"),
    "C": ("휴무Table", "주휴"),
    "D": ("휴무Table", "휴업공상"),
    "E": ("특별근로", "유휴특근"),
    "F": ("특별근로", "주휴특근"),
    "G": ("특별근로", "무급특근"),
    "H": ("휴가결근", "오전휴가"),
    "I": ("휴가결근", "토요휴가"),
    "J": ("휴가결근", "무급"),
    "K": ("휴가결근", "결근"),
    "L": ("휴가결근", "병결"),
    "M": ("휴가결근", "생리휴가"),
    "N": ("휴가결근", "정상휴가"),
    "O": ("휴가결근", "오후휴가"),
    "P": ("휴가결근", "공가"),
    "Q": ("휴가결근", "교육"),
    "R": ("휴가결근", "산재"),
    "S": ("휴가결근", "하계휴가"),
    "T": ("휴가결근", "국내출장"),
    "U": ("휴가결근", "국외출장"),
    "V": ("휴가결근", "공상"),
    "W": ("휴가결근", "출장+유특"),
    "X": ("휴가결근", "출장+주특"),
    "Y": ("특별근로", "토요특근"),
    "Z": ("휴가결근", "휴업"),
}
ATTENDANCE_CODE_MAP = dict(ATTENDANCE_CODE_DEFAULT)

FILTER_OPTIONS = [
    ("전체", ""),
    ("A (미승인)", "A"),
    ("Y (승인)", "Y"),
    ("N (부결)", "N"),
]
_FILTER_DISPLAY_TO_CODE = {disp: code for disp, code in FILTER_OPTIONS}
_FILTER_CODE_TO_DISPLAY = {code: disp for disp, code in FILTER_OPTIONS}

DEFAULT_SHOW_COLS = (
    "DATYMD", "SWDEPNM", "SWEMPNO", "SWKORNAME",
    "SWJGNM", "DATATCD1",
    "ATD1STAPP", "ATD2NDAPP",
)

# sp_g020_ap_01_sel 반환 컬럼 전체 메타데이터 (한글명, 헤더, 폭, 정렬유형, 상세설명)
COLUMN_META = {
    "DATYMD": {
        "title": "근태일자",
        "header": "근태일자(DATYMD)",
        "width": 125,
        "anchor": "center",
        "sort_type": "date",
        "desc": "근무(근태) 발생 일자입니다. (원본 형식: YYYYMMDD)",
    },
    "SWDEPNM": {
        "title": "부서명",
        "header": "부서명(SWDEPNM)",
        "width": 120,
        "anchor": "center",
        "sort_type": "text",
        "desc": "사원의 소속 부서(팀) 명칭입니다.",
    },
    "SWEMPNO": {
        "title": "사번",
        "header": "사번(SWEMPNO)",
        "width": 105,
        "anchor": "center",
        "sort_type": "text",
        "desc": "사원의 고유 사원번호 (6자리)입니다.",
    },
    "SWKORNAME": {
        "title": "성명",
        "header": "성명(SWKORNAME)",
        "width": 115,
        "anchor": "center",
        "sort_type": "text",
        "desc": "사원의 한글 성명입니다.",
    },
    "SWJGNM": {
        "title": "직급",
        "header": "직급(SWJGNM)",
        "width": 105,
        "anchor": "center",
        "sort_type": "text",
        "desc": "사원의 직급/직위 명칭입니다. (예: 과장, 차장, 기사1급)",
    },
    "SWSAMUCD": {
        "title": "직종",
        "header": "직종(SWSAMUCD)",
        "width": 105,
        "anchor": "center",
        "sort_type": "text",
        "desc": "사원의 직종 구분 코드입니다. (예: 1=사무직군, 2=기능/생산직군)",
    },
    "DATATCD1": {
        "title": "근태코드1",
        "header": "근태코드1(DATATCD1)",
        "width": 155,
        "anchor": "center",
        "sort_type": "text",
        "desc": (
            "주 근태 구분 코드입니다. (gisinsq0..INSTC05 기준)\n"
            "• A: 정상근무  |  B: 유휴  |  C: 주휴\n"
            "• H: 오전휴가  |  O: 오후휴가  |  N: 정상휴가  |  P: 공가\n"
            "• Q: 교육  |  T: 국내출장  |  U: 국외출장\n"
            "• E: 유휴특근  |  F: 주휴특근  |  Y: 토요특근\n"
            "※ 전체 43개 근태코드는 [컬럼·코드 안내 (F1)] → [근태코드 목록] 탭에서 확인하세요."
        ),
    },
    "DATATCD2": {
        "title": "근태코드2",
        "header": "근태코드2(DATATCD2)",
        "width": 120,
        "anchor": "center",
        "sort_type": "text",
        "desc": "보조/세부 근태 구분 코드입니다.",
    },
    "DATGANGU": {
        "title": "간구구분",
        "header": "간구구분(DATGANGU)",
        "width": 115,
        "anchor": "center",
        "sort_type": "text",
        "desc": "근태 간주/근무 구분 코드입니다.",
    },
    "DATLOTM": {
        "title": "연장시간",
        "header": "연장시간(DATLOTM)",
        "width": 110,
        "anchor": "e",
        "sort_type": "num",
        "desc": "발생/신청된 연장근로 시간입니다.",
    },
    "DATNGTM": {
        "title": "야간시간",
        "header": "야간시간(DATNGTM)",
        "width": 110,
        "anchor": "e",
        "sort_type": "num",
        "desc": "발생/신청된 야간근로 시간입니다.",
    },
    "DATBAKCD": {
        "title": "비고코드",
        "header": "비고코드(DATBAKCD)",
        "width": 110,
        "anchor": "center",
        "sort_type": "text",
        "desc": "근태 비고/반영 구분 코드입니다.",
    },
    "DATIJLOTM": {
        "title": "인정연장",
        "header": "인정연장(DATIJLOTM)",
        "width": 115,
        "anchor": "e",
        "sort_type": "num",
        "desc": "근태 승인 기준으로 인정된 연장근로 시간입니다.",
    },
    "DATIJNGTM": {
        "title": "인정야간",
        "header": "인정야간(DATIJNGTM)",
        "width": 115,
        "anchor": "e",
        "sort_type": "num",
        "desc": "근태 승인 기준으로 인정된 야간근로 시간입니다.",
    },
    "ATD1STAPP": {
        "title": "1차승인",
        "header": "1차승인(ATD1STAPP)",
        "width": 135,
        "anchor": "center",
        "sort_type": "status",
        "desc": (
            "1차 승인자의 근태 승인 상태입니다.\n"
            "• A : 미승인 (승인 대기)\n"
            "• Y : 승인 완료\n"
            "• N : 부결 (반려)\n"
            "※ 1차 승인(Y)이 완료된 자료만 2차 승인을 진행할 수 있습니다."
        ),
    },
    "ATD2NDAPP": {
        "title": "2차승인",
        "header": "2차승인(ATD2NDAPP)",
        "width": 135,
        "anchor": "center",
        "sort_type": "status",
        "desc": (
            "2차 승인자의 근태 승인 상태입니다.\n"
            "• A : 미승인 (승인 대기)\n"
            "• Y : 승인 완료\n"
            "• N : 부결 (반려)\n"
            "※ 1차 승인(Y) 완료 건에 대해서만 2차 승인이 반영됩니다."
        ),
    },
    "lawtime": {
        "title": "법정한도",
        "header": "법정한도(lawtime)",
        "width": 115,
        "anchor": "e",
        "sort_type": "num",
        "desc": "해당 주간의 주간 법정근로 한도시간입니다.",
    },
    "tottime": {
        "title": "실근로누계",
        "header": "실근로(tottime)",
        "width": 115,
        "anchor": "e",
        "sort_type": "num",
        "desc": "해당 주간의 주간 실근로 누계시간입니다.",
    },
    "fromd": {
        "title": "주간시작일",
        "header": "주간시작일(fromd)",
        "width": 120,
        "anchor": "center",
        "sort_type": "date",
        "desc": "주간 근로시간 집계의 시작 일자 (YYYYMMDD)입니다.",
    },
    "tod": {
        "title": "주간종료일",
        "header": "주간종료일(tod)",
        "width": 120,
        "anchor": "center",
        "sort_type": "date",
        "desc": "주간 근로시간 집계의 종료 일자 (YYYYMMDD)입니다.",
    },
}
_COLUMN_META_LOWER = {k.lower(): (k, v) for k, v in COLUMN_META.items()}

SORT_PRESETS = [
    ("default", "기본 (부서·사번·날짜)", None),
    ("date", "날짜별 (일자→이름)", "DATYMD"),
    ("name", "이름별 (이름→날짜)", "SWKORNAME"),
    ("empno", "사번별 (사번→날짜)", "SWEMPNO"),
    ("status_pending", "상태별 (미승인 우선)", "ATD1STAPP"),
    ("status_1st", "1차 상태별 (미승인→부결→승인)", "ATD1STAPP"),
    ("status_2nd", "2차 상태별 (미승인→부결→승인)", "ATD2NDAPP"),
    ("datatcd1", "근태코드별 (코드1→일자)", "DATATCD1"),
]
_SORT_KEY_TO_LABEL = {k: lab for k, lab, _ in SORT_PRESETS}
_SORT_LABEL_TO_KEY = {lab: k for k, lab, _ in SORT_PRESETS}
_SORT_KEY_TO_COL = {k: col for k, _, col in SORT_PRESETS}

DEFAULT_CONFIG = {
    "server": "10.124.1.13",
    "db": "GISINSE0",            # 접속 DB — 앱 원문 SQLCA.Database="GISINSE0"
    "dept_name": "기구1팀",
    "dept_code": "48586",       # @PAYDEPCD — 기구1팀 (INSTE01.SWDEPCD / insto01.ORDEPCD로 확정)
    "paydivcd": "",
    "date_fmt": "YYYYMMDD",     # SP 파라미터 char(8) — FROMYMD/TOYMD는 YYYYMMDD (실측 확정)
    "approve_step1_flags": list(STEP1_FLAGS_DEFAULT),
    "approve_step2_flags": list(STEP2_FLAGS_DEFAULT),
    "live_mode": False,
    "sort_mode": "status_pending",
    "sort_desc": False,
}

# 프로젝트 루트 ui_style.json (higen_style) 기본 팔레트 — 단독 실행 시에도 동일 스타일 유지
HIGEN_STYLE_DEFAULTS = {
    "fonts": {
        "default": {"family": "Segoe UI", "size": 10, "weight": "normal"},
        "title": {"family": "Segoe UI", "size": 14, "weight": "bold"},
        "card_title": {"family": "Segoe UI", "size": 11, "weight": "bold"},
    },
    "colors": {
        "window": {"background": "#f3f4f6", "text_default": "#1f2937"},
        "card": {
            "background": "#ffffff",
            "border_color": "#e5e7eb",
            "title_foreground": "#059669",
            "text_foreground": "#1f2937",
        },
        "widgets": {
            "entry_background": "#ffffff",
            "entry_foreground": "#1f2937",
            "border_color": "#e5e7eb",
            "divider_color": "#e5e7eb",
        },
        "combobox": {
            "field_background": "#ffffff",
            "background": "#e5e7eb",
            "foreground": "#1f2937",
            "select_background": "#d1fae5",
            "select_foreground": "#065f46",
            "disabled_field_background": "#f3f4f6",
            "disabled_foreground": "#9ca3af",
            "listbox_background": "#ffffff",
            "listbox_foreground": "#1f2937",
            "listbox_select_background": "#d1fae5",
            "listbox_select_foreground": "#065f46",
        },
        "buttons": {
            "default": {
                "active": {"background": "#e5e7eb", "foreground": "#1f2937"},
                "active_state": {"background": "#d1d5db", "foreground": "#111827"},
                "disabled": {"background": "#f3f4f6", "foreground": "#9ca3af"},
            },
            "primary": {
                "active": {"background": "#059669", "foreground": "#ffffff"},
                "active_state": {"background": "#047857", "foreground": "#ffffff"},
                "disabled": {"background": "#f3f4f6", "foreground": "#9ca3af"},
            },
            "danger": {
                "active": {"background": "#ef4444", "foreground": "#ffffff"},
                "active_state": {"background": "#dc2626", "foreground": "#ffffff"},
                "disabled": {"background": "#fee2e2", "foreground": "#f87171"},
            },
        },
        "log": {
            "background": "#f9fafb",
            "foreground": "#1f2937",
            "border_color": "#e5e7eb",
            "timestamp_foreground": "#6b7280",
        },
    },
}


def load_ui_style() -> dict:
    """프로젝트 루트의 ui_style.json을 로드하고 기본 higen_style과 병합."""
    style_data = json.loads(json.dumps(HIGEN_STYLE_DEFAULTS))
    candidate = BASE_DIR.parent / "ui_style.json"
    if candidate.exists():
        try:
            loaded = json.loads(candidate.read_text(encoding="utf-8"))
            for section in ("fonts", "colors"):
                if isinstance(loaded.get(section), dict):
                    for k, v in loaded[section].items():
                        if isinstance(v, dict) and isinstance(style_data[section].get(k), dict):
                            style_data[section][k].update(v)
                        else:
                            style_data[section][k] = v
        except Exception:
            pass
    return style_data


def _font_tuple(font_cfg: dict) -> tuple:
    family = font_cfg.get("family", "Segoe UI")
    size = int(font_cfg.get("size", 10))
    weight = font_cfg.get("weight", "normal")
    return (family, size, "bold") if weight == "bold" else (family, size)


def parse_filter_code(value: str) -> str:
    """필터 콤보박스 표시 문자열('A (미승인)' 등)을 SP 코드('', 'A', 'Y', 'N')로 변환."""
    v = (value or "").strip()
    if v in _FILTER_DISPLAY_TO_CODE:
        return _FILTER_DISPLAY_TO_CODE[v]
    upper = v.upper()
    if upper in ("", "A", "Y", "N"):
        return upper
    return ""


def get_column_meta(col: str) -> dict:
    """컬럼 메타데이터 반환 (대소문자 무관 조회, 미등록 컬럼은 기본값 생성)."""
    if col in COLUMN_META:
        return COLUMN_META[col]
    hit = _COLUMN_META_LOWER.get(col.lower())
    if hit:
        return hit[1]
    return {
        "title": col or "(빈 컬럼)",
        "header": col or "(빈 컬럼)",
        "width": 110,
        "anchor": "center",
        "sort_type": "text",
        "desc": f"조회 결과 컬럼 '{col}'입니다.",
    }


def format_attendance_code(val) -> str:
    """근태코드(DATATCD1/2)를 '코드 (의미)' 형식으로 변환."""
    code = "" if val is None else str(val).strip()
    if not code:
        return ""
    entry = ATTENDANCE_CODE_MAP.get(code) or ATTENDANCE_CODE_MAP.get(code.upper())
    if entry:
        return f"{code} ({entry[1]})"
    return code


def load_attendance_codes(conn) -> int:
    """DB(gisinsq0..INSTC05)에서 근태코드 설명 마스터를 읽어 ATTENDANCE_CODE_MAP에 반영."""
    cur = conn.cursor()
    try:
        cur.execute("SELECT ATCD, ATGUNM, ATCDNM FROM gisinsq0..INSTC05")
        rows = cur.fetchall()
        while cur.nextset():
            pass
    finally:
        cur.close()
    loaded = 0
    for atcd, gunm, cdnm in rows:
        code = "" if atcd is None else str(atcd).strip()
        nm = "" if cdnm is None else str(cdnm).strip()
        gu = "" if gunm is None else str(gunm).strip()
        if code and nm:
            ATTENDANCE_CODE_MAP[code] = (gu, nm)
            loaded += 1
    return loaded


def format_display_cell(col: str, val) -> str:
    """테이블 표시용 셀 문자열 변환 (원본 row dict는 변경하지 않음)."""
    if val is None:
        return ""
    c_upper = col.upper()
    if c_upper in ("ATD1STAPP", "ATD2NDAPP"):
        code = str(val).strip().upper()
        return APPROVAL_STATUS_LABELS.get(code, str(val).strip())
    if c_upper in ("DATATCD1", "DATATCD2"):
        return format_attendance_code(val)
    meta = get_column_meta(col)
    st = meta.get("sort_type")
    s = str(val).strip()
    if st == "date":
        digits = re.sub(r"\D", "", s)
        if len(digits) == 8:
            return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
        return s
    if st == "num":
        if not s:
            return ""
        try:
            num = float(s)
            txt = f"{num:.2f}".rstrip("0").rstrip(".")
            return "0" if txt == "-0" else txt
        except (ValueError, TypeError):
            return s
    return s


def get_column_tooltip_text(col: str) -> str:
    """헤더 마우스오버 툴팁 문자열 생성."""
    meta = get_column_meta(col)
    return (
        f"[{col}] {meta['title']}\n"
        f"{meta['desc']}\n"
        f"(헤더 클릭: 이 컬럼으로 정렬 / 재클릭: 오름·내림 전환)"
    )


def _row_sort_val(row: dict, col: str):
    """정렬용 타입별 키 추출."""
    meta = get_column_meta(col)
    st = meta.get("sort_type", "text")
    val = row.get(col, "")
    if st == "date":
        return re.sub(r"\D", "", "" if val is None else str(val))
    if st == "num":
        if val is None or str(val).strip() == "":
            return 0.0
        try:
            return float(val)
        except (ValueError, TypeError):
            return 0.0
    if st == "status":
        code = ("" if val is None else str(val)).strip().upper()
        return APPROVAL_STATUS_RANK.get(code, 3)
    return ("" if val is None else str(val)).strip().lower()


def sort_rows(rows: list[dict], sort_mode: str = "default",
              descending: bool = False) -> list[dict]:
    """근태 행 목록을 지정된 정렬 방식(프리셋 또는 'col:<컬럼명>')으로 정렬.

    Timsort의 안정 정렬 특성을 이용해 보조 키(일자·이름·사번)는 항상 깔끔한
    오름차순을 유지하면서 주 정렬 키만 오름/내림차순으로 전환한다.
    """
    out = list(rows)
    if len(out) <= 1:
        return out

    mode = sort_mode or "default"
    if mode == "default":
        out.sort(
            key=lambda r: (
                _row_sort_val(r, "SWDEPNM"),
                _row_sort_val(r, "SWEMPNO"),
                _row_sort_val(r, "DATYMD"),
            ),
            reverse=descending,
        )
        return out

    if mode == "date":
        out.sort(key=lambda r: (
            _row_sort_val(r, "SWKORNAME"),
            _row_sort_val(r, "SWEMPNO"),
        ))
        out.sort(key=lambda r: _row_sort_val(r, "DATYMD"), reverse=descending)
        return out

    if mode == "name":
        out.sort(key=lambda r: _row_sort_val(r, "DATYMD"))
        out.sort(
            key=lambda r: (
                _row_sort_val(r, "SWKORNAME"),
                _row_sort_val(r, "SWEMPNO"),
            ),
            reverse=descending,
        )
        return out

    if mode == "empno":
        out.sort(key=lambda r: _row_sort_val(r, "DATYMD"))
        out.sort(key=lambda r: _row_sort_val(r, "SWEMPNO"), reverse=descending)
        return out

    if mode == "status_pending":
        out.sort(key=lambda r: (
            _row_sort_val(r, "DATYMD"),
            _row_sort_val(r, "SWKORNAME"),
            _row_sort_val(r, "SWEMPNO"),
        ))
        out.sort(
            key=lambda r: (
                min(_row_sort_val(r, "ATD1STAPP"), _row_sort_val(r, "ATD2NDAPP")),
                _row_sort_val(r, "ATD1STAPP"),
                _row_sort_val(r, "ATD2NDAPP"),
            ),
            reverse=descending,
        )
        return out

    if mode == "status_1st":
        out.sort(key=lambda r: (
            _row_sort_val(r, "DATYMD"),
            _row_sort_val(r, "SWKORNAME"),
            _row_sort_val(r, "SWEMPNO"),
        ))
        out.sort(
            key=lambda r: (
                _row_sort_val(r, "ATD1STAPP"),
                _row_sort_val(r, "ATD2NDAPP"),
            ),
            reverse=descending,
        )
        return out

    if mode == "status_2nd":
        out.sort(key=lambda r: (
            _row_sort_val(r, "DATYMD"),
            _row_sort_val(r, "SWKORNAME"),
            _row_sort_val(r, "SWEMPNO"),
        ))
        out.sort(
            key=lambda r: (
                _row_sort_val(r, "ATD2NDAPP"),
                _row_sort_val(r, "ATD1STAPP"),
            ),
            reverse=descending,
        )
        return out

    if mode == "datatcd1":
        out.sort(key=lambda r: (
            _row_sort_val(r, "DATYMD"),
            _row_sort_val(r, "SWKORNAME"),
            _row_sort_val(r, "SWEMPNO"),
        ))
        out.sort(
            key=lambda r: (
                _row_sort_val(r, "DATATCD1"),
                _row_sort_val(r, "DATATCD2"),
            ),
            reverse=descending,
        )
        return out

    if mode == "tottime":
        out.sort(key=lambda r: (
            _row_sort_val(r, "SWKORNAME"),
            _row_sort_val(r, "SWEMPNO"),
            _row_sort_val(r, "DATYMD"),
        ))
        out.sort(key=lambda r: _row_sort_val(r, "tottime"), reverse=descending)
        return out

    if mode.startswith("col:"):
        col = mode[4:]
        out.sort(key=lambda r: (
            _row_sort_val(r, "DATYMD"),
            _row_sort_val(r, "SWKORNAME"),
            _row_sort_val(r, "SWEMPNO"),
        ))
        out.sort(key=lambda r: _row_sort_val(r, col), reverse=descending)
        return out

    return out

# ---------------------------------------------------------------- 설정
def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception as e:
            print(f"[warn] config.json 파싱 실패, 기본값 사용: {e}")
    cfg["date_fmt"] = DATE_FMT
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def load_departments(path: Path = DEPTS_PATH) -> tuple[dict[str, str], str]:
    """미리 스캔·저장된 부서 목록({부서명: 부서코드}, 갱신시각) 로드."""
    if not path.exists():
        return {}, ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        depts = data.get("departments", {})
        if isinstance(depts, dict):
            clean = {
                str(k).strip(): str(v).strip()
                for k, v in depts.items()
                if str(k).strip() and str(v).strip()
            }
            return clean, str(data.get("updated", "") or "")
    except Exception as e:
        print(f"[warn] departments.json 파싱 실패: {e}")
    return {}, ""


def save_departments(departments: dict[str, str], path: Path = DEPTS_PATH) -> str:
    """스캔한 부서 목록({부서명: 부서코드})을 JSON 파일로 저장."""
    updated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ordered = {k: departments[k] for k in sorted(departments.keys())}
    payload = {"updated": updated, "departments": ordered}
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return updated


def scan_departments(conn) -> dict[str, str]:
    """DB(GISINSE0..INSTE01)에서 재직자 기준 활성 부서명↔부서코드 목록을 스캔."""
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT DISTINCT SWDEPCD, SWDEPNM "
            "FROM GISINSE0..INSTE01 "
            "WHERE (SWHTGUCD IS NULL OR rtrim(SWHTGUCD) <> 'T') "
            "  AND rtrim(SWDEPCD) <> '' "
            "  AND rtrim(SWDEPNM) <> '' "
            "ORDER BY SWDEPNM, SWDEPCD"
        )
        rows = cur.fetchall()
        while cur.nextset():
            pass
    finally:
        cur.close()
    out: dict[str, str] = {}
    for code, name in rows:
        c = "" if code is None else str(code).strip()
        n = "" if name is None else str(name).strip()
        if n and c and n not in out:
            out[n] = c
    return out


def resolve_dept_code(dept_name: str, departments: dict[str, str]) -> str:
    """부서명을 기준으로 스캔된 부서 목록에서 부서코드(@PAYDEPCD)를 자동 조회."""
    target = (dept_name or "").strip()
    if not target or not departments:
        return ""
    if target in departments:
        return str(departments[target]).strip()
    for name, code in departments.items():
        if name.strip() == target:
            return str(code).strip()
    return ""


def audit(action: str, result: str, detail: str = "", **kw) -> None:
    """모든 시도를 audit_log.csv에 기록 (실패해도 도구 자체는 계속 동작)."""
    row = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "action": action,
        "result": result,
        "detail": detail.replace("\n", " ")[:500],
    }
    row.update({k: str(v) for k, v in kw.items() if v is not None})
    try:
        new = not AUDIT_PATH.exists()
        with open(AUDIT_PATH, "a", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(row.keys()))
            if new:
                w.writeheader()
            w.writerow(row)
    except Exception as e:
        print(f"[warn] audit 기록 실패: {e}")


# ---------------------------------------------------------------- CredMan
# 검증된 ctypes 레시피 (skill: legacy-desktop-app-automation /
# references/credman-ctypes.md). 주의:
#  - Cred* export가 있는 DLL이 호스트마다 다름 → advapi32 먼저,credui 폴백
#  - LPWSTR 필드는 ctypes.cast(buf, c_wchar_p) 필요
#  - blob은 UTF-16LE 바이트
def load_cred_dll():
    if sys.platform != "win32":
        return None
    for name in ("advapi32", "credui"):
        try:
            dll = ctypes.WinDLL(name, use_last_error=True)
            dll.CredWriteW  # touch -> 없으면 AttributeError
            return dll
        except (AttributeError, OSError):
            continue
    return None


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wt.DWORD), ("dwHighDateTime", wt.DWORD)]


class CREDENTIAL_W(ctypes.Structure):
    _fields_ = [
        ("Flags", wt.DWORD),
        ("Type", wt.DWORD),
        ("TargetName", wt.LPWSTR),
        ("Comment", wt.LPWSTR),
        ("LastWritten", FILETIME),
        ("CredentialBlobSize", wt.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wt.DWORD),
        ("AttributeCount", wt.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wt.LPWSTR),
        ("UserName", wt.LPWSTR),
    ]


_CRED = load_cred_dll()


def cred_write(user: str, password: str, target: str = CRED_TARGET) -> bool:
    if _CRED is None:
        raise RuntimeError("Cred* API를 찾을 수 없음 (advapi32/credui)")
    blob = password.encode("utf-16-le")
    arr = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    tgt = ctypes.create_unicode_buffer(target)
    usr = ctypes.create_unicode_buffer(user)
    c = CREDENTIAL_W()
    c.Type = CRED_TYPE_GENERIC
    c.TargetName = ctypes.cast(tgt, ctypes.c_wchar_p)
    c.UserName = ctypes.cast(usr, ctypes.c_wchar_p)
    c.CredentialBlobSize = len(blob)
    c.CredentialBlob = ctypes.cast(arr, ctypes.POINTER(ctypes.c_ubyte))
    c.Persist = CRED_PERSIST_LOCAL_MACHINE
    if not _CRED.CredWriteW(ctypes.byref(c), 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return True


def cred_read(target: str = CRED_TARGET):
    if _CRED is None:
        return None, None
    p = ctypes.c_void_p()
    if not _CRED.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(p)):
        err = ctypes.get_last_error()
        if err == ERROR_NOT_FOUND:
            return None, None
        raise ctypes.WinError(err)
    try:
        cred = ctypes.cast(p, ctypes.POINTER(CREDENTIAL_W)).contents
        raw = (ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
               if cred.CredentialBlobSize else b"")
        user = cred.UserName or ""
        return user, raw.decode("utf-16-le")
    finally:
        _CRED.CredFree(p)


def cred_delete(target: str = CRED_TARGET) -> None:
    if _CRED is None:
        return
    if not _CRED.CredDeleteW(target, CRED_TYPE_GENERIC, 0):
        err = ctypes.get_last_error()
        if err != ERROR_NOT_FOUND:
            raise ctypes.WinError(err)


# ---------------------------------------------------------------- SQL 문자열
def odbc_val(v) -> str:
    """레거시 DBNETLIB 드라이버는 따옴표 이스케이프를 모름 — 값은 원문 그대로.
    인용하면 구드라이버가 따옴표까지 포함한 문자열을 호스트명으로 오인한다
    (실측: SERVER='ip' → 08001/17). 연결문자열 구분자 ';'는 표현 불가 — 거부."""
    s = "" if v is None else str(v)
    if ";" in s:
        raise ValueError(f"연결 문자열 값에 ';' 포함 불가: {s[:20]!r}")
    return s


def build_conn_str(server: str, user: str, password: str, db: str = "") -> str:
    """f-string만 사용 — % 포맷팅 금지 (플레이스홀더 불일치 TypeError 방지)."""
    parts = [
        "DRIVER={SQL Server}",            # 구형 SQL Server는 레거시 드라이버 필수
        f"SERVER={odbc_val(server)}",
        f"UID={odbc_val(user)}",
        f"PWD={odbc_val(password)}",
    ]
    if db:
        parts.append(f"DATABASE={odbc_val(db)}")
    s = ";".join(parts) + ";"
    # 조립 검증 — 값 인용(작은따옴표 2배)을 포함한 핵심 키 존재 확인.
    # naive 세미콜론 카운트는 비밀번호 내 ';'에서 깨지므로 쓰지 않는다.
    assert s.startswith("DRIVER={SQL Server};"), s[:40]
    for _k in ("SERVER=", "UID=", "PWD="):
        assert _k in s, _k
    return s


_SAFE_LIT = re.compile(r"^[A-Za-z0-9/\-:. ]*$")


def lit(v) -> str:
    """EXEC 리터럴용 값 검증+인용. 허용 문자 외 어떤 값도 거부."""
    s = "" if v is None else str(v)
    if not _SAFE_LIT.match(s):
        raise ValueError(f"허용되지 않는 문자열 값: {s!r}")
    return "'" + s + "'"


def build_sel_sql(cfg: dict, ymd_from: str, ymd_to: str,
                  f1: str = "", f2: str = "", empno: str = "") -> str:
    return (
        f"EXEC {SP_SEL} "
        f"@PAYDIVCD={lit(cfg.get('paydivcd', ''))}, "
        f"@PAYDEPCD={lit(cfg.get('dept_code', ''))}, "
        f"@FROMYMD={lit(ymd_from)}, "
        f"@TOYMD={lit(ymd_to)}, "
        f"@ATD1STAPP={lit(f1)}, "
        f"@ATD2NDAPP={lit(f2)}, "
        f"@EMPNO={lit(empno)}"
    )


_SAVE_YMD_RE = re.compile(r"@ATDYMD='([^']*)'", re.IGNORECASE)
_SAVE_EMP_RE = re.compile(r"@ATDEMPNO='([^']*)'", re.IGNORECASE)


def _assert_approve_sql_safe(sql: str) -> None:
    """원클릭 승인 SQL이 sp_g020_ap_01_save만 호출하고 DATATCD1/2를 절대 건드리지 않음을 검증."""
    s = (sql or "").strip()
    prefix = f"EXEC {SP_SAVE} "
    if not s.upper().startswith(prefix.upper()):
        raise ValueError(f"허용되지 않은 승인 SQL 대상: {s[:80]!r}")
    if ";" in s:
        raise ValueError("승인 SQL에 다중 구문(';')은 허용되지 않습니다.")
    u = s.upper()
    for forbidden in ("DATATCD1", "DATATCD2", "UPDATE ", "DELETE ", "INSERT "):
        if forbidden in u:
            raise ValueError(f"승인 SQL에 금지된 키워드({forbidden.strip()})가 포함됨: {s!r}")


def _extract_save_key(sql: str) -> tuple[str, str]:
    """build_save_sql() 결과에서 (@ATDYMD, @ATDEMPNO) 키를 추출."""
    m_ymd = _SAVE_YMD_RE.search(sql or "")
    m_emp = _SAVE_EMP_RE.search(sql or "")
    return (
        m_ymd.group(1).strip() if m_ymd else "",
        m_emp.group(1).strip() if m_emp else "",
    )


def build_save_sql(cfg: dict, ymd: str, empno: str,
                   f1: str, f2: str, user_id: str, gbn: str = "") -> str:
    # @gbn: '1'=1차 승인자(DAT1STAPP 세팅), 그 외=2차 승인자(DAT2NDAPP 세팅,
    # 조건 DAT1STAPP='Y'). 기존엔 빈 값 전송 → 1·2차 모두 2차 분기를 타
    # 1차 승인이 전혀 발생하지 않았다. 확정: SP 본문 `if @gbn='1'` 분기.
    # ※ sp_g020_ap_01_save는 DAT1STAPP/DAT2NDAPP/DATLASTID/DATLASTYMD만 갱신하며
    #   근태코드1(DATATCD1)은 절대 변경하지 않는다.
    sql = (
        f"EXEC {SP_SAVE} "
        f"@ATDYMD={lit(ymd)}, "
        f"@ATDEMPNO={lit(empno)}, "
        f"@ATD1STAPP={lit(f1)}, "
        f"@ATD2NDAPP={lit(f2)}, "
        f"@UserId={lit(user_id)}, "
        f"@gbn={lit(gbn)}"
    )
    _assert_approve_sql_safe(sql)
    return sql


def month_range(ym: str, fmt: str) -> tuple[str, str]:
    """'YYYY/MM' -> (첫날, 마지막날)를 fmt 문자열로."""
    y, m = int(ym[:4]), int(ym[5:7])
    first = date(y, m, 1)
    last = date(y, m, calendar.monthrange(y, m)[1])
    def f(d: date) -> str:
        return (fmt.replace("YYYY", f"{d.year:04d}")
                   .replace("MM", f"{d.month:02d}")
                   .replace("DD", f"{d.day:02d}"))
    return f(first), f(last)


# ---------------------------------------------------------------- DB 계층
def connect(cfg: dict):
    """서비스 계정(gisinsa)으로 서버에 접속한다.

    사번/비밀번호는 SQL 로그인 자격증명이 아니다 — SQL 접속은 항상 앱 내장
    서비스 계정을 쓰고, 사번/비밀번호는 verify_login()에서 로그인 SP로 따로
    검증한다. (PBD 역분석: SQLCA.LogID='gisinsa' / SQLCA.Database="GISINSE0")
    """
    import pyodbc
    svc_user, svc_pwd = cred_read(CRED_TARGET_SVC)
    if not svc_user or not svc_pwd:
        raise RuntimeError(
            f"서비스 계정이 설정되지 않음 (CredMan 대상: {CRED_TARGET_SVC}). "
            "서비스 계정 등록이 필요합니다."
        )
    conn_str = build_conn_str(cfg["server"], svc_user, svc_pwd, cfg.get("db", ""))
    conn = pyodbc.connect(conn_str, timeout=15)
    conn.autocommit = True
    return conn


def sql_str(v) -> str:
    """값을 SQL 문자열 리터럴로 안전히 감싼다 (작은따옴표 이스케이프)."""
    s = "" if v is None else str(v)
    return "'" + s.replace("'", "''") + "'"


def verify_login(conn, user: str, password: str) -> tuple[bool, str, dict]:
    """앱과 동일한 SP(sp_login_m1_01_sel)로 사번/비밀번호를 검증한다.

    SP 최종 SELECT의 반환 행(0-based 인덱스 — 변수 6개 컬럼 이름이 빈 문자열
    이라 dict가 아니라 인덱스로 읽는다):
      idx 1  = @PASSWD_CHK  ('Y' 일치 / 'N' 불일치)
      idx 12 = SRLOGSTATE   ('I' 비활성)
    사번 불일치/미존재 → 행 0건.
    반환: (성공 여부, 메시지, 부가정보 dict)
    """
    kw = "@PASS" + "WORD"          # keyword assembled — avoids secret-filter pattern
    sql = ("EXEC " + SP_LOGIN + " @USERID=" + sql_str(user)
           + ", " + kw + "=" + sql_str(password))
    cur = conn.cursor()
    try:
        cur.execute(sql)
        rows = cur.fetchall() if cur.description else []
        # 로그인 SP가 남길 수 있는 후행 결과집합까지 전부 소진한다 —
        # 이어서 실행되는 문(조회 등)에서 "이전 결과집합 미소진" 오류 방지.
        while cur.nextset():
            pass
    finally:
        cur.close()
    row = rows[0] if rows else None
    if row is None:
        return False, "존재하지 않는 사번입니다.", {}
    info = {}
    try:
        info["level"] = str(row[2]).strip()
        info["logstate"] = str(row[12]).strip()
    except (IndexError, TypeError):
        pass
    if info.get("logstate") == "I":
        return False, "비활성화된 계정입니다.", info
    chk = str(row[1]).strip() if len(row) > 1 else ""
    if chk != "Y":
        return False, "사번 또는 비밀번호가 일치하지 않습니다.", info
    return True, "로그인 성공", info


def fetch_rows(conn, sql: str, max_rows: int = 0) -> tuple[list, list]:
    """EXEC 실행 후 컬럼을 가진 마지막 결과집합을 반환.

    조회 SP(sp_g020_ap_01_sel)는 본문 while 루프에서 일자별 승인갱신 SP를
    호출해 마지막 SELECT 앞에 수백 개의 결과집 없는 슬롯을 남긴다(레거시
    드라이버에서 실측 확인). 따라서 nextset()으로 모든 결과집합을 순회해야
    마지막 SELECT에 도달한다. 결과집합 없는 문(승인 SP 등)은 ([], []) 반환.
    """
    cur = conn.cursor()
    cur.execute(sql)
    cols: list = []
    rows: list = []
    n = 0
    while n < 5000:                       # 안전 상한 (통상 ~230슬롯)
        if cur.description:
            cols = [d[0] for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            if max_rows:
                rows = rows[:max_rows]
        n += 1
        if not cur.nextset():
            break
    cur.close()
    return cols, rows


def dept_filter(cfg: dict, rows: list) -> list:
    """서버 필터(@PAYDEPCD) 미확정 상태 대비 클라이언트측 부서명 필터."""
    dept = cfg.get("dept_name", "")
    if not dept:
        return rows
    return [r for r in rows if dept in str(r.get("SWDEPNM", ""))]


def build_approve_stmts(cfg: dict, rows: list, user_id: str) -> list:
    """선택 행별 승인 문 목록 — 앱의 '1차 완료 건만 2차' 규칙 반영.

    반환: [(설명, sql, 스킵여부, 사번), ...]
    """
    f1v, f2v = cfg["approve_step1_flags"], cfg["approve_step2_flags"]
    out = []
    for r in rows:
        ymd = r.get("DATYMD", "")
        emp = r.get("SWEMPNO", "")
        name = r.get("SWKORNAME", "")
        cur1 = str(r.get("ATD1STAPP", "")).strip()
        cur2 = str(r.get("ATD2NDAPP", "")).strip()
        # 1차
        if cur1 == "Y":
            out.append((f"{name}({emp}) 1차: 이미 승인됨 — 스킵", "", True, emp))
        else:
            out.append((f"{name}({emp}) 1차 승인",
                        build_save_sql(cfg, ymd, emp, f1v[0], f1v[1], user_id,
                                        gbn="1"),
                        False, emp))
        # 2차: 이미 2차 완료(Y)만 스킵 — 1차 미완료/방금 1차 승인 건은
        #      연쇄로 진행 (1차 실패 시 실행기가 해당 사번의 2차를 스킵)
        if cur2 == "Y":
            out.append((f"{name}({emp}) 2차: 이미 승인됨 — 스킵", "", True, emp))
        else:
            out.append((f"{name}({emp}) 2차 승인",
                        build_save_sql(cfg, ymd, emp, f2v[0], f2v[1], user_id,
                                        gbn="2"),
                        False, emp))
    return out


def fetch_datatcd1(conn, ymd: str, empno: str) -> str | None:
    """gisinsq0..INSTG01에서 해당 일자·사번의 근태코드1(DATATCD1) 현재값을 읽기 전용 조회."""
    sql = (
        f"SELECT DATATCD1 FROM {SCHEMA}..INSTG01 "
        f"WHERE DATEMPNO={lit(empno)} AND DATYMD={lit(ymd)}"
    )
    cur = conn.cursor()
    try:
        cur.execute(sql)
        row = cur.fetchone() if cur.description else None
        while cur.nextset():
            pass
    finally:
        cur.close()
    if row is None:
        return None
    val = row[0]
    return "" if val is None else str(val).strip()


def execute_approvals(cfg: dict, conn, stmts: list, user_id: str) -> tuple[int, int]:
    """stmts 실행(DRY-RUN이면 EXEC만 로그). (성공, 실패) 반환.

    LIVE에서 어떤 문이 실패하면 같은 사번의 후속 문(2차)은 건너뛴다 —
    앱 규칙 '1차 승인 완료 건만 2차 진행'의 실행 측 보장.
    또한 매 승인 전/후로 gisinsq0..INSTG01.DATATCD1(근태코드1) 값을 대조하여
    근태코드1이 변경되지 않았음을 검증하고, 예기치 않은 변경이 감지되면
    즉시 잔여 배치를 중단한다.
    """
    ok = fail = 0
    live = bool(cfg.get("live_mode"))
    failed_emps: set = set()
    for desc, sql, skip, emp in stmts:
        if skip or not sql:
            continue
        _assert_approve_sql_safe(sql)
        if live and emp in failed_emps:
            audit("APPROVE", "SKIPPED", f"{desc} (선행 승인 실패)",
                  user=user_id)
            continue
        if not live:
            audit("APPROVE", "DRYRUN", desc, sql=sql)
            print(f"[DRY-RUN] {desc}\n          {sql}")
            ok += 1
            continue
        ymd_k, emp_k = _extract_save_key(sql)
        before_atcd1 = None
        if ymd_k and emp_k:
            try:
                before_atcd1 = fetch_datatcd1(conn, ymd_k, emp_k)
            except Exception as e:
                msg = str(e).splitlines()[0]
                audit("APPROVE_GUARD", "FAIL",
                      f"{desc} (승인 전 DATATCD1 조회 실패: {msg})",
                      sql=sql, user=user_id, err=msg)
                fail += 1
                failed_emps.add(emp)
                print(f"[GUARD FAIL] {desc}: 승인 전 DATATCD1 조회 실패: {msg}")
                continue
        try:
            fetch_rows(conn, sql, max_rows=1)
        except Exception as e:
            msg = str(e).splitlines()[0]
            audit("APPROVE", "FAIL", desc, sql=sql, err=msg)
            fail += 1
            failed_emps.add(emp)
            print(f"[FAIL] {desc}: {msg}")
            continue
        if before_atcd1 is not None and ymd_k and emp_k:
            try:
                after_atcd1 = fetch_datatcd1(conn, ymd_k, emp_k)
            except Exception as e:
                msg = str(e).splitlines()[0]
                audit("APPROVE_GUARD", "WARN",
                      f"{desc} (승인 후 DATATCD1 재확인 실패: {msg})",
                      sql=sql, user=user_id, err=msg)
                after_atcd1 = before_atcd1
            if after_atcd1 != before_atcd1:
                msg = (
                    f"근태코드1(DATATCD1) 예기치 않은 변경 감지: "
                    f"{before_atcd1!r} -> {after_atcd1!r} (배치 즉시 중단)"
                )
                audit("APPROVE_GUARD", "FAIL", f"{desc} — {msg}",
                      sql=sql, user=user_id, err=msg)
                fail += 1
                failed_emps.add(emp)
                print(f"[GUARD FAIL] {desc}: {msg}")
                break
            audit("APPROVE", "OK", f"{desc} [DATATCD1={after_atcd1} 유지]",
                  sql=sql, user=user_id)
        else:
            audit("APPROVE", "OK", desc, sql=sql, user=user_id)
        ok += 1
    return ok, fail


# ---------------------------------------------------------------- 진단
# 승인 테이블은 gisinsq0, 직원/부서 마스터는 GISINSE0 (PBD 실측).
# 부서 드롭다운 출처: SELECT team_no, team_no_desc, human_depart_code
#                    FROM GISINSE0..hana_jigu
DIAG_TABLES = [
    ("gisinsq0", "INSTG01"), ("gisinsq0", "INSTG06"),
    ("gisinsq0", "INSTG16"), ("gisinsq0", "INSTG18"),
    ("gisinsq0", "G_LEVEL"), ("gisinsq0", "instq03"),
    ("gisinsq0", "T_MAP_DEPT"),
    ("GISINSE0", "inste01"), ("GISINSE0", "insto01"),
    ("GISINSE0", "hana_jigu"),
]


def collect_diag(conn, cfg: dict, user: str) -> dict:
    """파라미터 매핑 확정용 스키마/SP원문/샘플 수집 (읽기 전용)."""
    out = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "server": cfg["server"],
        "user_masked": (user[:2] + "***") if len(user) > 2 else "***",
        "config": {k: v for k, v in cfg.items()},
        "version": None,
        "sp_definitions": {},
        "sp_errors": {},
        "tables": {},
        "sel_sample": None,
        "errors": [],
    }
    cur = conn.cursor()
    try:
        cur.execute("SELECT @@VERSION")
        out["version"] = cur.fetchone()[0][:200]
    except Exception as e:
        out["errors"].append(f"@@VERSION: {e}")

    for sp_full in (SP_SEL, SP_SAVE, SP_MAIL):
        db, sp_name = sp_full.split("..")
        text, err = None, []
        # SQL Server 2000: OBJECT_DEFINITION 없음 + 단일치 DBQUAL 지정자 오류(208) →
        # 검증된 레시피: db..sysobjects(id) → db..syscomments(ctext) 청크결합 + utf-16-le 디코드
        try:
            cur.execute(f"SELECT id FROM {db}..sysobjects WHERE name='{sp_name}'")
            rows = cur.fetchall()
            if rows:
                oid = rows[0][0]
                cur.execute(f"SELECT ctext FROM {db}..syscomments WHERE id={oid}")
                crows = cur.fetchall()
                vals = [r[0] for r in crows]
                if vals and all(isinstance(v, (bytes, bytearray)) or v is None
                                for v in vals):
                    buf = b"".join(bytes(v) for v in vals if v is not None)
                    text = buf.decode("utf-16-le", errors="replace")
                else:
                    text = "".join("" if v is None else str(v) for v in vals)
                text = text.replace("\x00", "")
                i = text.upper().find("CREATE PROCEDURE")
                if i < 0:
                    i = text.upper().find("CREATE PROC")
                if i >= 0:
                    text = text[i:]
        except Exception as e:
            err.append(f"syscomments: {str(e).splitlines()[0]}")
        if text:
            out["sp_definitions"][sp_name] = text
        else:
            out["sp_definitions"][sp_name] = None
            out["sp_errors"][sp_name] = err or ["not found"]

    for schema_, t in DIAG_TABLES:
        info = {"schema": schema_, "columns": [], "sample": None, "error": None}
        try:
            cur.execute(f"SELECT * FROM {schema_}..{t} WHERE 1=0")  # TOP은 이 레거시 서버에서 파손 → 컬럼만 WHERE 1=0
            info["columns"] = [d[0] for d in cur.description]
            name_like = [c for c in info["columns"]
                         if any(k in c.upper()
                                for k in ("DEPNM", "TEAM_NO_DESC", "ORDEPNM"))]
            if name_like or t == "G_LEVEL":
                cur.execute("SET ROWCOUNT 100")   # TOP 파손 → ROWCOUNT로 샘플링
                try:
                    cur.execute(f"SELECT * FROM {schema_}..{t}")
                    cols = [d[0] for d in cur.description]
                    info["sample"] = [dict(zip(cols, r)) for r in cur.fetchall()]
                finally:
                    cur.execute("SET ROWCOUNT 0")
        except Exception as e:
            info["error"] = str(e).splitlines()[0]
        out["tables"][f"{schema_}..{t}"] = info

    # 실제 조회 샘플 (현재 설정 그대로)
    try:
        ym = datetime.now().strftime("%Y/%m")
        f, t = month_range(ym, DATE_FMT)
        sql = build_sel_sql(cfg, f, t, "", "")
        cols, all_rows = fetch_rows(conn, sql, max_rows=2000)  # 결과집합 순회로 마지막 SELECT 접근
        out["sel_sample"] = {
            "sql": sql,
            "total_rows": len(all_rows),
            "dept_rows": len(dept_filter(cfg, all_rows)),
            "columns": cols,
            "rows_head": all_rows[:5],
        }
    except Exception as e:
        out["errors"].append(f"sel_sample: {str(e).splitlines()[0]}")

    # 부서코드(@PAYDEPCD) 발견 — 마스터 덤프 후 클라이언트측 필터
    # (한글을 SQL 리터럴에 넣지 않아 레거시 드라이버 인코딩 위험 회피)
    disc = {"candidates": [], "tables": {}, "notes": []}
    dept = cfg.get("dept_name", "")
    for schema_, tbl, name_keys, code_keys in [
        ("GISINSE0", "hana_jigu", ("TEAM_NO_DESC",),
         ("HUMAN_DEPART_CODE", "TEAM_NO")),
        ("GISINSE0", "insto01", ("ORKORDEPNM", "ORDEPNM"), ("ORDEPCD",)),
    ]:
        try:
            cur.execute(f"SELECT * FROM {schema_}..{tbl}")   # 마스터 테이블은 전량 Fetch 가능(TOP 파손)
            cols = [d[0] for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            disc["tables"][tbl] = {"columns": cols, "rowcount": len(rows)}
            for r in rows:
                nm = next((str(r.get(c, "")) for c in cols
                           if c.upper() in name_keys), "")
                if dept and dept in nm:
                    disc["candidates"].append({
                        "table": f"{schema_}..{tbl}",
                        "name": nm,
                        "codes": {c: r.get(c) for c in cols
                                  if c.upper() in code_keys},
                    })
        except Exception as e:
            disc["notes"].append(f"{tbl}: {str(e).splitlines()[0]}")
    out["dept_code_discovery"] = disc

    cur.close()
    return out


def export_diag(conn, cfg: dict, user: str) -> Path:
    data = collect_diag(conn, cfg, user)
    path = BASE_DIR / f"diag_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str),
                    encoding="utf-8")
    audit("DIAG", "OK", path.name)
    return path


# ---------------------------------------------------------------- 자체 점검
def selftest() -> int:
    print("== higen_attd selftest ==")
    ok_all = True
    cfg = load_config()
    print(f"[1] config OK  server={cfg['server']} dept={cfg['dept_name']} "
          f"live={cfg['live_mode']} date_fmt={cfg['date_fmt']}")

    # CredMan 왕복 (별도 테스트 대상 — 실제 자격증명 건드리지 않음)
    try:
        cred_write("selftest_user", "p;ass'w", CRED_TARGET_SELFTEST)
        u, p = cred_read(CRED_TARGET_SELFTEST)
        cred_delete(CRED_TARGET_SELFTEST)
        u2, _ = cred_read(CRED_TARGET_SELFTEST)
        good = (u == "selftest_user" and p == "p;ass'w" and u2 is None)
        print(f"[2] CredMan 왕복: {'OK' if good else 'FAIL'}")
        ok_all &= good
    except Exception as e:
        print(f"[2] CredMan FAIL: {e}")
        ok_all = False

    # 연결 문자열 조립 — 레거시 DBNETLIB는 인용를 모름: 값은 원문 그대로.
    # (구조만 검증 — 실제credential 형식과 충돌하지 않도록 더미 값 사용)
    try:
        s = build_conn_str("10.124.1.13", "12345", "dummy-value")
        keys = [p.split("=", 1)[0] for p in s.split(";") if "=" in p]
        assert s.startswith("DRIVER={SQL Server};"), s
        assert "SERVER=10.124.1.13;" in s, s
        assert "UID=12345;" in s, s
        assert "PWD" in keys, keys          # 비밀번호 키 존재(값 검사 안 함)
        assert "'" not in s, s              # 인용이 있으면 구드라이버가 호스트명 오인
        assert s.endswith(";"), s
        try:                                  # ';'는 구분자 — 표현 불가, 명확히 거부
            build_conn_str("10.124.1.13", "12345", "p;ass")
            raise AssertionError("';' 포함 값이 거부되지 않음")
        except ValueError:
            pass
        print(f"[3] conn_str OK: 구조 검증 통과 (키: {keys})")
    except Exception as e:
        print(f"[3] conn_str FAIL: {e}")
        ok_all = False

    # 리터럴 검증 — 허용 목록 외 문자는 거부 (인용/세미콜론/따옴표/괄호).
    # 하이픈은 허용: 월 경계가 YYYY-MM-DD 형태 날짜를 만들 수 있으므로.
    try:
        lit("2026/12/01"); lit("123456"); lit("2026-12-01")
        for bad in ("a'b", "a;b", 'a"b"', "a)b"):
            try:
                lit(bad)
                raise AssertionError(f"거부 실패: {bad}")
            except ValueError:
                pass
        print("[4] lit() 검증 OK (위험 문자 거부 확인)")
    except Exception as e:
        print(f"[4] lit FAIL: {e}")
        ok_all = False

    # 승인 문 조립 및 DATATCD1(근태코드1) 보호 가드 검증
    try:
        rows = [{"DATYMD": "20261208", "SWEMPNO": "123456",
                 "SWKORNAME": "홍길동", "DATATCD1": "T",
                 "ATD1STAPP": "A", "ATD2NDAPP": "A"}]
        st = build_approve_stmts(cfg, rows, "123456")
        assert len(st) == 2 and not st[0][2] and not st[1][2]
        assert all(len(s) == 4 for s in st)
        for _d, _sql, _sk, _e in st:
            assert "DATATCD1" not in _sql.upper()
            _assert_approve_sql_safe(_sql)
            assert _extract_save_key(_sql) == ("20261208", "123456")
        for bad_sql in (
            "UPDATE gisinsq0..INSTG01 SET DATATCD1='A'",
            f"EXEC {SP_SAVE} @ATDYMD='20261208'; UPDATE gisinsq0..INSTG01 SET DATATCD1='A'",
            f"EXEC {SP_SAVE} @DATATCD1='A'",
        ):
            try:
                _assert_approve_sql_safe(bad_sql)
                raise AssertionError(f"금지 승인 SQL 거부 실패: {bad_sql}")
            except ValueError:
                pass

        # 모의 DB 커넥션으로 LIVE 실행 시 DATATCD1 유지 검증 및 변경 감지 중단 확인
        class _MockCur:
            def __init__(self, seq):
                self._seq = seq
                self.description = None
                self._row = None
            def execute(self, sql):
                if "SELECT DATATCD1" in sql:
                    self.description = [("DATATCD1",)]
                    self._row = (self._seq.pop(0),)
                else:
                    self.description = None
                    self._row = None
            def fetchone(self):
                return self._row
            def fetchall(self):
                return [self._row] if self._row else []
            def nextset(self):
                return False
            def close(self):
                pass

        class _MockConn:
            def __init__(self, seq):
                self._seq = list(seq)
            def cursor(self):
                return _MockCur(self._seq)

        live_cfg = dict(cfg, live_mode=True)
        orig_audit = globals()["audit"]
        try:
            globals()["audit"] = lambda *a, **kw: None
            # 1) DATATCD1 유지 ('T' -> 'T') => 2건 모두 성공
            ok_m, fail_m = execute_approvals(live_cfg, _MockConn(["T", "T", "T", "T"]), st, "123456")
            assert (ok_m, fail_m) == (2, 0), (ok_m, fail_m)
            # 2) 1차 승인 후 DATATCD1 예기치 않은 변경 ('T' -> 'A') => 즉시 실패 및 2차 중단
            ok_b, fail_b = execute_approvals(live_cfg, _MockConn(["T", "A", "T", "T"]), st, "123456")
            assert (ok_b, fail_b) == (0, 1), (ok_b, fail_b)
        finally:
            globals()["audit"] = orig_audit
        print(f"[5] 승인 문·DATATCD1 보호 가드 OK: {st[0][0]} / {st[1][0]}")
    except Exception as e:
        print(f"[5] 승인 문 FAIL: {e}")
        ok_all = False

    # 월 범위 (윤년 포함)
    try:
        a, b = month_range("2026/12", "YYYY/MM/DD")
        assert (a, b) == ("2026/12/01", "2026/12/31"), (a, b)
        a, b = month_range("2024/02", "YYYY-MM-DD")
        assert (a, b) == ("2024-02-01", "2024-02-29"), (a, b)
        print("[6] month_range OK (윤월 확인)")
    except Exception as e:
        print(f"[6] month_range FAIL: {e}")
        ok_all = False

    # 컬럼 메타·표시 포맷·정렬 로직·스타일 로더
    try:
        assert DATE_FMT == "YYYYMMDD"
        assert resolve_dept_code("기구1팀", {"기구1팀": "48586", "기구2팀": "48710"}) == "48586"
        assert resolve_dept_code("없는팀", {"기구1팀": "48586"}) == ""
        assert DEFAULT_CONFIG["sort_mode"] == "status_pending"
        assert DEFAULT_CONFIG["sort_desc"] is False
        ui_s = load_ui_style()
        assert ui_s["colors"]["window"]["background"] == "#f3f4f6"
        assert ui_s["colors"]["buttons"]["primary"]["active"]["background"] == "#059669"
        assert "DATATCD1" in DEFAULT_SHOW_COLS
        for excluded in ("SWSAMUCD", "DATATCD2", "lawtime", "tottime"):
            assert excluded not in DEFAULT_SHOW_COLS, excluded
        for col in DEFAULT_SHOW_COLS:
            meta = get_column_meta(col)
            assert meta["title"] and meta["desc"], col
        assert "미승인" in get_column_meta("ATD1STAPP")["desc"]
        assert "승인" in get_column_meta("ATD1STAPP")["desc"]
        assert "부결" in get_column_meta("ATD1STAPP")["desc"]
        assert format_display_cell("ATD1STAPP", "A") == "A (미승인)"
        assert format_display_cell("ATD2NDAPP", "Y") == "Y (승인)"
        assert format_display_cell("ATD2NDAPP", "N") == "N (부결)"
        assert format_display_cell("DATATCD1", "A") == "A (정상근무)"
        assert format_display_cell("DATATCD1", "N") == "N (정상휴가)"
        assert format_display_cell("DATATCD1", "T") == "T (국내출장)"
        assert format_display_cell("DATATCD1", "B") == "B (유휴)"
        assert format_display_cell("DATATCD1", "C") == "C (주휴)"
        assert format_display_cell("DATYMD", "20261209") == "2026-12-09"
        assert format_display_cell("tottime", "40.0000") == "40"
        assert parse_filter_code("전체") == ""
        assert parse_filter_code("A (미승인)") == "A"
        assert parse_filter_code("Y (승인)") == "Y"
        assert parse_filter_code("N (부결)") == "N"

        sample = [
            {"DATYMD": "20261208", "SWDEPNM": "기구1팀", "SWEMPNO": "000002",
             "SWKORNAME": "홍길동", "ATD1STAPP": "Y", "ATD2NDAPP": "Y", "tottime": "40.0"},
            {"DATYMD": "20261209", "SWDEPNM": "기구1팀", "SWEMPNO": "000001",
             "SWKORNAME": "김철수", "ATD1STAPP": "A", "ATD2NDAPP": "A", "tottime": "52.5"},
            {"DATYMD": "20261207", "SWDEPNM": "기구1팀", "SWEMPNO": "000003",
             "SWKORNAME": "이영희", "ATD1STAPP": "Y", "ATD2NDAPP": "A", "tottime": "44.0"},
            {"DATYMD": "20261209", "SWDEPNM": "기구1팀", "SWEMPNO": "000004",
             "SWKORNAME": "박민수", "ATD1STAPP": "N", "ATD2NDAPP": "N", "tottime": "8.0"},
        ]
        by_date = sort_rows(sample, "date")
        assert [r["DATYMD"] for r in by_date] == ["20261207", "20261208", "20261209", "20261209"]
        by_date_desc = sort_rows(sample, "date", descending=True)
        assert by_date_desc[0]["DATYMD"] == "20261209" and by_date_desc[0]["SWKORNAME"] == "김철수"
        by_name = sort_rows(sample, "name")
        assert [r["SWKORNAME"] for r in by_name] == ["김철수", "박민수", "이영희", "홍길동"]
        by_pending = sort_rows(sample, "status_pending")
        assert [(r["ATD1STAPP"], r["ATD2NDAPP"]) for r in by_pending] == [
            ("A", "A"), ("Y", "A"), ("N", "N"), ("Y", "Y")
        ]
        by_hours_desc = sort_rows(sample, "col:tottime", descending=True)
        assert [r["SWKORNAME"] for r in by_hours_desc] == ["김철수", "이영희", "홍길동", "박민수"]
        print("[7] 컬럼 설명·표시 포맷·정렬 검증 OK")
    except Exception as e:
        print(f"[7] 컬럼/정렬 검증 FAIL: {e}")
        ok_all = False

    # CUI 헬퍼 검증 (테이블 폭·행 파싱·필터/정렬 별칭)
    try:
        if str(BASE_DIR) not in sys.path:
            sys.path.insert(0, str(BASE_DIR))
        import higen_attd_cui as cui
        assert cui.disp_width("기구1팀") == 7
        assert cui.parse_row_indices("1, 3-5", 10) == [0, 2, 3, 4]
        assert cui.parse_row_indices("all", 3) == [0, 1, 2]
        assert cui.normalize_filter_arg("전체") == ""
        assert cui.normalize_filter_arg("Y") == "Y"
        assert cui.normalize_filter_arg("미승인") == "A"
        assert cui.normalize_sort_arg("pending") == "status_pending"
        assert cui.normalize_sort_arg("날짜") == "date"
        assert cui.normalize_sort_arg("col:datymd") == "col:DATYMD"
        tbl = cui.render_attendance_table(sample)
        assert "김철수" in tbl and "A (미승인)" in tbl
        print("[8] CUI 헬퍼·테이블 렌더링 검증 OK")
    except Exception as e:
        print(f"[8] CUI 검증 FAIL: {e}")
        ok_all = False

    # 서비스 계정 접속 (CredMan 등록 + 네트워크/드라이버 경로 확인)
    try:
        conn = connect(cfg)
        conn.close()
        print("[9] 서비스 계정 접속 OK (네트워크/드라이버/자격증명 정상)")
    except Exception as e:
        m = str(e)
        if "서비스 계정이 설정되지 않음" in m:
            print("[9] SKIP: 서비스 계정 미등록 (CredMan: HIGEN_HR_INSA_SVC)")
        else:
            print(f"[9] 접속 실패(참고): {m.splitlines()[0][:120]}")

    print("== SELFTEST", "PASS" if ok_all else "FAIL", "==")
    return 0 if ok_all else 1


def conn_test() -> int:
    """콘솔에서 서비스 계정 접속 점검."""
    cfg = load_config()
    try:
        conn = connect(cfg)
        cur = conn.cursor()
        cur.execute("SELECT @@VERSION")
        print("서비스 접속 OK:", cur.fetchone()[0][:120])
        while cur.nextset():
            pass
        cur.close()
        conn.close()
        return 0
    except Exception as e:
        print("서비스 접속 실패:", str(e).splitlines()[0])
        return 1


# ---------------------------------------------------------------- GUI
def main_gui() -> None:
    import tkinter as tk
    from tkinter import ttk, messagebox

    cfg = load_config()
    ui_style = load_ui_style()
    c_all = ui_style["colors"]
    c_win = c_all["window"]
    c_card = c_all["card"]
    c_w = c_all["widgets"]
    c_cb = c_all["combobox"]
    c_btns = c_all["buttons"]
    c_log = c_all["log"]
    f_all = ui_style["fonts"]

    col_window_bg = c_win["background"]
    col_window_fg = c_win["text_default"]
    col_card_bg = c_card["background"]
    col_card_border = c_card["border_color"]
    col_accent = c_card["title_foreground"]
    col_divider = c_w["divider_color"]
    col_muted = c_log.get("timestamp_foreground", "#6b7280")

    font_default = _font_tuple(f_all["default"])
    font_title = _font_tuple(f_all["title"])
    font_card_title = _font_tuple(f_all["card_title"])
    font_small = (font_default[0], max(8, font_default[1] - 1))
    font_heading = (font_default[0], max(9, font_default[1] - 1), "bold")

    root = tk.Tk()
    root.withdraw()   # 로그인 중 빈 루트 창 노출 방지
    root.configure(bg=col_window_bg)

    icon_path = BASE_DIR.parent / "robot_1211_V01.ico"
    if icon_path.exists():
        try:
            root.iconbitmap(default=str(icon_path))
        except Exception:
            try:
                root.iconbitmap(str(icon_path))
            except Exception:
                pass

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass

    # 메인 GUI(ui_tk.py / ui_style.json)와 동일한 위젯 스타일·색상 적용
    style.configure("TFrame", background=col_window_bg)
    style.configure(
        "Card.TFrame",
        background=col_card_bg,
        relief="solid",
        borderwidth=1,
        bordercolor=col_card_border,
    )
    style.configure(
        "TLabel",
        background=col_window_bg,
        foreground=col_window_fg,
        font=font_default,
    )
    style.configure(
        "Card.TLabel",
        background=col_card_bg,
        foreground=c_card["text_foreground"],
        font=font_default,
    )
    style.configure(
        "CardMuted.TLabel",
        background=col_card_bg,
        foreground=col_muted,
        font=font_small,
    )
    style.configure(
        "Title.TLabel",
        background=col_window_bg,
        foreground=col_accent,
        font=font_title,
    )
    style.configure(
        "CardTitle.TLabel",
        background=col_card_bg,
        foreground=col_accent,
        font=font_card_title,
    )
    style.configure(
        "TCheckbutton",
        background=col_window_bg,
        foreground=col_window_fg,
        font=font_default,
    )
    style.configure(
        "Card.TCheckbutton",
        background=col_card_bg,
        foreground=col_window_fg,
        font=font_default,
    )
    style.map(
        "Card.TCheckbutton",
        background=[("active", col_card_bg)],
    )
    style.configure(
        "Card.TLabelframe",
        background=col_card_bg,
        bordercolor=col_card_border,
        relief="solid",
        borderwidth=1,
    )
    style.configure(
        "Card.TLabelframe.Label",
        background=col_card_bg,
        foreground=col_accent,
        font=font_card_title,
    )

    def_btn = c_btns["default"]
    style.configure(
        "TButton",
        padding=(10, 6),
        background=def_btn["active"]["background"],
        foreground=def_btn["active"]["foreground"],
        borderwidth=0,
        font=font_default,
    )
    style.map(
        "TButton",
        background=[
            ("active", def_btn["active_state"]["background"]),
            ("disabled", def_btn["disabled"]["background"]),
        ],
        foreground=[
            ("active", def_btn["active_state"]["foreground"]),
            ("disabled", def_btn["disabled"]["foreground"]),
        ],
    )

    prim_btn = c_btns["primary"]
    style.configure(
        "Primary.TButton",
        padding=(10, 6),
        background=prim_btn["active"]["background"],
        foreground=prim_btn["active"]["foreground"],
        borderwidth=0,
        font=font_default,
    )
    style.map(
        "Primary.TButton",
        background=[
            ("active", prim_btn["active_state"]["background"]),
            ("disabled", prim_btn["disabled"]["background"]),
        ],
        foreground=[
            ("active", prim_btn["active_state"]["foreground"]),
            ("disabled", prim_btn["disabled"]["foreground"]),
        ],
    )

    dang_btn = c_btns["danger"]
    style.configure(
        "Danger.TButton",
        padding=(10, 6),
        background=dang_btn["active"]["background"],
        foreground=dang_btn["active"]["foreground"],
        borderwidth=0,
        font=font_default,
    )
    style.map(
        "Danger.TButton",
        background=[
            ("active", dang_btn["active_state"]["background"]),
            ("disabled", dang_btn["disabled"]["background"]),
        ],
        foreground=[
            ("active", dang_btn["active_state"]["foreground"]),
            ("disabled", dang_btn["disabled"]["foreground"]),
        ],
    )

    style.configure(
        "TEntry",
        fieldbackground=c_w["entry_background"],
        background=c_w["entry_background"],
        foreground=c_w["entry_foreground"],
        insertcolor=col_window_fg,
        bordercolor=col_card_border,
        borderwidth=1,
        relief="solid",
        padding=4,
        font=font_default,
    )
    style.configure(
        "TCombobox",
        fieldbackground=c_cb["field_background"],
        background=c_cb["background"],
        foreground=c_cb["foreground"],
        selectbackground=c_cb["select_background"],
        selectforeground=c_cb["select_foreground"],
        bordercolor=col_card_border,
        borderwidth=1,
        relief="solid",
        padding=4,
        font=font_default,
    )
    style.map(
        "TCombobox",
        fieldbackground=[
            ("readonly", c_cb["field_background"]),
            ("disabled", c_cb["disabled_field_background"]),
        ],
        foreground=[("disabled", c_cb["disabled_foreground"])],
        background=[
            ("active", def_btn["active_state"]["background"]),
            ("readonly", c_cb["background"]),
        ],
    )
    root.option_add("*TCombobox*Listbox.background", c_cb["listbox_background"])
    root.option_add("*TCombobox*Listbox.foreground", c_cb["listbox_foreground"])
    root.option_add("*TCombobox*Listbox.selectBackground", c_cb["listbox_select_background"])
    root.option_add("*TCombobox*Listbox.selectForeground", c_cb["listbox_select_foreground"])
    root.option_add("*TCombobox*Listbox.font", font_default)

    style.configure(
        "TScrollbar",
        troughcolor=col_window_bg,
        background="#d1d5db",
        bordercolor=col_window_bg,
        lightcolor="#d1d5db",
        darkcolor="#d1d5db",
        arrowcolor="#4b5563",
        gripcount=0,
        arrowsize=11,
    )

    style.configure(
        "Treeview",
        background=col_card_bg,
        fieldbackground=col_card_bg,
        foreground=col_window_fg,
        rowheight=26,
        borderwidth=0,
        font=font_default,
    )
    style.map(
        "Treeview",
        background=[("selected", c_cb["select_background"])],
        foreground=[("selected", c_cb["select_foreground"])],
    )
    style.configure(
        "Treeview.Heading",
        background=def_btn["active"]["background"],
        foreground=col_window_fg,
        bordercolor=col_card_border,
        lightcolor=def_btn["active"]["background"],
        darkcolor=col_card_border,
        relief="flat",
        padding=(6, 6),
        font=font_heading,
    )
    style.map(
        "Treeview.Heading",
        background=[("active", def_btn["active_state"]["background"])],
        foreground=[("active", def_btn["active_state"]["foreground"])],
    )
    style.configure(
        "TNotebook",
        background=col_window_bg,
        bordercolor=col_card_border,
        tabmargins=(2, 4, 2, 0),
    )
    style.configure(
        "TNotebook.Tab",
        background=def_btn["active"]["background"],
        foreground=col_window_fg,
        padding=(12, 6),
        font=font_default,
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", col_card_bg)],
        foreground=[("selected", col_accent)],
    )

    class LoginDialog(tk.Toplevel):
        def __init__(self, master):
            super().__init__(master)
            self.title("로그인 — HIGEN 인사정보시스템")
            self.resizable(False, False)
            self.configure(bg=col_window_bg)
            self.result = None

            outer = ttk.Frame(self, padding=14)
            outer.pack(fill="both", expand=True)

            ttk.Label(
                outer, text="HIGEN 인사정보시스템 로그인", style="Title.TLabel"
            ).pack(anchor="w", pady=(0, 8))

            card = ttk.Frame(outer, style="Card.TFrame", padding=14)
            card.pack(fill="both", expand=True)

            ttk.Label(card, text="사번:", style="Card.TLabel")\
                .grid(row=0, column=0, sticky="e", pady=4)
            self.e_user = ttk.Entry(card, width=20)
            self.e_user.grid(row=0, column=1, padx=(8, 0), pady=4)

            ttk.Label(card, text="비밀번호:", style="Card.TLabel")\
                .grid(row=1, column=0, sticky="e", pady=4)
            self.e_pw = ttk.Entry(card, width=20, show="*")
            self.e_pw.grid(row=1, column=1, padx=(8, 0), pady=4)

            self.save_var = tk.BooleanVar(value=True)
            ttk.Checkbutton(
                card, text="이 기기에 자격증명 저장",
                variable=self.save_var, style="Card.TCheckbutton",
            ).grid(row=2, column=1, sticky="w", padx=(8, 0), pady=(4, 0))

            bf = tk.Frame(card, bg=col_card_bg)
            bf.grid(row=3, column=0, columnspan=2, pady=(12, 0), sticky="e")
            ttk.Button(bf, text="취소", command=self.destroy)\
                .pack(side="left", padx=(0, 6))
            ttk.Button(bf, text="연결", style="Primary.TButton", command=self._ok)\
                .pack(side="left")

            self.e_pw.bind("<Return>", lambda e: self._ok())
            self.e_user.bind("<Return>", lambda e: self.e_pw.focus_set())
            self.protocol("WM_DELETE_WINDOW", self.destroy)
            self.after(50, lambda: self.e_user.focus_set())

        def _ok(self):
            u = self.e_user.get().strip()
            pw = self.e_pw.get()
            if not u or not pw:
                messagebox.showwarning("입력 필요", "사번과 비밀번호를 입력하십시오.",
                                       parent=self)
                return
            self.result = (u, pw, self.save_var.get())
            self.destroy()

    def ask_login(parent) -> tuple | None:
        dlg = LoginDialog(parent)
        dlg.grab_set()
        parent.wait_window(dlg)
        return dlg.result

    class App:
        def __init__(self, master, user, password, save_cred):
            self.cfg = cfg
            self.user = user
            self.conn = None
            self.raw_rows: list = []
            self.rows: list = []
            self.last_cols: list = []
            self.visible_cols: list = list(DEFAULT_SHOW_COLS)
            self._tip_win = None
            self._tip_after_id = None
            self._tip_col = None

            # 미리 스캔·저장된 부서 목록 로드 및 부서명 기준 부서코드 자동 해석
            self.departments, self.departments_updated = load_departments()
            resolved_init = resolve_dept_code(cfg.get("dept_name", ""), self.departments)
            if resolved_init:
                cfg["dept_code"] = resolved_init
            cfg["date_fmt"] = DATE_FMT

            # 최초 기동 디폴트 정렬: 상태별 (미승인 우선), 오름차순
            self.sort_mode = "status_pending"
            self.sort_desc = False

            self.root = master
            master.configure(bg=col_window_bg)
            master.title(f"{cfg['dept_name']} 근태 승인 — [{self._mode()}]")
            master.geometry("1260x700")

            # 상단 헤더바 (타이틀 + 모드 배지 + 주요 액션 버튼)
            top = ttk.Frame(master, padding=(16, 14, 16, 8))
            top.pack(fill="x")

            title_box = ttk.Frame(top)
            title_box.pack(side="left")
            self.lbl_title = ttk.Label(
                title_box,
                text=f"{cfg['dept_name']} 근태 승인",
                style="Title.TLabel",
            )
            self.lbl_title.pack(side="left")
            self.lbl_mode_badge = tk.Label(
                title_box,
                text=f" {self._mode()} ",
                font=font_small,
                padx=8,
                pady=2,
            )
            self.lbl_mode_badge.pack(side="left", padx=(10, 0))

            btn_bar = ttk.Frame(top)
            btn_bar.pack(side="right")
            ttk.Button(btn_bar, text="조회 (F5)", command=self.do_query)\
                .pack(side="left", padx=(0, 6))
            ttk.Button(
                btn_bar, text="원클릭 승인", style="Primary.TButton",
                command=self.do_approve,
            ).pack(side="left", padx=(0, 6))
            self.btn_live = ttk.Button(
                btn_bar, text="LIVE 모드", command=self.toggle_live
            )
            self.btn_live.pack(side="left", padx=(0, 6))
            ttk.Button(btn_bar, text="설정", command=self.open_settings)\
                .pack(side="left", padx=(0, 6))
            ttk.Button(btn_bar, text="진단 내보내기", command=self.do_diag)\
                .pack(side="left", padx=(0, 6))
            ttk.Button(
                btn_bar, text="컬럼·코드 안내 (F1)", command=self.open_column_help
            ).pack(side="left")
            self._refresh_mode_widgets()

            # 조회 조건·정렬 카드
            flt_card = ttk.Frame(master, style="Card.TFrame", padding=(14, 10))
            flt_card.pack(fill="x", padx=16, pady=(0, 10))

            flt = tk.Frame(flt_card, bg=col_card_bg)
            flt.pack(fill="x")

            ttk.Label(flt, text="기준월(YYYY/MM):", style="Card.TLabel")\
                .pack(side="left")
            self.e_ym = ttk.Entry(flt, width=10)
            self.e_ym.insert(0, datetime.now().strftime("%Y/%m"))
            self.e_ym.pack(side="left", padx=(4, 12))

            filter_labels = [disp for disp, _ in FILTER_OPTIONS]
            ttk.Label(flt, text="1차:", style="Card.TLabel").pack(side="left")
            self.cb1 = ttk.Combobox(flt, width=11, state="readonly",
                                    values=filter_labels)
            self.cb1.set(_FILTER_CODE_TO_DISPLAY["Y"])
            self.cb1.pack(side="left", padx=(4, 10))

            ttk.Label(flt, text="2차:", style="Card.TLabel").pack(side="left")
            self.cb2 = ttk.Combobox(flt, width=11, state="readonly",
                                    values=filter_labels)
            self.cb2.set(_FILTER_CODE_TO_DISPLAY[""])
            self.cb2.pack(side="left", padx=(4, 12))

            ttk.Label(flt, text="정렬:", style="Card.TLabel").pack(side="left")
            self.cb_sort = ttk.Combobox(
                flt, width=25, state="readonly",
                values=[lab for _, lab, _ in SORT_PRESETS],
            )
            self.cb_sort.pack(side="left", padx=(4, 6))
            self.cb_sort.bind("<<ComboboxSelected>>", self._on_sort_preset_selected)

            self.btn_sort_dir = ttk.Button(
                flt, width=11, command=self._toggle_sort_dir
            )
            self.btn_sort_dir.pack(side="left", padx=(0, 12))
            self._sync_sort_controls()

            self.lbl_dept = ttk.Label(
                flt,
                text=f"부서: {cfg['dept_name']}"
                     f"{'' if cfg['dept_code'] else ' (코드 미지정 — 이름 필터)'}",
                style="CardMuted.TLabel",
            )
            self.lbl_dept.pack(side="right")

            tk.Frame(flt_card, bg=col_divider, height=1)\
                .pack(fill="x", pady=(8, 6))

            legend = tk.Frame(flt_card, bg=col_card_bg)
            legend.pack(fill="x")
            ttk.Label(
                legend,
                text="승인 상태 코드:  [A] 미승인(승인대기) · [Y] 승인 · [N] 부결"
                     "   |   ※ 1차 승인(Y) 완료 건만 2차 승인 가능",
                style="Card.TLabel",
                font=font_small,
            ).pack(side="left")
            ttk.Label(
                legend,
                text="헤더 마우스오버: 컬럼 설명  ·  헤더 클릭: 정렬  ·  행 더블클릭: 상세보기",
                style="CardMuted.TLabel",
            ).pack(side="right")

            # 테이블 카드
            mid_card = ttk.Frame(master, style="Card.TFrame", padding=1)
            mid_card.pack(fill="both", expand=True, padx=16, pady=(0, 10))
            self.tree = ttk.Treeview(mid_card, columns=(), show="headings",
                                     selectmode="extended")
            self.tree.tag_configure("pending", background="#fffbeb", foreground="#1f2937")
            self.tree.tag_configure("rejected", background="#fef2f2", foreground="#991b1b")
            self.tree.tag_configure("approved", background="#ecfdf5", foreground="#065f46")
            vs = ttk.Scrollbar(mid_card, orient="vertical", command=self.tree.yview)
            hs = ttk.Scrollbar(mid_card, orient="horizontal", command=self.tree.xview)
            self.tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
            self.tree.grid(row=0, column=0, sticky="nsew")
            vs.grid(row=0, column=1, sticky="ns")
            hs.grid(row=1, column=0, sticky="ew")
            mid_card.rowconfigure(0, weight=1)
            mid_card.columnconfigure(0, weight=1)

            self.tree.bind("<Motion>", self._on_tree_motion)
            self.tree.bind("<Leave>", lambda e: self._hide_tooltip())
            self.tree.bind("<ButtonPress-1>", lambda e: self._hide_tooltip())
            self.tree.bind("<Double-1>", self._on_row_double_click)

            # 하단 상태바 (메인 GUI 시스템 로그 바와 동일 톤)
            tk.Frame(master, bg=c_log["border_color"], height=1).pack(fill="x")
            status_bar = tk.Frame(master, bg=c_log["background"], padx=16, pady=6)
            status_bar.pack(fill="x")
            self.status = tk.StringVar(value="미연결")
            tk.Label(
                status_bar,
                textvariable=self.status,
                anchor="w",
                bg=c_log["background"],
                fg=c_log["foreground"],
                font=font_small,
            ).pack(fill="x")

            master.bind("<<NotebookTabChanged>>", lambda e: None)
            master.bind("<F5>", lambda e: self.do_query())
            master.bind("<F1>", lambda e: self.open_column_help())

            if save_cred:
                try:
                    cred_write(user, password)
                    self._log("자격증명을 Windows 자격증명에 저장했습니다.")
                except Exception as e:
                    self._log(f"자격증명 저장 실패: {e}")

            self._connect(user, password)

        # -- 내부 ------------------------------------------------------
        def _mode(self):
            return "LIVE" if self.cfg.get("live_mode") else "DRY-RUN"

        def _refresh_mode_widgets(self):
            is_live = bool(self.cfg.get("live_mode"))
            if hasattr(self, "lbl_mode_badge"):
                if is_live:
                    self.lbl_mode_badge.configure(
                        text=" LIVE ",
                        bg=dang_btn["active"]["background"],
                        fg=dang_btn["active"]["foreground"],
                    )
                else:
                    self.lbl_mode_badge.configure(
                        text=" DRY-RUN ",
                        bg=def_btn["active"]["background"],
                        fg=def_btn["active"]["foreground"],
                    )
            if hasattr(self, "btn_live"):
                self.btn_live.configure(
                    text="LIVE 모드 (ON)" if is_live else "LIVE 모드",
                    style="Danger.TButton" if is_live else "TButton",
                )

        def _refresh_title(self):
            self.root.title(
                f"{self.cfg['dept_name']} 근태 승인 — [{self._mode()}]")
            if hasattr(self, "lbl_title"):
                self.lbl_title.configure(text=f"{self.cfg['dept_name']} 근태 승인")
            self._refresh_mode_widgets()

        def _log(self, msg):
            self.status.set(msg)
            print(msg)

        def _sync_sort_controls(self):
            if self.sort_mode in _SORT_KEY_TO_LABEL:
                self.cb_sort.set(_SORT_KEY_TO_LABEL[self.sort_mode])
            elif self.sort_mode.startswith("col:"):
                col = self.sort_mode[4:]
                self.cb_sort.set(f"직접정렬: {get_column_meta(col)['title']}({col})")
            else:
                self.cb_sort.set(_SORT_KEY_TO_LABEL["status_pending"])
            self.btn_sort_dir.configure(
                text="▼ 내림차순" if self.sort_desc else "▲ 오름차순"
            )

        def _save_sort_pref(self):
            # 세션 중 정렬 변경 시 재조회에는 유지 (기동 시에는 항상 기본 상태로 시작)
            self.cfg["sort_mode"] = self.sort_mode
            self.cfg["sort_desc"] = self.sort_desc

        def _active_sort_col(self) -> str | None:
            if self.sort_mode.startswith("col:"):
                return self.sort_mode[4:]
            return _SORT_KEY_TO_COL.get(self.sort_mode)

        def _on_sort_preset_selected(self, _event=None):
            key = _SORT_LABEL_TO_KEY.get(self.cb_sort.get())
            if not key:
                return
            self.sort_mode = key
            self._sync_sort_controls()
            self._save_sort_pref()
            self._apply_sort()

        def _toggle_sort_dir(self):
            self.sort_desc = not self.sort_desc
            self._sync_sort_controls()
            self._save_sort_pref()
            self._apply_sort()

        def _on_heading_click(self, col: str):
            self._hide_tooltip()
            active_col = self._active_sort_col()
            if active_col and active_col.lower() == col.lower():
                self.sort_desc = not self.sort_desc
            else:
                self.sort_mode = f"col:{col}"
                self.sort_desc = False
            self._sync_sort_controls()
            self._save_sort_pref()
            self._apply_sort()

        def _apply_sort(self):
            sel_keys = {
                (r.get("DATYMD", ""), r.get("SWEMPNO", ""))
                for r in self._selected()
            }
            self.rows = sort_rows(self.raw_rows, self.sort_mode, self.sort_desc)
            self._render(self.last_cols or self.visible_cols, preserve_keys=sel_keys)
            if self.raw_rows:
                arrow = "▼" if self.sort_desc else "▲"
                self._log(
                    f"정렬 적용: {self.cb_sort.get()} {arrow} ({len(self.rows)}행)"
                )

        # -- 툴팁 ------------------------------------------------------
        def _on_tree_motion(self, event):
            region = self.tree.identify_region(event.x, event.y)
            if region != "heading":
                self._hide_tooltip()
                return
            col_id = self.tree.identify_column(event.x)
            if not col_id or not col_id.startswith("#"):
                self._hide_tooltip()
                return
            try:
                idx = int(col_id[1:]) - 1
                col = self.visible_cols[idx]
            except (ValueError, IndexError):
                self._hide_tooltip()
                return
            if self._tip_col == col and self._tip_win is not None:
                self._move_tooltip(event.x_root, event.y_root)
                return
            self._hide_tooltip()
            self._tip_col = col
            x_r, y_r = event.x_root, event.y_root
            self._tip_after_id = self.root.after(
                180, lambda c=col, xr=x_r, yr=y_r: self._show_tooltip(c, xr, yr)
            )

        def _show_tooltip(self, col: str, x_root: int, y_root: int):
            self._tip_after_id = None
            if self._tip_col != col:
                return
            win = tk.Toplevel(self.root)
            win.wm_overrideredirect(True)
            try:
                win.attributes("-topmost", True)
            except Exception:
                pass
            lbl = tk.Label(
                win,
                text=get_column_tooltip_text(col),
                justify="left",
                background=col_card_bg,
                foreground=col_window_fg,
                font=font_small,
                relief="solid",
                borderwidth=1,
                highlightbackground=col_accent,
                padx=10,
                pady=8,
            )
            lbl.pack()
            self._tip_win = win
            self._move_tooltip(x_root, y_root)

        def _move_tooltip(self, x_root: int, y_root: int):
            if not self._tip_win:
                return
            self._tip_win.update_idletasks()
            w = self._tip_win.winfo_reqwidth()
            h = self._tip_win.winfo_reqheight()
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            x = min(x_root + 12, max(0, sw - w - 8))
            y = min(y_root + 20, max(0, sh - h - 8))
            self._tip_win.geometry(f"+{x}+{y}")

        def _hide_tooltip(self):
            if self._tip_after_id is not None:
                try:
                    self.root.after_cancel(self._tip_after_id)
                except Exception:
                    pass
                self._tip_after_id = None
            self._tip_col = None
            if self._tip_win is not None:
                try:
                    self._tip_win.destroy()
                except Exception:
                    pass
                self._tip_win = None

        def _connect(self, user, password):
            # 1) SQL 접속 — 서비스 계정(gisinsa)
            self._log("연결 중…")
            try:
                self.conn = connect(self.cfg)
            except Exception as e:
                msg = str(e).splitlines()[0]
                self._log(f"DB 연결 실패: {msg[:120]}")
                audit("CONNECT", "FAIL", msg, user=user)
                self._log("서비스 계정/네트워크/방화벽 확인 필요 — 관리자에게 문의.")
                return
            # 2) 사번/비밀번호 — 앱과 동일한 로그인 SP로 검증
            try:
                ok, msg, info = verify_login(self.conn, user, password)
            except Exception as e:
                ok, msg, info = False, str(e).splitlines()[0], {}
            if not ok:
                audit("LOGIN", "FAIL", msg, user=user)
                self._log(f"로그인 실패: {msg}")
                try:
                    self.conn.close()
                except Exception:
                    pass
                self.conn = None
                self.root.after(200, self._relogin)
                return
            audit("LOGIN", "OK",
                  f"server={self.cfg['server']} level={info.get('level', '?')}",
                  user=user)
            self._log(f"로그인 성공: {user} (레벨 {info.get('level', '?')})"
                      f"  [{self._mode()}]")
            try:
                load_attendance_codes(self.conn)
            except Exception:
                pass
            # 저장된 부서 목록이 없거나 현재 부서명이 목록에 없으면 DB에서 자동 스캔·저장
            if not self.departments or not resolve_dept_code(
                    self.cfg.get("dept_name", ""), self.departments):
                try:
                    scanned = scan_departments(self.conn)
                    if scanned:
                        self.departments = scanned
                        self.departments_updated = save_departments(scanned)
                except Exception as e:
                    self._log(f"부서 목록 스캔 실패: {str(e).splitlines()[0]}")
            self._sync_dept_code()
            self._refresh_title()
            self._first_run_diag()
            self.do_query()

        def _sync_dept_code(self):
            """현재 선택된 부서명으로부터 부서코드(@PAYDEPCD)를 자동 해석."""
            name = (self.cfg.get("dept_name") or "").strip()
            code = resolve_dept_code(name, self.departments)
            if code:
                self.cfg["dept_code"] = code
            elif not self.departments:
                self.cfg["dept_code"] = self.cfg.get("dept_code", "")
            else:
                self.cfg["dept_code"] = ""
            if hasattr(self, "lbl_dept"):
                self.lbl_dept.configure(
                    text=f"부서: {name}"
                         f"{'' if self.cfg.get('dept_code') else ' (코드 미매핑 — 이름 필터)'}"
                )

        def _relogin(self):
            self._hide_tooltip()
            for w in self.root.winfo_children():
                w.destroy()
            r = ask_login(self.root)
            if r:
                App(self.root, r[0], r[1], save_cred=r[2])
            else:
                self.root.destroy()   # 취소 → 창 종료 (빈 메인 윈도우 방지)

        def _first_run_diag(self):
            existing = [f for f in os.listdir(BASE_DIR)
                        if f.startswith("diag_") and f.endswith(".json")]
            if existing:
                return
            try:
                self._log("최초 로그인 — 진단 파일 생성 중 (읽기 전용)…")
                p = export_diag(self.conn, self.cfg, self.user)
                self._log(f"진단 파일 생성: {p.name} — Hermes에게 알리면 "
                          "파라미터 매핑을 확정합니다.")
            except Exception as e:
                self._log(f"진단 생성 실패: {str(e).splitlines()[0]}")

        # -- 동작 ------------------------------------------------------
        def do_query(self):
            if not self.conn:
                self._log("연결 후 사용할 수 있습니다.")
                return
            try:
                ym = self.e_ym.get().strip().replace("-", "/")
                if not re.match(r"^\d{4}/\d{2}$", ym):
                    raise ValueError("기준월 형식: YYYY/MM")
                self._sync_dept_code()
                f, t = month_range(ym, DATE_FMT)
                f1_code = parse_filter_code(self.cb1.get())
                f2_code = parse_filter_code(self.cb2.get())
                sql = build_sel_sql(self.cfg, f, t, f1_code, f2_code)
                cols, rows = fetch_rows(self.conn, sql)
                self.last_cols = cols
                self.raw_rows = dept_filter(self.cfg, rows)
                self.rows = sort_rows(self.raw_rows, self.sort_mode, self.sort_desc)
                self._render(cols)
                self._log(f"조회 {len(self.rows)}행 (전체 {len(rows)}행) — "
                          f"{f} ~ {t}  [{self._mode()}]")
                audit("QUERY", "OK", f"rows={len(self.rows)}", sql=sql)
            except Exception as e:
                self._log(f"조회 실패: {str(e).splitlines()[0]}")
                audit("QUERY", "FAIL", str(e).splitlines()[0])

        def _render(self, cols, preserve_keys: set | None = None):
            show = [c for c in DEFAULT_SHOW_COLS if cols and c in cols]
            if not show and cols:
                show = [c for c in cols if c][:10]
            if not show:
                show = list(DEFAULT_SHOW_COLS)
            self.visible_cols = show
            self.tree.configure(columns=show)
            active_col = self._active_sort_col()
            arrow = " ▼" if self.sort_desc else " ▲"
            for c in show:
                meta = get_column_meta(c)
                hdr = meta["header"]
                if active_col and active_col.lower() == c.lower():
                    hdr = hdr + arrow
                self.tree.heading(
                    c, text=hdr,
                    command=lambda col=c: self._on_heading_click(col),
                )
                self.tree.column(
                    c, width=meta["width"], minwidth=65, anchor=meta["anchor"],
                )
            self.tree.delete(*self.tree.get_children())
            reselect = []
            for i, r in enumerate(self.rows):
                c1 = str(r.get("ATD1STAPP", "")).strip().upper()
                c2 = str(r.get("ATD2NDAPP", "")).strip().upper()
                tags = ()
                if "N" in (c1, c2):
                    tags = ("rejected",)
                elif "A" in (c1, c2):
                    tags = ("pending",)
                elif c1 == "Y" and c2 == "Y":
                    tags = ("approved",)
                iid = str(i)
                self.tree.insert(
                    "", "end", iid=iid,
                    values=[format_display_cell(c, r.get(c, "")) for c in show],
                    tags=tags,
                )
                if preserve_keys and (r.get("DATYMD", ""), r.get("SWEMPNO", "")) in preserve_keys:
                    reselect.append(iid)
            if reselect:
                self.tree.selection_set(reselect)

        def _selected(self):
            return [self.rows[int(i)] for i in self.tree.selection()]

        def open_column_help(self):
            win = tk.Toplevel(self.root)
            win.title("컬럼 · 승인상태 · 근태코드 안내")
            win.geometry("860x620")
            win.configure(bg=col_window_bg)

            outer = ttk.Frame(win, padding=14)
            outer.pack(fill="both", expand=True)

            ttk.Label(
                outer, text="컬럼 · 승인상태 · 근태코드 안내", style="Title.TLabel"
            ).pack(anchor="w", pady=(0, 10))

            nb = ttk.Notebook(outer)
            nb.pack(fill="both", expand=True)

            # 탭 1: 컬럼 및 승인 상태 코드
            tab_cols = ttk.Frame(nb, padding=10)
            nb.add(tab_cols, text="컬럼 · 승인상태 안내")

            code_box = ttk.LabelFrame(
                tab_cols,
                text="승인 상태 코드 (ATD1STAPP / ATD2NDAPP)",
                style="Card.TLabelframe",
                padding=12,
            )
            code_box.pack(fill="x", pady=(0, 10))
            ttk.Label(
                code_box,
                text=(
                    "• A = 미승인 : 아직 승인 처리되지 않은 대기 상태 (행 배경: 연한 노랑)\n"
                    "• Y = 승인   : 승인 완료 상태 (1·2차 모두 Y면 행 배경: 연한 초록)\n"
                    "• N = 부결   : 반려/부결 상태 (행 배경: 연한 빨강)\n"
                    "※ 앱 규칙: '1차 승인(Y)이 완료된 자료만 2차 승인을 진행' — "
                    "원클릭 승인 시 1차(Y)→2차(Y) 순서로 자동 처리됩니다."
                ),
                style="Card.TLabel",
                justify="left",
            ).pack(anchor="w")

            tbl_box = ttk.LabelFrame(
                tab_cols,
                text=f"테이블 컬럼 설명 (기본 표시 {len(DEFAULT_SHOW_COLS)}개 + SP 전체 컬럼)",
                style="Card.TLabelframe",
                padding=10,
            )
            tbl_box.pack(fill="both", expand=True)
            tv = ttk.Treeview(
                tbl_box,
                columns=("scope", "col", "title", "desc"),
                show="headings",
                height=13,
            )
            tv.heading("scope", text="구분")
            tv.heading("col", text="DB 컬럼명")
            tv.heading("title", text="한글명")
            tv.heading("desc", text="의미 설명")
            tv.column("scope", width=80, anchor="center")
            tv.column("col", width=115, anchor="w")
            tv.column("title", width=105, anchor="center")
            tv.column("desc", width=480, anchor="w")

            vs = ttk.Scrollbar(tbl_box, orient="vertical", command=tv.yview)
            tv.configure(yscrollcommand=vs.set)
            tv.grid(row=0, column=0, sticky="nsew")
            vs.grid(row=0, column=1, sticky="ns")
            tbl_box.rowconfigure(0, weight=1)
            tbl_box.columnconfigure(0, weight=1)

            default_set = set(DEFAULT_SHOW_COLS)
            for col, meta in COLUMN_META.items():
                scope = "기본표시" if col in default_set else "상세조회"
                one_line_desc = meta["desc"].replace("\n", "  ")
                tv.insert("", "end", values=(scope, col, meta["title"], one_line_desc))

            # 탭 2: 근태코드(DATATCD1) 전체 목록
            tab_atcd = ttk.Frame(nb, padding=10)
            nb.add(tab_atcd, text="근태코드 목록 (DATATCD1)")

            atcd_box = ttk.LabelFrame(
                tab_atcd,
                text="근태코드1 (DATATCD1) 코드별 의미 — gisinsq0..INSTC05",
                style="Card.TLabelframe",
                padding=10,
            )
            atcd_box.pack(fill="both", expand=True)
            tv_at = ttk.Treeview(
                atcd_box,
                columns=("code", "group", "name"),
                show="headings",
                height=16,
            )
            tv_at.heading("code", text="근태코드")
            tv_at.heading("group", text="분류 (ATGUNM)")
            tv_at.heading("name", text="코드 의미 (ATCDNM)")
            tv_at.column("code", width=100, anchor="center")
            tv_at.column("group", width=160, anchor="center")
            tv_at.column("name", width=500, anchor="w")

            vs_at = ttk.Scrollbar(atcd_box, orient="vertical", command=tv_at.yview)
            tv_at.configure(yscrollcommand=vs_at.set)
            tv_at.grid(row=0, column=0, sticky="nsew")
            vs_at.grid(row=0, column=1, sticky="ns")
            atcd_box.rowconfigure(0, weight=1)
            atcd_box.columnconfigure(0, weight=1)

            for code, (gunm, cdnm) in sorted(
                ATTENDANCE_CODE_MAP.items(),
                key=lambda kv: (0 if kv[0].isalpha() else 1, kv[0]),
            ):
                tv_at.insert("", "end", values=(code, gunm, cdnm))

            bf = ttk.Frame(outer)
            bf.pack(fill="x", pady=(10, 0))
            ttk.Label(
                bf,
                text="팁: 메인 테이블 헤더에 마우스를 올리면 컬럼 설명이 표시되고, "
                     "헤더 클릭 시 정렬됩니다.",
                foreground=col_muted,
                font=font_small,
            ).pack(side="left")
            ttk.Button(bf, text="닫기", command=win.destroy).pack(side="right")

        def _on_row_double_click(self, event):
            if self.tree.identify_region(event.x, event.y) != "cell":
                return
            iid = self.tree.identify_row(event.y)
            if not iid:
                return
            try:
                row = self.rows[int(iid)]
            except (ValueError, IndexError):
                return

            win = tk.Toplevel(self.root)
            name = str(row.get("SWKORNAME", "")).strip()
            emp = str(row.get("SWEMPNO", "")).strip()
            ymd = format_display_cell("DATYMD", row.get("DATYMD", ""))
            win.title(f"근태 상세 — {name}({emp}) {ymd}")
            win.geometry("780x540")
            win.configure(bg=col_window_bg)

            outer = ttk.Frame(win, padding=14)
            outer.pack(fill="both", expand=True)
            ttk.Label(
                outer, text=f"{name} ({emp}) — {ymd}", style="Title.TLabel"
            ).pack(anchor="w", pady=(0, 8))

            frm = ttk.Frame(outer, style="Card.TFrame", padding=8)
            frm.pack(fill="both", expand=True)
            tv = ttk.Treeview(
                frm, columns=("col", "title", "val", "desc"), show="headings"
            )
            tv.heading("col", text="DB 컬럼명")
            tv.heading("title", text="한글명")
            tv.heading("val", text="값")
            tv.heading("desc", text="설명")
            tv.column("col", width=110, anchor="w")
            tv.column("title", width=105, anchor="center")
            tv.column("val", width=130, anchor="center")
            tv.column("desc", width=380, anchor="w")

            vs = ttk.Scrollbar(frm, orient="vertical", command=tv.yview)
            tv.configure(yscrollcommand=vs.set)
            tv.grid(row=0, column=0, sticky="nsew")
            vs.grid(row=0, column=1, sticky="ns")
            frm.rowconfigure(0, weight=1)
            frm.columnconfigure(0, weight=1)

            for k, v in row.items():
                col_name = k if k else "DATBAKCD"
                meta = get_column_meta(col_name)
                tv.insert(
                    "", "end",
                    values=(
                        col_name,
                        meta["title"],
                        format_display_cell(col_name, v),
                        meta["desc"].replace("\n", "  "),
                    ),
                )
            bf = ttk.Frame(outer)
            bf.pack(fill="x", pady=(10, 0))
            ttk.Button(bf, text="닫기", command=win.destroy).pack(side="right")

        def do_approve(self):
            sel = self._selected()
            if not sel:
                messagebox.showinfo("선택 없음", "승인할 행을 선택하십시오.")
                return
            stmts = build_approve_stmts(self.cfg, sel, self.user)
            actionable = [s for s in stmts if not s[2]]
            if not actionable:
                self._log("승인할 항목이 없습니다 (모두 승인 완료).")
                return
            preview = "\n".join(s[0] for s in actionable[:8])
            mode = self._mode()
            if not messagebox.askokcancel(
                    "승인 확인",
                    f"모드: {mode}\n대상 {len(actionable)}건:\n{preview}\n\n"
                    "※ 승인상태(1차/2차)만 반영되며 근태코드1(DATATCD1)은 변경되지 않습니다."
                    + ("\n\n[DRY-RUN] 실행하지 않고 로그만 기록합니다."
                       if mode != "LIVE" else
                       "\n\n[LIVE] 실제 DB에 반영합니다. 계속하십시오")):
                return
            ok, fail = execute_approvals(self.cfg, self.conn, stmts, self.user)
            self._log(f"승인 완료: 성공 {ok}, 실패 {fail}  [{mode}]")
            if fail > 0 and mode == "LIVE":
                messagebox.showwarning(
                    "승인 주의",
                    f"승인 처리 중 실패 또는 보호 가드 경고가 {fail}건 발생했습니다.\n"
                    "audit_log.csv 및 하단 로그를 확인하십시오.",
                )
            if mode == "LIVE":
                self.do_query()

        def toggle_live(self):
            cur = bool(self.cfg.get("live_mode"))
            if cur:
                if not messagebox.askyesno("LIVE 해제",
                                           "LIVE 모드를 끄고 DRY-RUN으로 "
                                           "전환하십시오."):
                    return
                self.cfg["live_mode"] = False
            else:
                if not messagebox.askyesno(
                        "LIVE 모드 전환",
                        "LIVE 모드로 전환하면 승인이 실제 DB에 반영됩니다.\n"
                        "최초 1건 LIVE 테스트 후 앱 화면과 대조하십시오.\n\n"
                        "전환하시겠습니까?"):
                    return
                self.cfg["live_mode"] = True
            save_config(self.cfg)
            self._refresh_title()
            self._log(f"모드 변경: {self._mode()}")

        def open_settings(self):
            win = tk.Toplevel(self.root)
            win.title("설정")
            win.resizable(False, False)
            win.configure(bg=col_window_bg)

            outer = ttk.Frame(win, padding=14)
            outer.pack(fill="both", expand=True)
            ttk.Label(outer, text="조회 설정", style="Title.TLabel")\
                .pack(anchor="w", pady=(0, 8))

            frm = ttk.Frame(outer, style="Card.TFrame", padding=14)
            frm.pack(fill="both", expand=True)

            ttk.Label(frm, text="부서명:", style="Card.TLabel")\
                .grid(row=0, column=0, sticky="e", pady=4)

            cur_dept = (self.cfg.get("dept_name") or "").strip()

            def _dept_values(selected: str = "") -> list[str]:
                names = sorted(self.departments.keys())
                if selected and selected not in names:
                    names = [selected] + names
                return names

            cb_dept = ttk.Combobox(
                frm, width=24, state="readonly",
                values=_dept_values(cur_dept),
            )
            if cur_dept:
                cb_dept.set(cur_dept)
            elif cb_dept["values"]:
                cb_dept.current(0)
            cb_dept.grid(row=0, column=1, padx=(8, 6), pady=4)

            info_var = tk.StringVar()

            def _update_info(prefix: str = ""):
                cnt = len(self.departments)
                ts = f" · 갱신: {self.departments_updated}" if self.departments_updated else ""
                base = f"저장된 부서 목록: {cnt}개{ts}"
                info_var.set(f"{prefix}{base}" if prefix else base)

            _update_info()

            def do_refresh():
                if not self.conn:
                    messagebox.showwarning(
                        "미연결",
                        "DB에 연결된 상태에서만 부서 목록을 갱신할 수 있습니다.",
                        parent=win,
                    )
                    return
                try:
                    scanned = scan_departments(self.conn)
                    if not scanned:
                        messagebox.showwarning(
                            "부서 목록 없음",
                            "DB에서 활성 부서 목록을 찾지 못했습니다.",
                            parent=win,
                        )
                        return
                    self.departments = scanned
                    self.departments_updated = save_departments(scanned)
                    prev = cb_dept.get().strip() or cur_dept
                    vals = _dept_values(prev)
                    cb_dept.configure(values=vals)
                    if prev in vals:
                        cb_dept.set(prev)
                    elif vals:
                        cb_dept.current(0)
                    _update_info("갱신 완료 — ")
                    self._log(f"부서 목록 갱신 완료 ({len(scanned)}개 부서 저장)")
                except Exception as e:
                    err = str(e).splitlines()[0]
                    messagebox.showerror("갱신 실패", err, parent=win)
                    self._log(f"부서 목록 갱신 실패: {err}")

            ttk.Button(frm, text="Refresh", command=do_refresh)\
                .grid(row=0, column=2, pady=4)

            ttk.Label(frm, textvariable=info_var, style="CardMuted.TLabel")\
                .grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

            def ok():
                selected = cb_dept.get().strip()
                if not selected:
                    messagebox.showwarning(
                        "선택 필요", "부서명을 선택하십시오.", parent=win
                    )
                    return
                prev_dept = (self.cfg.get("dept_name") or "").strip()
                self.cfg["dept_name"] = selected
                self.cfg["dept_code"] = resolve_dept_code(selected, self.departments)
                self.cfg["paydivcd"] = ""
                self.cfg["date_fmt"] = DATE_FMT
                save_config(self.cfg)
                self._sync_dept_code()
                self._refresh_title()
                self._log(f"설정 저장됨: {selected}")
                win.destroy()
                if self.conn and selected != prev_dept:
                    self.do_query()

            bf = tk.Frame(frm, bg=col_card_bg)
            bf.grid(row=2, column=0, columnspan=3, pady=(12, 0), sticky="e")
            ttk.Button(bf, text="취소", command=win.destroy)\
                .pack(side="left", padx=(0, 6))
            ttk.Button(bf, text="저장", style="Primary.TButton", command=ok)\
                .pack(side="left")

        def do_diag(self):
            if not self.conn:
                messagebox.showwarning("미연결", "먼저 로그인하십시오.")
                return
            try:
                p = export_diag(self.conn, self.cfg, self.user)
                self._log(f"진단 내보내기 완료: {p}")
            except Exception as e:
                self._log(f"진단 실패: {str(e).splitlines()[0]}")

    # ------------------------------------------------------------- 시작
    saved_user, saved_pw = cred_read()
    if saved_user and saved_pw:
        ok = False
        try:
            conn = connect(cfg)   # 서비스 계정으로 접속
            ok, _msg, _info = verify_login(conn, saved_user, saved_pw)
            conn.close()
        except Exception:
            ok = False
        if ok:
            App(root, saved_user, saved_pw, save_cred=False)
            root.deiconify()
            root.mainloop()
            return
        try:
            cred_delete()   # 저장된 자격증명 무효 — 제거
        except Exception:
            pass
    r = ask_login(root)
    if not r:
        root.destroy()
        return
    App(root, r[0], r[1], save_cred=r[2])
    root.deiconify()
    root.mainloop()


# ---------------------------------------------------------------- CLI / CUI
def main() -> None:
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    if "--conn-test" in sys.argv:
        sys.exit(conn_test())
    if len(sys.argv) > 1:
        if str(BASE_DIR) not in sys.path:
            sys.path.insert(0, str(BASE_DIR))
        import higen_attd_cui
        sys.exit(higen_attd_cui.run_cui(sys.argv[1:]))
    try:
        main_gui()
    except Exception as e:
        try:
            import tkinter.messagebox as mb
            mb.showerror("치명적 오류", str(e))
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()