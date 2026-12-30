# 🛠️ Jira Worklog & Confluence Weekly 관리 도구

Jira의 업무 로그(Worklog)를 간편하게 조회·수정·등록하고, **주간업무초안 엑셀 보고서를 자동 생성**하며, Confluence의 주간 업무 블로그 게시글을 깔끔한 Markdown/PPTX 파일로 내보낼 수 있는 데스크톱 유틸리티 패키지입니다.

GUI가 없는 환경(원격 서버·스케줄러·에이전트)에서도 **`atlassian_cli.py` 하나로 GUI의 모든 동작**을 명령행에서 수행할 수 있습니다. 전체 명령은 [CLI 레퍼런스](docs/CLI.md)를 참고하세요.

![JIRA_WORKLOG 개요](JIRA_WORKLOG.png)

---

## 📌 주요 기능

### 1. Jira 업무 로그(Worklog) 관리 (`main.py` / `JIRA_WORKLOG.bat`)
* **Jira 전체 사용자 자동 로드**: Jira REST API를 통해 등록된 전체 사용자 목록을 약 1초 만에 자동으로 수집하며, 현재 로그인된 내 계정이 기본 선택됩니다.
* **업무 로그 일괄 조회**: 날짜와 대상자를 선택해 하루 업무 로그를 한눈에 확인합니다.
* **합계 시간 계산 및 경고**: 하루 총 입력 시간이 **8.00 ~ 9.00시간**(근무 8시간 ~ 점심 1시간 포함 9시간 기준 등) 범위 내에 있지 않을 경우 합계 시간이 빨간색으로 표시됩니다.
* **실시간 원격 수정 (더블클릭)**:
  * **Started (작업시작일시)**: 달력 및 시간 선택 팝업을 통해 직관적으로 시작 일시를 변경합니다.
  * **TimeSpent (소요시간)**: 셀을 더블클릭하여 시간을 수정하면 Jira에 실시간 적용됩니다 (예: `2h`, `30m`).
  * **Comment (내용)**: 업무 내용을 즉시 수정할 수 있습니다.
* **워크로그 추가**: `워크로그추가` 버튼을 통해 선택한 Space(`[A10ETC]` 기본 선택, 예: `[A03FIN] [기구팀] [FINGER]`) 및 Column(`In Progress` 기본 선택)의 Work Item에 대한 신규 업무 로그를 간편하게 등록할 수 있습니다. 보드가 있는 소프트웨어 프로젝트는 보드 컬럼을, 보드가 없는 비즈니스 Space는 프로젝트 상태 목록을 Column으로 사용하며, Work Item 목록은 선택한 Space의 이슈로만 필터링됩니다. `Add Work Item`으로 새 항목을 만들 때 Reporter는 현재 로그인 사용자로 자동 지정됩니다.
* **Space/Column/Work Item 키워드 검색**: 워크로그 추가 팝업의 각 항목은 `검색` 버튼과 표시창으로 구성되어, 버튼을 누르면 **검색어 입력창 + 목록 테이블**이 있는 선택 팝업이 열립니다. Space는 Key/이름, Column은 컬럼명/포함 상태, Work Item은 이슈 Key/제목/상태로 대소문자 구분 없이 검색할 수 있으며, 공백으로 구분한 여러 키워드는 모두 포함(AND)된 항목만 표시됩니다.
* **이슈 상세 정보 조회**: **Issue Key** 셀을 더블클릭하면 팝업창으로 해당 Jira 이슈의 제목, 상태, 담당자, 설명 등을 시스템 기본 폰트로 바로 확인합니다.
* **화면 글자 크기 조절**: 상단 우측 **`글자 크기`** 콤보박스에서 80% ~ 250% 사이의 배율을 고르면 메인 창과 모든 팝업의 글자·여백·표 행 높이가 즉시 함께 바뀝니다. 기본값은 읽기 편하도록 **150%** 이며, 선택한 값은 `ui_prefs.json` 에 저장되어 다음 실행에도 유지됩니다. `Ctrl` + `+` / `Ctrl` + `-` 로 10%씩 조절하고, `Ctrl` + `0` 으로 기본값(150%)으로 되돌릴 수 있습니다.
* **중복 로그 강조**: 시작 시간이 동일하여 중복 기입된 로그는 빨간색으로 표시되어 실수를 방지합니다.
* **CLI 동등 기능**: 위 조회/수정/워크로그추가/주간업무초안/Weekly 내보내기를 GUI 없이 `atlassian_cli.py` 명령으로 모두 수행할 수 있습니다. 자동 점검용 `--strict`, 기계 판독용 `--json`, 안전한 `--apply`(dry-run 기본)를 제공합니다.

