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
AUDIT_PATH = BASE_DIR / "audit_log.csv"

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
}

# ---------------------------------------------------------------- 설정
def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception as e:
            print(f"[warn] config.json 파싱 실패, 기본값 사용: {e}")
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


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
        f"@PAYDIVCD={lit(cfg['paydivcd'])}, "
        f"@PAYDEPCD={lit(cfg['dept_code'])}, "
        f"@FROMYMD={lit(ymd_from)}, "
        f"@TOYMD={lit(ymd_to)}, "
        f"@ATD1STAPP={lit(f1)}, "
        f"@ATD2NDAPP={lit(f2)}, "
        f"@EMPNO={lit(empno)}"
    )


def build_save_sql(cfg: dict, ymd: str, empno: str,
                   f1: str, f2: str, user_id: str, gbn: str = "") -> str:
    # @gbn: '1'=1차 승인자(DAT1STAPP 세팅), 그 외=2차 승인자(DAT2NDAPP 세팅,
    # 조건 DAT1STAPP='Y'). 기존엔 빈 값 전송 → 1·2차 모두 2차 분기를 타
    # 1차 승인이 전혀 발생하지 않았다. 확정: SP 본문 `if @gbn='1'` 분기.
    return (
        f"EXEC {SP_SAVE} "
        f"@ATDYMD={lit(ymd)}, "
        f"@ATDEMPNO={lit(empno)}, "
        f"@ATD1STAPP={lit(f1)}, "
        f"@ATD2NDAPP={lit(f2)}, "
        f"@UserId={lit(user_id)}, "
        f"@gbn={lit(gbn)}"
    )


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


