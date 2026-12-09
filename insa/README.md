# Insa — HIGEN 인사정보시스템 근태 원클릭 승인 도구 (GUI / CUI)

하이젠알앤엠 인사정보프로그램(`C:\higenhr\lgoinsa.exe`)의 **근태 > 부서별근태관리 > 부서별근태승인** 작업을 간소화하는 도구입니다.  
**GUI**(Tkinter, 프로젝트 루트 메인 GUI와 동일한 `higen_style` 테마)와 **CUI**(대화형 터미널 셸 + 원샷 서브커맨드 CLI)를 모두 제공합니다.

---

## 1. 왜 DB 직접 연동인가

- `lgoinsa.exe`는 PowerBuilder 5.0 레거시 클라이언트로, UIA/Win32 자동화 표면이 전혀 없습니다(창 트리가 프레임 + MDIClient 페인 1개뿐이며 모든 그리드·버튼을 커스텀 드로잉).
- 좌표 클릭 방식은 파손 위험이 크므로 배제하고, 원본 앱이 호출하는 **동일한 SQL Server 저장 프로시저(SP)**를 직접 호출합니다.
- 검증·승인 규칙은 SP 내부 로직을 그대로 따르므로 원본 앱과 동일한 결과가 반영됩니다.

---

## 2. 아키텍처

| 항목 | 내용 |
|---|---|
| DB 서버 | SQL Server `10.124.1.13:1433` (원본 앱과 동일, 접속 DB `GISINSE0`) |
| ODBC 드라이버 | 레거시 `DRIVER={SQL Server}` 필수 (구형 SQL Server 2000은 신형 드라이버/TLS 거부) |
| 로그인 검증 SP | `GISINSE0..sp_login_m1_01_sel` (SQL 접속은 앱 내장 서비스 계정, 사번/비밀번호는 이 SP로 검증) |
| 근태 조회 SP | `gisinsq0..sp_g020_ap_01_sel` (`@PAYDIVCD`, `@PAYDEPCD`, `@FROMYMD`, `@TOYMD`, `@ATD1STAPP`, `@ATD2NDAPP`, `@EMPNO`) |
| 근태 승인 SP | `gisinsq0..sp_g020_ap_01_save` (`@ATDYMD`, `@ATDEMPNO`, `@ATD1STAPP`, `@ATD2NDAPP`, `@UserId`, `@gbn`) |
| 승인 알림 메일 SP | `gisinsq0..sp_g020_ap_01_mail` |
| 근태코드 마스터 | `gisinsq0..INSTC05` (`ATCD`, `ATGUNM`, `ATCDNM` — 43개 코드 자동 동기화) |
| 부서 목록 마스터 | `GISINSE0..INSTE01` (재직자 기준 활성 부서명 ↔ `@PAYDEPCD` 부서코드 스캔 후 `departments.json` 저장) |
| 날짜 형식 | `YYYYMMDD` 고정 (`@FROMYMD`/`@TOYMD`가 `char(8)`) |
| 자격증명 저장 | **Windows 자격증명 관리자(CredMan)** 에만 저장 (`HIGEN_HR_INSA_DB`, `HIGEN_HR_INSA_SVC`). 파일·로그·git에 남지 않음 |
| 감사 로그 | `audit_log.csv` (UTF-8 BOM, 엑셀 호환)에 모든 로그인·조회·승인·진단 이력 기록 |

### 승인 상태 코드 및 앱 규칙

| 코드 | 의미 | 비고 |
|---|---|---|
| `A` | **미승인** | 승인 대기 상태 (GUI 행 배경: 연한 노랑) |
| `Y` | **승인** | 승인 완료 상태 (1·2차 모두 `Y`면 GUI 행 배경: 연한 초록) |
| `N` | **부결** | 반려/부결 상태 (GUI 행 배경: 연한 빨강) |