### 2. 주간업무초안 엑셀 보고서 자동 생성 (`main.py` - `주간업무초안`)
* **2주간 Worklog 자동 집계**: 선택한 "조회 날짜"를 기준으로 해당 날짜가 속한 주(월~일, `금주`) 및 그 다음 주(월~일, `다음주`) 총 2주일간의 업무 로그를 자동으로 수집합니다.
* **엑셀 자동 정렬 및 서식 구성**:
  * **컬럼 구성**: `주차` | `업무내용` | `작업날짜` | `작성자`
  * **작업날짜 형식**: `mm/dd 완료` (금주) 또는 `mm/dd 목표` (다음주) 형태로 표시됩니다.
  * **정렬 규칙**: 업무내용(가나다/알파벳) 순서대로 정렬됩니다.
  * **자동 너비 조절**: 텍스트 길이에 맞춰 컬럼 폭이 자동으로 확장되어 잘림 없이 깔끔하게 보여집니다.
* **파일 자동 저장 및 즉시 열기**: `output/<조회날짜>.xlsx` 파일로 저장되며, 생성 직후 엑셀 프로그램이 자동으로 호출되어 보고서를 보여줍니다.
* **CLI**: `jira weekly-draft --date <날짜> --user <대상>` 으로 동일한 엑셀을 생성합니다 (`--dry-run`/`--open` 지원).

### 3. Confluence 주간 업무 가져오기 (`weekly/weekly.py` / `weekly.bat`)
* **Space 별 블로그 조회**: Confluence의 Space 목록을 불러와 등록된 블로그 게시물(주간 보고 등)을 가져옵니다. Confluence Cloud의 v1 엔드포인트 제거(HTTP 410) 시 v2 API(`/wiki/api/v2/`) 커서 페이지네이션으로 자동 폴백하여 Space 목록, 전체 블로그 게시물, 작성자·작성일·버전 정보를 누락 없이 조회합니다.
* **Markdown/PPTX 변환**: HTML 기반의 Confluence 포맷을 깔끔한 마크다운(`.md`) 또는 표 서식이 적용된 PPTX(`.pptx`)로 정제하여 `weekly/output/` 폴더에 저장합니다.
* **CLI**: `conf spaces` / `conf blogposts --space <KEY>` 로 목록을 확인하고, `conf export --id <ID>` 또는 `conf export --space <KEY> --all` 로 GUI 없이 동일하게 내보냅니다. (`--output-dir` 로 공유폴더 등 원하는 경로에 직접 저장 가능)

---

## ⚙️ 최초 실행 환경 설정

프로그램을 처음 사용할 때만 거쳐야 하는 초기 설정 과정입니다.

### 1. Jira API 토큰 발급 받기
Jira 서버와 연동하기 위해 개인 API 토큰이 필요합니다.
1. Jira 브라우저 페이지 우측 상단의 **프로필 아이콘** 클릭 ➡️ **Manage account (계정 관리)** 선택
2. 상단 메뉴의 **Security (보안)** 탭 클릭
3. **Create and manage API tokens** 클릭 ➡️ **Create API token** 버튼 클릭
4. 구분하기 쉬운 Label명(예: `worklog-tool`)을 입력하고 **Create** 클릭
5. **생성된 토큰을 복사하여 안전한 곳에 보관합니다.** (최초 노출 이후 다시 확인할 수 없습니다.)

