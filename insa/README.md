# insa — HIGEN 인사정보시스템 근태 원클릭 승인 도구

하이젠알앤엠 인사정보프로그램(`C:\higenhr\lgoinsa.exe`)의
**근태 > 부서별근태관리 > 부서별근태승인** 작업을 간소화하는 도구다.
매일 팀원 근태를 1차/2차 승인할 때 앱 화면 click 노가다를 없앤다.

## 왜 DB 직접 연동인가

- `lgoinsa.exe`는 PowerBuilder 5.0 레거시 클라이언트로, **UIA/Win32 자동화가 전혀
  작동하지 않는다.** 창 트리 자체가 프레임 + MDIClient 페인 1개뿐이며 모든
  컨트롤(그리드·메뉴·버튼)을 커스텀 드로잉한다 (UIA 프로브로 실측 확인).
- 대신 앱이 호출하는 **동일한 SQL Server 저장 프로시저**를 직접 재호출한다.
  승인 로직(검증·이력)은 SP 안에 있으므로 앱과 동일한 결과가 나온다.
- GUI 자동화(좌표 클릭)는 파손 위험이 커서 배제.

## 아키텍처

| 항목 | 내용 |
|---|---|
| 서버 | SQL Server `10.124.1.13:1433` (앱과 동일) |
| 드라이버 | 레거시 `DRIVER={SQL Server}` 필수 (구형 인스턴스는 신형 드라이버/TLS 거부) |
| 조회 | `gisinsq0..sp_g020_ap_01_sel` @PAYDIVCD, @PAYDEPCD, @FROMYMD, @TOYMD, @ATD1STAPP, @ATD2NDAPP, @EMPNO |
| 승인 | `gisinsq0..sp_g020_ap_01_save` @ATDYMD, @ATDEMPNO, @ATD1STAPP, @ATD2NDAPP, @UserId, @gbn |
| 승인 메일 | `gisinsq0..sp_g020_ap_01_mail` @dept_cd, @emp_no, @app_level, @app_gubun, @fr_dt, @to_dt |
| 인증 | SQL 인증(사번/비밀번호). Windows 통합인증은 미지원(18456 확인) |
| 자격증명 | 로그인 대화에서 직접 입력 → **Windows 자격증명 관리자(CredMan)** 에만 저장. 파일·로그·git에 절대 남기지 않음 |
| 감사 | `audit_log.csv`에 모든 조회/승인 시점 기록 |

승인 상태 값: `A`=미승인, `Y`=승인, `N`=부결.
앱 규칙: **"1차 승인이 완료된 자료만 2차 승인을 진행"** — 도구는 이 규칙을
보존하며 1차→2차를 자동 연쇄한다(선택 행별 2회 save 호출).

## 실행

```
run_higen_attd.bat        # 더블클릭 런처
```

수동 실행:

```
.venv\Scripts\pythonw.exe higen_attd.py          # GUI
.venv\Scripts\python.exe -B higen_attd.py --selftest   # 자체 점검 (무위험)
.venv\Scripts\python.exe higen_attd.py --conn-test     # 연결 점검
```

venv 재생성 (필요 시):

```
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe pyodbc
```

## 최초 1회

1. 런처 실행 → 사번/비밀번호 입력, "자격증명 저장" 체크 후 연결.
   - 비밀번호는 이 PC의 자격증명 관리자에만 저장된다.
   - 비밀번호 만료(레거시 HR 특성)로 로그인 실패 시 저장분 자동 삭제 후
     재입력 대화상자가 뜬다.
2. 최초 로그인하면 `diag_*.json` (읽기 전용 진단 파일)이 자동 생성된다.
   → 이 파일을 Hermes에게 알리면 SP 원문으로 파라미터 매핑을 확정해 준다.

## 일상 사용

1. **조회(F5)** — 기준월(기본: 현재 월) + 부서(기구1팀) 필터로 대기 근태 조회.
2. 승인할 행 선택(다중 가능) → **원클릭 승인** → 확인 대화상자.
3. 기본은 **DRY-RUN**: 실행될 SQL만 로그에 표시하고 DB에는 쓰지 않는다.
4. 실제 반영은 **LIVE 모드** 전환 후 (툴바 LIVE 버튼, 2단계 확인).
5. LIVE 승인 후 자동으로 재조회되어 상태가 갱신된다.