- **앱 규칙**: *"1차 승인(`Y`)이 완료된 자료만 2차 승인을 진행"* (`sp_g020_ap_01_save`에서 `@gbn='1'`은 1차 승인, 그 외는 `DAT1STAPP='Y'` 조건으로 2차 승인).
- 본 도구는 원클릭 승인 시 선택 행별로 `1차(Y) → 2차(Y)` 순서로 자동 연쇄 호출하며, 1차 실패 시 동일 사번의 2차 호출은 자동 건너뜁니다.

---

## 3. 설치 및 실행

### 런처로 바로 실행

```bat
run_higen_attd.bat          :: GUI 실행 (더블클릭)
run_higen_attd_cui.bat      :: 대화형 CUI 실행 (더블클릭)
run_higen_attd_cui.bat list :: 원샷 CLI 서브커맨드 실행
```

### 수동 Python 실행

```bat
.venv\Scripts\pythonw.exe higen_attd.py             :: GUI 실행
.venv\Scripts\python.exe higen_attd.py cui          :: 대화형 CUI 실행
.venv\Scripts\python.exe higen_attd.py --help       :: CLI 전체 도움말
.venv\Scripts\python.exe -B higen_attd.py --selftest :: 자체 점검 (무위험)
.venv\Scripts\python.exe higen_attd.py --conn-test   :: DB 서비스 계정 연결 점검
```

### 가상환경(`.venv`) 재생성 (필요 시)

```bat
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe pyodbc
```

---

## 4. 최초 로그인 및 자격증명 관리

1. GUI(`run_higen_attd.bat`) 또는 CUI(`run_higen_attd_cui.bat login`)를 실행해 사번/비밀번호를 입력하고 **"이 기기에 자격증명 저장"**을 선택합니다.
2. 자격증명은 로컬 PC의 Windows 자격증명 관리자(CredMan)에만 저장되며, 이후 실행 시 자동 로그인됩니다.
3. 레거시 HR 비밀번호 만료 등으로 로그인에 실패하면 저장된 자격증명을 자동 삭제하고 재입력을 요청합니다.
4. 최초 로그인 시 진단 파일(`diag_*.json`)이 없다면 읽기 전용 진단을 1회 자동 생성합니다.

---

## 5. GUI 사용 가이드

GUI는 프로젝트 루트의 메인 GUI([../ui_style.json](../ui_style.json)의 `higen_style` 팔레트·`Segoe UI` 폰트·아이콘)와 동일한 위젯 스타일로 구성되어 있습니다.

### 5.1 최초 기동 디폴트 상태

로그인 완료 즉시 아래 기본 조건으로 자동 조회됩니다:

- **기준월**: 현재 월 (`YYYY/MM`)
- **부서**: `config.json`에 저장된 부서(기본 `기구1팀`), `departments.json`에서 부서코드(`@PAYDEPCD`) 자동 해석
- **1차 필터**: `Y (승인)`
- **2차 필터**: `전체`
- **정렬**: `상태별 (미승인 우선)` · `▲ 오름차순` (미승인 `A` 행이 최상단에 정렬)

### 5.2 테이블 표시 컬럼 (기본 8개)

| 헤더 | DB 컬럼명 | 설명 |
|---|---|---|
| `근태일자(DATYMD)` | `DATYMD` | 근무(근태) 발생 일자 (`YYYY-MM-DD` 표시) |
| `부서명(SWDEPNM)` | `SWDEPNM` | 소속 부서(팀)명 |
| `사번(SWEMPNO)` | `SWEMPNO` | 사원번호 (6자리) |
| `성명(SWKORNAME)` | `SWKORNAME` | 직원 한글 성명 |
| `직급(SWJGNM)` | `SWJGNM` | 직급/직위명 |
| `근태코드1(DATATCD1)` | `DATATCD1` | 주 근태 구분 코드 — `A (정상근무)`, `T (국내출장)`, `N (정상휴가)` 등 의미 병기 |
| `1차승인(ATD1STAPP)` | `ATD1STAPP` | 1차 승인 상태 — `A (미승인)`, `Y (승인)`, `N (부결)` |
| `2차승인(ATD2NDAPP)` | `ATD2NDAPP` | 2차 승인 상태 — `A (미승인)`, `Y (승인)`, `N (부결)` |