### 2. Python 패키지 관리자 `uv` 설치
이 프로그램은 빠르고 안정적인 패키지 실행을 위해 `uv`를 사용합니다.
* **Windows 11 기본 패키지 관리자 사용 (권장)**:
  ```powershell
  winget install --id=astral-sh.uv -e
  ```
* **Scoop 패키지 관리자 사용 시**:
  ```powershell
  scoop install uv
  ```

### 3. 가상환경 구성하기
프로그램이 있는 폴더에서 터미널을 열고 아래 명령어를 실행하여 가상환경을 초기화합니다.
```powershell
uv venv
uv sync
```

---

## 🚀 사용 방법

### Step 1: 최초 실행 및 인증 설정
1. **`JIRA_WORKLOG.bat`** 파일을 더블클릭하여 실행합니다.
2. 최초 실행 시 인증 정보가 없거나 유효하지 않으면 **`Jira Member Adder`** 설정 팝업창이 자동으로 뜹니다.
   * **Jira API Email**: 본인의 Jira 계정 이메일 주소를 입력합니다.
   * **Jira API Token**: 발급받은 API 토큰을 입력합니다.
   * **[저장 및 연결]** 버튼을 누르면 연동 검증 후 인증 파일(`jira_api_email.txt`, `jira_api_token.txt`)이 생성되고 메인 화면으로 이동합니다.

> [!TIP]
> GUI 없이 CLI만 사용하는 경우에도 동일하게 설정할 수 있습니다:
> `& .\.venv\Scripts\python.exe atlassian_cli.py auth set --email "본인 이메일"` (토큰은 안전하게 입력 프롬프트로 받습니다).

### Step 2: 업무 로그 조회 및 수정하기
1. **대상자 선택**: 상단의 `대상자` 드롭다운에서 조회할 인원을 선택합니다 (로그인된 내 계정이 기본 선택됩니다).
2. **조회 날짜 선택**: `조회날짜` 버튼을 클릭해 달력에서 날짜를 지정합니다 (기본값: 오늘).
3. **조회**: `조회` 버튼을 누르면 해당 날짜의 업무 로그 목록이 나타납니다.
4. **수정 및 편집**: **Started / TimeSpent / Comment** 셀을 더블클릭하여 수정 후 Enter를 누르면 Jira 서버에 즉시 동기화됩니다.
5. **글자 크기 조절**: 상단 우측 `글자 크기` 콤보박스에서 원하는 배율을 선택합니다. 기본 150% 로 시작하며, 필요 없으면 100% 로 낮출 수 있습니다.
6. **워크로그 추가**: `워크로그추가` 버튼을 누른 뒤 Space → Column → Work Item 순서로 선택하여 신규 업무 로그를 기록합니다. 각 항목의 `검색` 버튼을 누르면 목록 팝업이 열리며, 상단 검색창에 Key·이름·제목 일부를 입력해 목록을 좁힌 뒤 테이블에서 선택할 수 있습니다.

### Step 3: 주간업무초안 엑셀 생성하기
1. 상단에서 기준이 되는 `조회날짜`를 선택합니다.
2. `주간업무초안` 버튼을 누르면 2주간(금주/다음주)의 업무 로그가 자동으로 집계되어 `output/<조회날짜>.xlsx` 엑셀 파일이 생성되고 즉시 엑셀 프로그램으로 열립니다.

### Step 4: Confluence 주간 업무 가져오기 (Confluence Exporter)
1. 메인 GUI 상단의 **`Weekly`** 버튼을 누르거나, **`weekly.bat`** 파일을 더블클릭하여 실행합니다.
2. 상단 드롭다운에서 원하는 **Space**를 선택하고, 목록에서 블로그 게시물을 선택 후 MD 또는 PPTX 파일로 내보냅니다.