## 안전 수칙 (반드시 준수)

1. 처음 1주는 DRY-RUN으로 조회 결과만 앱 화면과 대조한다.
2. LIVE 전환 후에도 **최초 1건만** 승인 → 원본 앱 화면에서 상태 확인 →
   그 다음부터 전체 사용.
3. 모든 시도는 `audit_log.csv`에 남는다 (문제 추적).
4. 비밀번호 만료로 재입력 요구받으면 만료 정책에 따른 것.

## 파라미터 매핑 상태

| 항목 | 상태 | 비고 |
|---|---|---|
| 조회/승인 SP 이름·파라미터 목록 | 확정 | PBD(`lgoins50.pbd`) 역분석 |
| 조회 결과 컬럼 | 확정 | PBD datawindow 컬럼 정의에서 확인 |
| 행 단위 승인 루프(연월일·사번·플래그) | 확정 | 승인 루프 변수 분석 |
| 날짜 형식 | **확정** | `YYYYMMDD` — SP 파라미터 `@FROMYMD/@TOYMD`가 `char(8)` (실측: 10자 전송 시 조용히 잘림 → 0행) |
| `@PAYDEPCD` (기구1팀 코드) | **확정** | `48586` — `INSTE01.SWDEPCD`·`insto01.ORDEPCD` 일치 |
| `@gbn` 의미 | **확정** | SP 원문 `if @gbn='1'`: `'1'`=1차 승인(DAT1STAPP), 그 외=2차 승인(DAT2NDAPP, 조건 DAT1STAPP='Y') |
| 승인 플래그 값 | **확정** | 1차 `@ATD1STAPP='Y'`, 2차 `@ATD2NDAPP='Y'` (연쇄 자동) |

모든 파라미터는 SP 원문과 실측 조회로 확정했다. 값은 `config.json`에서 조정할
수 있고, SP 원문 덤프는 진단 JSON(`diag_*.json`)에 남아 있다.

## 파일

| 파일 | 설명 | git |
|---|---|---|
| `higen_attd.py` | 본 도구 (GUI + 자체 점검 CLI) | 포함 |
| `run_higen_attd.bat` | 더블클릭 런처 | 포함 |
| `config.json` | 로컬 설정 (서버/부서/모드) | 제외 |
| `audit_log.csv` | 감사 로그 | 제외 |
| `diag_*.json` | 최초 로그인 자동 진단 (SP 원문·스키마·샘플·**부서코드 후보**) | 제외 |
| `.venv/` | uv 기반 가상환경 (Python 3.12 + pyodbc) | 제외 (루트 .gitignore) |

## 문제 해결

- **연결 실패(18456)**: 비밀번호 만료/변경. 저장된 자격증명은 자동 삭제되며
  재입력 대화상자가 뜬다.
- **조회 0행**: `config.json`의 `dept_code`·`date_fmt` 확인 — 날짜는 `YYYYMMDD`
  8자리여야 한다(`char(8)` 파라미터에 10자 전송 시 조용히 잘림). 조회 SP는 최종
  SELECT 앞에 수백 개의 빈 결과집합 슬롯을 남기므로 `nextset()` 전체 순회가 필수다.
- **레거시 서버 SQL 제약**: 이 서버(SQL 2000)에서 `SELECT TOP n`은 구문오류(170) →
  `SET ROWCOUNT n`(사용 후 반드시 0으로 리셋 — 세션 스코프). SP 원문은
  `db..sysobjects`+`db..syscomments`(이중 점 필수).
- **드라이버 오류**: 레거시 `SQL Server` ODBC 드라이버 필수
  (`pyodbc.drivers()`에 `SQL Server`가 보여야 함). 신형 드라이버로 바꾸지 말 것.
- **한글 깨짐**: 콘솔 출력은 UTF-8 재구성됨. CSV는 `utf-8-sig`(엑셀 호환).