> `SWSAMUCD`, `DATATCD2`, `lawtime`, `tottime` 등 나머지 SP 반환 컬럼(총 20개)은 메인 테이블에서 숨겨져 있으며, **행을 더블클릭**하면 해당 행의 전체 20개 컬럼 값과 설명을 상세 팝업으로 볼 수 있습니다.

### 5.3 컬럼·코드 의미 확인

- **헤더 마우스오버 툴팁**: 테이블 컬럼 헤더에 마우스를 올리면 해당 컬럼의 의미와 코드 설명이 툴팁으로 표시됩니다.
- **상단 상태 코드 범례**: 테이블 바로 위에 `A=미승인 · Y=승인 · N=부결` 안내가 상시 표시됩니다.
- **`컬럼·코드 안내 (F1)`**: 툴바 버튼 또는 `F1` 키를 누르면 2개 탭으로 구성된 안내 창이 열립니다:
  - **컬럼 · 승인상태 안내** 탭: `A/Y/N` 규칙 및 전체 20개 컬럼 설명
  - **근태코드 목록 (DATATCD1)** 탭: `gisinsq0..INSTC05` 기준 전체 43개 근태코드(`코드`, `분류`, `의미`)

### 5.4 정렬 기능

- **상단 `정렬` 드롭다운 + `▲ 오름차순 / ▼ 내림차순` 버튼**:
  - `기본 (부서·사번·날짜)`
  - `날짜별 (일자→이름)`
  - `이름별 (이름→날짜)`
  - `사번별 (사번→날짜)`
  - `상태별 (미승인 우선)` — 1·2차 중 `A(미승인)`이 포함된 행을 최상단에 배치
  - `1차 상태별 (미승인→부결→승인)`
  - `2차 상태별 (미승인→부결→승인)`
  - `근태코드별 (코드1→일자)`
- **테이블 컬럼 헤더 클릭**: 아무 컬럼 헤더나 클릭하면 해당 컬럼의 데이터 타입(날짜·승인상태·텍스트·숫자)에 맞게 정렬되며, 재클릭 시 오름/내림차순(`▲`/`▼`)이 전환됩니다.

### 5.5 설정 (부서 선택 및 DB 재스캔)

- 툴바 **`설정`** 창에서는 **부서명**만 읽기 전용 셀렉트박스에서 선택합니다(부서코드 `@PAYDEPCD`는 프로그램이 자동 매핑하며 날짜 형식은 `YYYYMMDD` 고정).
- 셀렉트박스 목록은 미리 DB에서 스캔·저장해 둔 `departments.json`을 사용합니다.
- **`Refresh`** 버튼을 누르면 DB(`GISINSE0..INSTE01`)를 수동 재스캔해 `departments.json`과 목록을 최신화합니다.
- 부서를 변경하고 **`저장`**하면 새 부서로 자동 재조회됩니다.

### 5.6 원클릭 승인 및 모드 전환

1. 테이블에서 승인할 행을 1개 이상 선택(`Ctrl`/`Shift` 다중 선택 가능)합니다.
2. **`원클릭 승인`** 클릭 → 대상 목록 및 현재 모드(`DRY-RUN` / `LIVE`) 확인 창에서 확인합니다.
3. **`DRY-RUN`** 상태에서는 실행될 SQL만 콘솔·감사로그에 남기고 DB에는 쓰지 않습니다.
4. 실제 DB 반영은 툴바 **`LIVE 모드`** 버튼으로 전환한 뒤 수행합니다(LIVE 승인 후 자동 재조회).

---

## 6. CUI / CLI 사용 가이드

GUI의 모든 기능을 터미널에서 **대화형 CUI 모드**와 **원샷 서브커맨드 CLI** 두 가지 방식으로 수행할 수 있습니다.

### 6.1 대화형 CUI 모드

```bat
run_higen_attd_cui.bat
:: 또는
.venv\Scripts\python.exe higen_attd.py cui
```