---

## 🖥️ GUI 없이 CLI로 모든 기능 사용하기

GUI의 버튼 하나하나에 대응하는 CLI 명령이 준비되어 있습니다. 별도 서버나
스케줄러, Hermes 같은 에이전트에서도 동일한 인증 파일을 그대로 사용합니다.

### 실행 방법

```powershell
cd D:\github\JIRA_WORKLOG

# 전용 런처 (가상환경 자동 선택)
.\JIRA_CLI.bat --help

# 가상환경 파이썬 직접 호출 (자동화에 권장)
$PY = "D:\github\JIRA_WORKLOG\.venv\Scripts\python.exe"
& $PY atlassian_cli.py --help
```

### GUI 기능 대응표

| GUI 동작 | CLI 명령 |
| :--- | :--- |
| 최초 인증 (`Jira Member Adder`) | `auth status` / `auth set --email <이메일>` |
| 대상자 드롭다운 | `jira users --query <이름>` |
| 조회날짜 + 대상자 + **조회** | `jira daily --date <날짜> --user <대상>` |
| Issue Key 더블클릭 | `jira issue <KEY>` |
| Started / TimeSpent / Comment 수정 | `jira update-worklog <KEY> --worklog-id <ID> ...` |
| **워크로그추가** | `jira add-worklog <KEY> --time <시간> --comment <내용>` |
| **Add Work Item** | `jira add-work-item --project <KEY> --summary <제목> [--column <상태>]` |
| **주간업무초안** | `jira weekly-draft --date <날짜> --user <대상>` |
| Weekly: Space / 블로그 목록 | `conf spaces` / `conf blogposts --space <KEY>` |
| Weekly: 선택/전체 MD 저장 | `conf export --id <ID> --format md` / `conf export --space <KEY> --all` |
| Weekly: PPTX 저장 | `conf export --format pptx ...` |
| Weekly: 출력폴더 열기 | `conf open-output` |
| 글자 크기 (80~250%) | `config font-scale <퍼센트>` |

### 바로 실행해 보기

```powershell
$PY = "D:\github\JIRA_WORKLOG\.venv\Scripts\python.exe"
cd D:\github\JIRA_WORKLOG

# 1) 인증 상태 (토큰은 표시되지 않음)
& $PY atlassian_cli.py auth status

# 2) 오늘/특정일의 내 Worklog 조회 + 8~9시간 자동 점검
& $PY atlassian_cli.py jira daily --date 2026-12-03 --user me --strict

# 3) 주간업무초안 엑셀 생성 (output/<날짜>.xlsx)
& $PY atlassian_cli.py jira weekly-draft --date 2026-12-04 --user me

# 4) Confluence 블로그 전체를 MD로 저장 (weekly/output/)
& $PY atlassian_cli.py conf export --space mech --all --format md

# 5) 서버 쓰기는 먼저 dry-run, 확인 후 --apply
& $PY atlassian_cli.py jira add-worklog A05BBPL-88 --time 1h --comment "설계 검토"
& $PY atlassian_cli.py jira add-worklog A05BBPL-88 --time 1h --comment "설계 검토" --apply
```

- 모든 서버 쓰기 명령은 `--apply` 전까지 **dry-run** 입니다.
- `--json` 은 stdout 을 순수 JSON 으로 만들고 경고는 stderr 로 보냅니다.
- `jira daily --strict` 는 합계가 8~9시간을 벗어나거나 시작 시간이 중복되면
  종료 코드 `1` 을 반환해 자동 점검에 쓸 수 있습니다.
- 날짜/대상자/`--started` 형식, 전체 명령, 자동화 예시는
  **[CLI 레퍼런스](docs/CLI.md)** 에 정리되어 있습니다.

---

## 📂 주요 파일 구성 안내