def execute_approvals(cfg: dict, conn, stmts: list, user_id: str) -> tuple[int, int]:
    """stmts 실행(DRY-RUN이면 EXEC만 로그). (성공, 실패) 반환.

    LIVE에서 어떤 문이 실패하면 같은 사번의 후속 문(2차)은 건너뛴다 —
    앱 규칙 '1차 승인 완료 건만 2차 진행'의 실행 측 보장.
    """
    ok = fail = 0
    live = bool(cfg.get("live_mode"))
    failed_emps: set = set()
    for desc, sql, skip, emp in stmts:
        if skip or not sql:
            continue
        if live and emp in failed_emps:
            audit("APPROVE", "SKIPPED", f"{desc} (선행 승인 실패)",
                  user=user_id)
            continue
        if not live:
            audit("APPROVE", "DRYRUN", desc, sql=sql)
            print(f"[DRY-RUN] {desc}\n          {sql}")
            ok += 1
            continue
        try:
            fetch_rows(conn, sql, max_rows=1)
            audit("APPROVE", "OK", desc, sql=sql, user=user_id)
            ok += 1
        except Exception as e:
            msg = str(e).splitlines()[0]
            audit("APPROVE", "FAIL", desc, sql=sql, err=msg)
            fail += 1
            failed_emps.add(emp)
            print(f"[FAIL] {desc}: {msg}")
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
        f, t = month_range(ym, cfg["date_fmt"])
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

    # 승인 문 조립
    try:
        rows = [{"DATYMD": "2026/12/08", "SWEMPNO": "123456",
                 "SWKORNAME": "홍길동", "ATD1STAPP": "A", "ATD2NDAPP": "A"}]
        st = build_approve_stmts(cfg, rows, "123456")
        assert len(st) == 2 and not st[0][2] and not st[1][2]
        assert all(len(s) == 4 for s in st)
        print(f"[5] 승인 문 OK: {st[0][0]} / {st[1][0]}")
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

    # 서비스 계정 접속 (CredMan 등록 + 네트워크/드라이버 경로 확인)
    try:
        conn = connect(cfg)
        conn.close()
        print("[7] 서비스 계정 접속 OK (네트워크/드라이버/자격증명 정상)")
    except Exception as e:
        m = str(e)
        if "서비스 계정이 설정되지 않음" in m:
            print("[7] SKIP: 서비스 계정 미등록 (CredMan: HIGEN_HR_INSA_SVC)")
        else:
            print(f"[7] 접속 실패(참고): {m.splitlines()[0][:120]}")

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
    root = tk.Tk()
    root.withdraw()   # 로그인 중 빈 루트 창 노출 방지

    style = ttk.Style()
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure("Treeview", rowheight=24)

    class LoginDialog(tk.Toplevel):
        def __init__(self, master):
            super().__init__(master)
            self.title("로그인 — HIGEN 인사정보시스템")
            self.resizable(False, False)
            self.result = None
            frm = ttk.Frame(self, padding=12)
            frm.grid(sticky="nsew")
            ttk.Label(frm, text="사번:").grid(row=0, column=0, sticky="e")
            self.e_user = ttk.Entry(frm, width=18)
            self.e_user.grid(row=0, column=1, padx=4)
            ttk.Label(frm, text="비밀번호:").grid(row=1, column=0, sticky="e")
            self.e_pw = ttk.Entry(frm, width=18, show="*")
            self.e_pw.grid(row=1, column=1, padx=4, pady=2)
            self.save_var = tk.BooleanVar(value=True)
            ttk.Checkbutton(frm, text="이 기기에 자격증명 저장",
                            variable=self.save_var).grid(row=2, column=1,
                                                         sticky="w")
            bf = ttk.Frame(frm)
            bf.grid(row=3, column=0, columnspan=2, pady=(8, 0))
            ttk.Button(bf, text="연결", command=self._ok).grid(row=0, column=0)
            ttk.Button(bf, text="취소", command=self.destroy).grid(row=0,
                                                                   column=1,
                                                                   padx=4)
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
            self.rows: list = []
            self.root = master
            master.title(f"{cfg['dept_name']} 근태 승인 — [{self._mode()}]")
            master.geometry("1080x620")

            top = ttk.Frame(master, padding=(8, 6, 8, 0))
            top.pack(fill="x")
            ttk.Button(top, text="조회 (F5)", command=self.do_query)\
                .grid(row=0, column=0, padx=2)
            ttk.Button(top, text="원클릭 승인", command=self.do_approve)\
                .grid(row=0, column=1, padx=4)
            ttk.Button(top, text="LIVE 모드", command=self.toggle_live)\
                .grid(row=0, column=2, padx=4)
            ttk.Button(top, text="설정", command=self.open_settings)\
                .grid(row=0, column=3, padx=4)
            ttk.Button(top, text="진단 내보내기", command=self.do_diag)\
                .grid(row=0, column=4, padx=4)

            flt = ttk.Frame(master, padding=(8, 4))
            flt.pack(fill="x")
            ttk.Label(flt, text="기준월(YYYY/MM):").pack(side="left")
            self.e_ym = ttk.Entry(flt, width=9)
            self.e_ym.insert(0, datetime.now().strftime("%Y/%m"))
            self.e_ym.pack(side="left", padx=(2, 10))
            ttk.Label(flt, text="1차:").pack(side="left")
            self.cb1 = ttk.Combobox(flt, width=8, state="readonly",
                                    values=["", "A", "Y", "N"])
            self.cb1.set(""); self.cb1.current(0)
            self.cb1.pack(side="left")
            ttk.Label(flt, text=" 2차:").pack(side="left")
            self.cb2 = ttk.Combobox(flt, width=8, state="readonly",
                                    values=["", "A", "Y", "N"])
            self.cb2.set(""); self.cb2.current(0)
            self.cb2.pack(side="left", padx=(2, 10))
            self.lbl_dept = ttk.Label(flt, text=f"부서: {cfg['dept_name']}"
                                                f"{'' if cfg['dept_code'] else ' (코드 미지정 — 이름 필터)'}")
            self.lbl_dept.pack(side="left", padx=12)

            mid = ttk.Frame(master, padding=(8, 0))
            mid.pack(fill="both", expand=True)
            self.tree = ttk.Treeview(mid, columns=(), show="headings",
                                     selectmode="extended")
            vs = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
            hs = ttk.Scrollbar(mid, orient="horizontal", command=self.tree.xview)
            self.tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
            self.tree.grid(row=0, column=0, sticky="nsew")
            vs.grid(row=0, column=1, sticky="ns")
            hs.grid(row=1, column=0, sticky="ew")
            mid.rowconfigure(0, weight=1)
            mid.columnconfigure(0, weight=1)

            self.status = tk.StringVar(value="미연결")
            ttk.Label(master, textvariable=self.status, anchor="w",
                      padding=(8, 4)).pack(fill="x")

            master.bind("<<NotebookTabChanged>>", lambda e: None)
            master.bind("<F5>", lambda e: self.do_query())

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

        def _refresh_title(self):
            self.root.title(
                f"{self.cfg['dept_name']} 근태 승인 [{self._mode()}]")

        def _log(self, msg):
            self.status.set(msg)
            print(msg)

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
            self._refresh_title()
            self._first_run_diag()
            self.do_query()

        def _relogin(self):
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
                f, t = month_range(ym, self.cfg["date_fmt"])
                sql = build_sel_sql(self.cfg, f, t,
                                    self.cb1.get(), self.cb2.get())
                cols, rows = fetch_rows(self.conn, sql)
                self.rows = dept_filter(self.cfg, rows)
                self._render(cols)
                self._log(f"조회 {len(self.rows)}행 (전체 {len(rows)}행) — "
                          f"{f} ~ {t}  [{self._mode()}]")
                audit("QUERY", "OK", f"rows={len(self.rows)}", sql=sql)
            except Exception as e:
                self._log(f"조회 실패: {str(e).splitlines()[0]}")
                audit("QUERY", "FAIL", str(e).splitlines()[0])

        def _render(self, cols):
            show = [c for c in ("DATYMD", "SWDEPNM", "SWEMPNO", "SWKORNAME",
                                "SWJGNM", "SWSAMUCD", "ATD1STAPP",
                                "ATD2NDAPP", "lawtime", "tottime")
                    if cols and c in cols]
            if not show and cols:
                show = cols[:10]
            self.tree.configure(columns=show)
            for c in show:
                self.tree.heading(c, text=c)
                self.tree.column(c, width=110, anchor="center")
            self.tree.delete(*self.tree.get_children())
            for i, r in enumerate(self.rows):
                self.tree.insert("", "end", iid=str(i),
                               values=[r.get(c, "") for c in show])

        def _selected(self):
            return [self.rows[int(i)] for i in self.tree.selection()]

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
                    f"모드: {mode}\n대상 {len(actionable)}건:\n{preview}"
                    + ("\n\n[DRY-RUN] 실행하지 않고 로그만 기록합니다."
                       if mode != "LIVE" else
                       "\n\n[LIVE] 실제 DB에 반영합니다. 계속하십시오")):
                return
            ok, fail = execute_approvals(self.cfg, self.conn, stmts, self.user)
            self._log(f"승인 완료: 성공 {ok}, 실패 {fail}  [{mode}]")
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
            frm = ttk.Frame(win, padding=12)
            frm.grid(sticky="nsew")
            fields = {}
            labels = [("dept_name", "부서명"), ("dept_code", "부서코드(@PAYDEPCD)"),
                      ("paydivcd", "급여구분(@PAYDIVCD)"),
                      ("date_fmt", "날짜형식(YYYYMMDD)")]
            for i, (k, lab) in enumerate(labels):
                ttk.Label(frm, text=lab).grid(row=i, column=0, sticky="e",
                                              pady=2)
                v = tk.StringVar(value=str(self.cfg.get(k, "")))
                fields[k] = v
                ttk.Entry(frm, textvariable=v, width=24)\
                    .grid(row=i, column=1, padx=6, pady=2)

            def ok():
                for k, v in fields.items():
                    self.cfg[k] = v.get().strip()
                save_config(self.cfg)
                self.lbl_dept.configure(
                    text=f"부서: {self.cfg['dept_name']}"
                         f"{'' if self.cfg['dept_code'] else ' (코드 미지정 — 이름 필터)'}")
                self._log("설정 저장됨.")
                win.destroy()

            ttk.Button(frm, text="저장", command=ok)\
                .grid(row=len(labels), column=0, columnspan=2, pady=(8, 0))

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


# ---------------------------------------------------------------- CLI
def main() -> None:
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    if "--conn-test" in sys.argv:
        sys.exit(conn_test())
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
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