실행하면 자동 로그인 후 GUI와 동일한 디폴트 상태(`1차:Y`, `2차:전체`, `상태별 미승인 우선 오름차순`)로 즉시 조회된 테이블이 표시됩니다.

| 명령어 | 설명 | 예시 |
|---|---|---|
| `l`, `list` | 현재 조건으로 DB 재조회 (GUI `F5`) | `l` |
| `show` | 현재 메모리의 테이블 다시 표시 | `show` |
| `ym <YYYY/MM>` | 기준월 변경 후 재조회 | `ym 2026/11` |
| `f1 <all\|A\|Y\|N>` | 1차 승인 필터 변경 후 재조회 | `f1 all`, `f1 Y` |
| `f2 <all\|A\|Y\|N>` | 2차 승인 필터 변경 후 재조회 | `f2 A`, `f2 all` |
| `sort [기준] [asc\|desc]` | 정렬 변경 (`default`, `date`, `name`, `empno`, `pending`, `1st`, `2nd`, `code`, `col:<컬럼명>`) | `sort date desc`, `sort pending` |
| `dir` | 오름차순(`▲`) / 내림차순(`▼`) 전환 | `dir` |
| `d <번호>`, `detail <번호>` | 해당 행의 전체 20개 컬럼 상세 보기 | `d 1` |
| `a <번호/범위/all>` | 선택 행 원클릭 승인 (미리보기 + `y/N` 확인) | `a 1 3 5-7`, `a all` |
| `dept [부서명\|번호]` | 저장된 부서 목록 확인 및 기본 부서 변경 | `dept`, `dept 6`, `dept 기구2팀` |
| `refresh` | DB에서 부서 목록 재스캔 및 `departments.json` 갱신 | `refresh` |
| `mode [live\|dry]` | LIVE / DRY-RUN 모드 확인 또는 전환 | `mode`, `mode live`, `mode dry` |
| `codes [status\|columns\|attd\|<검색어>]` | 컬럼·승인상태·근태코드 안내 (GUI `F1`) | `codes`, `codes attd 휴가` |
| `diag` | 진단 JSON 파일 내보내기 | `diag` |
| `h`, `help`, `?` | 명령어 도움말 | `h` |
| `q`, `quit`, `exit` | 종료 | `q` |

### 6.2 원샷 서브커맨드 CLI

배치·스크립트나 터미널에서 단일 명령으로 바로 실행할 수 있습니다(`run_higen_attd_cui.bat <명령>` 또는 `.venv\Scripts\python.exe higen_attd.py <명령>`).

```bat
:: 1) 근태 조회 (기본: 현재월, 설정 부서, 1차=Y, 2차=전체, 상태별 미승인 우선 오름차순)
run_higen_attd_cui.bat list
run_higen_attd_cui.bat list --ym 2026/12 -1 all -2 A --sort date --desc
run_higen_attd_cui.bat list --name 홍길동 --json

:: 2) 특정 행(1-based 번호) 전체 20개 컬럼 상세 보기
run_higen_attd_cui.bat detail 1

:: 3) 원클릭 승인 (기본은 DRY-RUN 미리보기 — --apply 없이는 절대 DB에 쓰지 않음)
run_higen_attd_cui.bat approve --rows 1,2,5-7
run_higen_attd_cui.bat approve --pending --all

:: 실제 DB 반영 (--apply 필요, config.json이 LIVE 모드여야 허용됨)
run_higen_attd_cui.bat approve --rows 1,2 --apply
run_higen_attd_cui.bat approve --rows 1,2 --apply --yes

:: 4) 부서 목록 조회 / DB 재스캔(Refresh) / 기본 부서 변경
run_higen_attd_cui.bat depts
run_higen_attd_cui.bat depts --refresh
run_higen_attd_cui.bat dept
run_higen_attd_cui.bat dept 기구1팀

:: 5) LIVE / DRY-RUN 모드 확인 및 전환
run_higen_attd_cui.bat mode
run_higen_attd_cui.bat mode dry-run
run_higen_attd_cui.bat mode live

:: 6) 컬럼·승인상태(A/Y/N)·근태코드(DATATCD1) 안내 (DB 연결 불필요)
run_higen_attd_cui.bat codes
run_higen_attd_cui.bat codes --status
run_higen_attd_cui.bat codes --columns
run_higen_attd_cui.bat codes --attd --search 휴가

:: 7) 진단 파일 내보내기 / 자격증명 관리
run_higen_attd_cui.bat diag
run_higen_attd_cui.bat login --status
run_higen_attd_cui.bat login --logout
```