| 파일 / 폴더명 | 구분 | 설명 |
| :--- | :--- | :--- |
| `JIRA_WORKLOG.bat` | 실행 파일 | 메인 Jira 업무 로그 관리 및 주간업무초안 작성 GUI 실행 |
| `JIRA_CLI.bat` | 실행 파일 | GUI 없이 모든 기능을 실행하는 CLI 런처 (`atlassian_cli.py` 호출) |
| `weekly.bat` | 실행 파일 | Confluence 블로그 가져오기 GUI 실행 |
| `main.py` | 소스 코드 | 업무 로그 조회/수정/등록, 주간업무초안 엑셀 생성 및 최초 인증(`Jira Member Adder`) 설정 통합 GUI 코어 코드 |
| `weekly/weekly.py` | 소스 코드 | Confluence 블로그 조회, HTML→Markdown 변환, PPTX 생성 (GUI + CLI 공용) |
| `worklog_core.py` | 소스 코드 | GUI/CLI 공용 도메인 로직 (날짜 변환, 텍스트 추출, 주간초안 행 생성, 엑셀 저장, CLI 일일 집계) |
| `worklog_cli.py` | 소스 코드 | GUI 전용 동작의 CLI 구현 (일일 조회/주간초안/인증/내보내기) |
| `cli_common.py` | 소스 코드 | CLI 공용 출력(표/JSON/dry-run) 헬퍼 |
| `atlassian_client.py` | 소스 코드 | Jira/Confluence 공용 REST 클라이언트 (인증·조회·쓰기, 토큰 비노출) |
| `atlassian_cli.py` | 실행 파일 | 통합 CLI. 기존 조회/쓰기 + GUI 대응 명령(`jira daily`, `jira weekly-draft`, `auth`, `conf export` 등) |
| `atlassian_selftest.py` | 검증 | 읽기+쓰기 왕복 자체 점검 (Confluence 개인 스페이스 / Jira 테스트 프로젝트) |
| `tests/test_worklog_cli.py` | 검증 | 네트워크 없이 날짜 계산/행 생성/엑셀/파서를 검증하는 단위 테스트 |
| `tests/test_weekly_confluence_v2.py` | 검증 | Confluence v1 410/404 → v2 폴백·커서 페이지네이션·작성자 조회 오프라인 단위 테스트 |
| `docs/CLI.md` | 문서 | CLI 전체 레퍼런스, GUI 대응표, 자동화 예시 |
| `jira_api_token.txt` | 보안 | 발급받은 Jira API Token 저장 파일 (외부 유출 주의) |
| `jira_api_email.txt` | 인증 | 인증용 사용자의 이메일 주소 저장 파일 |
| `ui_prefs.json` | 설정 | 화면 글자 크기(배율) 저장 파일 (첫 변경 시 자동 생성, Git 제외) |
| `output/` | 폴더 | 주간업무초안 엑셀 파일(`output/<조회날짜>.xlsx`)이 생성 저장되는 곳 |
| `weekly/output/` | 폴더 | Confluence에서 내보낸 Markdown/PPTX 파일이 저장되는 곳 |

---

## 🤖 Hermes agent / 자동화 연동 (`atlassian_client.py` / `atlassian_cli.py`)

Hermes agent나 스케줄러가 이 PC에서 Jira/Confluence를 직접 조회·분석·작성할 수 있도록 만든 계층입니다. 브라우저 로그인이나 OAuth 없이, 기존 인증 파일(`jira_api_email.txt`, `jira_api_token.txt`)을 그대로 재사용합니다. GUI 전용 동작(일일 조회, 주간업무초안, Weekly 내보내기, 인증 설정)도 같은 CLI에 포함되어 있습니다.

### 동작 방식

* 인증: `HTTPBasicAuth(이메일, API 토큰)` 단일 세션을 Jira(`/rest/api/3/`)와 Confluence(`/wiki/rest/api/`, deprecated v1 HTTP 410 시 `/wiki/api/v2/` 자동 폴백)에 공용 사용
* 토큰 보호: 어떤 출력에도 토큰을 남기지 않고 `auth=dh***@higenrnm.com token_len=192` 형태로만 표시
* 안전장치: 조회/로컬 파일 생성은 즉시 실행, **서버 쓰기**(생성/수정/삭제)는 `--apply` 를 줘야 실제 반영 (기본 dry-run)
* 실행 인터프리터: 반드시 `D:\github\JIRA_WORKLOG\.venv\Scripts\python.exe` 사용 (`requests`/`pandas`/`python-pptx` 의존)
* 편의 런처: `JIRA_CLI.bat` (GUI 없이 CLI 실행)

### 자주 쓰는 명령

```powershell
$PY = "D:\github\JIRA_WORKLOG\.venv\Scripts\python.exe"
cd D:\github\JIRA_WORKLOG

# 인증/상태 점검
& $PY atlassian_cli.py auth status
& $PY atlassian_cli.py health

# GUI의 '조회'와 동일: 일일 Worklog + 8~9시간/중복 점검
& $PY atlassian_cli.py jira daily --date 2026-12-03 --user me --strict
& $PY atlassian_cli.py jira users --query "김동호"

# Jira 조회
& $PY atlassian_cli.py jira projects --limit 20
& $PY atlassian_cli.py jira search --jql "assignee = currentUser() order by updated DESC" --limit 20
& $PY atlassian_cli.py jira issue A01NH-33
& $PY atlassian_cli.py jira worklogs A01NH-33
& $PY atlassian_cli.py jira permissions --project A10ETC

# Jira 쓰기 (먼저 dry-run, 확인 후 --apply)
& $PY atlassian_cli.py jira add-worklog A01NH-33 --time 2h --comment "설계 검토"
& $PY atlassian_cli.py jira add-worklog A01NH-33 --time 2h --comment "설계 검토" --apply
& $PY atlassian_cli.py jira update-worklog A01NH-33 --worklog-id <WORKLOG_ID> --time 2h --apply
& $PY atlassian_cli.py jira add-work-item --project A10ETC --summary "제목" --column "In Progress"
& $PY atlassian_cli.py jira create-issue --project A10ETC --summary "제목" --description "본문"
& $PY atlassian_cli.py jira comment A01NH-33 --text "코멘트" --apply
& $PY atlassian_cli.py jira transition A01NH-33 --to "In Progress" --apply

# GUI의 '주간업무초안'과 동일: output/<날짜>.xlsx
& $PY atlassian_cli.py jira weekly-draft --date 2026-12-04 --user me

# Confluence 조회
& $PY atlassian_cli.py conf spaces --limit 20
& $PY atlassian_cli.py conf search --cql "type=page and space=mech order by lastmodified desc" --limit 10
& $PY atlassian_cli.py conf blogposts --space mech --limit 20
& $PY atlassian_cli.py conf page 115409169
& $PY atlassian_cli.py conf page-by-title --space mech --title "기구1팀"
& $PY atlassian_cli.py conf children 115409169

# Confluence 쓰기 / 내보내기
& $PY atlassian_cli.py conf create-page --space mech --title "제목" --body-file body.html
& $PY atlassian_cli.py conf update-page --id 115409169 --title "제목" --body "<p>수정</p>" --apply
& $PY atlassian_cli.py conf export --space mech --all --format md
& $PY atlassian_cli.py conf export --id 117768713 --format pptx
```

전체 옵션은 `& $PY atlassian_cli.py --help`, 하위 명령은 `... jira --help` / `... conf --help` 로 확인합니다. GUI 기능과의 1:1 대응, 날짜/`--started` 형식, 자동화 예시는 **[CLI 레퍼런스](docs/CLI.md)** 에 있습니다.

### Python에서 직접 사용