---

## 7. 안전 수칙

1. 처음 사용하거나 부서를 변경한 직후에는 **DRY-RUN**으로 조회 결과와 승인 미리보기 SQL을 먼저 확인하세요.
2. LIVE 전환 후에도 **최초 1건만** 승인해 원본 `lgoinsa.exe` 화면과 대조한 뒤 일괄 승인을 사용하세요.
3. 원샷 CLI `approve` 명령은 오작동 방지를 위해 **`--apply` 옵션을 명시하지 않으면 항상 DRY-RUN**으로 동작합니다.
4. 모든 로그인·조회·승인 시도는 `audit_log.csv`에 타임스탬프·사번·SQL과 함께 기록됩니다.

---

## 8. 디렉토리 파일 구성

| 파일 | 설명 | git 추적 |
|---|---|---|
| `higen_attd.py` | 메인 프로그램 (공통 DB/CredMan/정렬/포맷 코어 + GUI + 진입점) | 포함 |
| `higen_attd_cui.py` | CUI / CLI 모듈 (대화형 CUI 셸 + 원샷 서브커맨드 CLI) | 포함 |
| `run_higen_attd.bat` | GUI 더블클릭 런처 (`pythonw.exe`) | 포함 |
| `run_higen_attd_cui.bat` | CUI / CLI 런처 (인자 없으면 대화형 CUI, 인자 있으면 원샷 CLI) | 포함 |
| `README.md` | 본 설명서 | 포함 |
| `config.json` | 로컬 설정 (서버/선택 부서/LIVE 모드 등) | 제외 |
| `departments.json` | DB(`GISINSE0..INSTE01`)에서 스캔·저장한 활성 부서명 ↔ 부서코드 캐시 | 제외 |
| `audit_log.csv` | 감사 로그 (UTF-8 BOM CSV) | 제외 |
| `diag_*.json` | 진단 덤프 (SP 원문·스키마·샘플) | 제외 |
| `.venv/` | uv 기반 Python 3.12 가상환경 (`pyodbc`) | 제외 |

---

## 9. 문제 해결

- **로그인 실패(18456 또는 비밀번호 불일치)**: 레거시 HR 비밀번호 만료/변경 시 저장된 자격증명은 자동 삭제되며 재입력을 요청합니다. CUI에서는 `run_higen_attd_cui.bat login`으로 재등록할 수 있습니다.
- **부서가 목록에 없거나 개편된 경우**: GUI의 `설정 → Refresh` 또는 CUI의 `refresh` / `depts --refresh`를 실행해 DB에서 최신 활성 부서 목록을 재스캔하세요.
- **조회 0행**: 기준월(`YYYY/MM`)과 1차/2차 필터 조합을 확인하세요(기동 기본값은 `1차=Y`, `2차=전체`이므로 1차 승인이 없는 기간에는 `1차=전체`로 변경해 조회해야 합니다). 조회 SP는 최종 SELECT 앞에 수백 개의 빈 결과집합 슬롯을 반환하므로 `fetch_rows()`가 `nextset()` 전체를 순회합니다.
- **레거시 SQL Server 2000 제약**: `SELECT TOP n` 대신 `SET ROWCOUNT n`(사용 후 0 복원)을 사용하며, ODBC 드라이버는 반드시 레거시 `SQL Server`를 유지해야 합니다.
- **콘솔 한글 깨짐**: `run_higen_attd_cui.bat`은 `chcp 65001`과 `PYTHONUTF8=1`을 자동 적용하며, Python 내부에서도 `stdout`/`stderr`를 UTF-8로 재구성합니다.