```python
import sys
sys.path.insert(0, r"D:\github\JIRA_WORKLOG")
from atlassian_client import AtlassianClient

cli = AtlassianClient()
me = cli.jira_myself()
issues = cli.jira_search("project = A10ETC order by updated DESC", max_results=50)
page = cli.confluence_page(115409169)
html = page["body"]["storage"]["value"]

# 쓰기: dry_run 기본값이 True
cli.jira_add_worklog("A01NH-33", "1h", comment="검토")            # payload만 반환
cli.jira_add_worklog("A01NH-33", "1h", comment="검토", dry_run=False)  # 실제 등록
```

### 자체 검증

```powershell
# 네트워크 없이 CLI/공용 로직 단위 테스트
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 실제 읽기+쓰기 왕복
& $PY atlassian_selftest.py                                    # Confluence 개인 스페이스 왕복
& $PY atlassian_selftest.py --project A10ETC --skip-confluence # Jira 왕복 (삭제 권한 필요)
```

검증 중 만든 페이지/이슈는 자동 삭제됩니다. 대상 프로젝트에 `DELETE_ISSUES` 권한이 없으면 **잔여물을 남기지 않도록 이슈 생성 자체를 생략(SKIP)** 하며, `--force-create` 로만 강제할 수 있습니다.

### 권한 주의 (실측 결과)

Jira 권한은 **프로젝트 단위로 갈립니다.** 전역 `mypermissions` 가 `DELETE_ISSUES: true` 여도 특정 프로젝트에서는 거부될 수 있습니다.

| 프로젝트 | CREATE | EDIT | DELETE |
| :--- | :--- | :--- | :--- |
| `A10ETC` `[기구팀] [ETC]` | 허용 | 허용 | **허용** |
| `A01NH` `[기구팀] [NOAH]` | 허용 | 허용 | **허용** |
| `A05N58HRA` `[국책과제] [N60]` | 허용 | 허용 | **허용** |
| `VT` `Visure Test` | 허용 | 허용 | 불가 |
| `A04RCWS`, `A10MS` | 허용 | 허용 | 불가 |

> [!IMPORTANT]
> 이슈 삭제가 필요한 자동화는 실행 전에 `jira permissions --project <KEY>` 로 확인하십시오. 권한이 없으면 `DELETE /rest/api/3/issue/{key}` 가 **HTTP 403** 을 반환합니다.

### VT-2 잔여 이슈

초기 검증 과정에서 `VT` 프로젝트에 테스트 이슈 `VT-2` 가 생성되었고, 해당 프로젝트에 삭제 권한이 없어 자동 삭제하지 못했습니다. 요약을 `[자동검증 잔여] ...` 로 바꾸고 상태를 `완료` 로 정리해 두었으니, `Visure Test` 프로젝트 관리자가 직접 삭제해 주십시오.

---

## ⚠️ 주의사항

> [!WARNING]
> * **보안 주의**: `jira_api_token.txt` 파일에는 사용자의 Jira API 토큰이 평문으로 저장됩니다. 이 파일이 Git이나 공용 저장소 등에 노출되지 않도록 각별히 주의해 주세요 (`.gitignore`에 기본 등록되어 있습니다).
> * **로그 수정 주의**: 타인의 업무 로그를 더블클릭하여 수정할 경우에도 실제 Jira 서버에 실시간으로 반영됩니다. 가급적 **자신의 업무 로그 위주로만 수정**하는 것을 권장합니다.
> * **CLI 쓰기 주의**: `jira add-worklog` / `update-worklog` / `add-work-item` / `conf create-page` 등은 `--apply` 를 주면 즉시 서버에 반영됩니다. 먼저 dry-run 으로 payload 를 확인하고, 삭제 명령은 권한과 대상을 재확인하세요.
> * **CLI 로컬 파일**: `jira weekly-draft`, `conf export` 는 `--apply` 없이도 로컬 파일(`output/`, `weekly/output/`)을 생성합니다.
