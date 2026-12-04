# JIRA_WORKLOG CLI 레퍼런스

이 문서는 **GUI 없이** JIRA_WORKLOG의 모든 주요 동작을 명령행에서 수행하는
방법을 정리한 것입니다. GUI(`main.py`, `weekly/weekly.py`)와 CLI
(`atlassian_cli.py`)는 같은 인증 파일과 같은 공용 로직(`worklog_core.py`)을
사용하므로, 일일 조회·주간업무초안·Confluence 내보내기 결과가 동일합니다.

---

## 1. 실행 준비

```powershell
cd D:\github\JIRA_WORKLOG

# 의존성 설치 (최초 1회)
uv venv
uv sync

# 방법 A: 전용 런처
.\JIRA_CLI.bat --help

# 방법 B: 가상환경 파이썬 직접 호출 (권장: 자동화/스케줄러)
& .\.venv\Scripts\python.exe atlassian_cli.py --help
```

> [!NOTE]
> `requests`, `pandas`, `openpyxl`, `python-pptx` 가 설치된 **프로젝트
> 가상환경 파이썬**을 사용해야 합니다. 전역 `python` 을 쓰면
> `ModuleNotFoundError` 가 날 수 있습니다.

전체 도움말은 `--help`, 하위 명령은 `jira --help` / `conf --help` 로
확인합니다.

---

## 2. 공통 규칙

### 2.1 서버 쓰기는 기본 dry-run

다음 명령은 `--apply` 를 주기 전까지 **payload 만 출력**하고 실제 Jira/
Confluence 를 변경하지 않습니다.

- `jira add-worklog`, `jira update-worklog`
- `jira create-issue`, `jira add-work-item`
- `jira update-issue`, `jira transition`, `jira delete-issue`, `jira attach`
- `jira comment`
- `conf create-page`, `conf update-page`, `conf delete-page`

```powershell
# 1) 먼저 dry-run 으로 payload 확인
& .\.venv\Scripts\python.exe atlassian_cli.py jira add-worklog A05BBPL-88 --time 1h --comment "설계 검토"

# 2) 확인 후 실제 반영
& .\.venv\Scripts\python.exe atlassian_cli.py jira add-worklog A05BBPL-88 --time 1h --comment "설계 검토" --apply
```

반대로 **로컬 파일 생성**은 `--apply` 없이 즉시 수행됩니다.

- `jira weekly-draft` → `output/<날짜>.xlsx`
- `conf export` → `weekly/output/*.md` 또는 `*.pptx`
- `auth set` → `jira_api_email.txt`, `jira_api_token.txt`
- `config font-scale` → `ui_prefs.json`

### 2.2 출력과 종료 코드

- `--json` 은 **전역 옵션**이므로 하위 명령 앞에 둡니다.
  ```powershell
  & .\.venv\Scripts\python.exe atlassian_cli.py --json jira daily --date 2026-12-04 --user me
  ```
- `--json` 사용 시 stdout 은 순수 JSON, 경고는 stderr 로 나갑니다.
- 종료 코드:

| 코드 | 의미 |
| :---: | :--- |
| `0` | 성공 |
| `1` | API 오류, 일부 내보내기 실패, `--strict` 위반, 상태 전이 실패, 파일 저장 실패 |
| `2` | 설정/입력 오류 (자격증명 없음, 날짜 형식 오류, 잘못된 옵션) |
| `130` | `Ctrl+C` 중단 |

- `jira daily --strict` 는 합계가 8.00~9.00시간을 벗어나거나 시작 시간이
  중복되면 종료 코드 1을 반환합니다. 자동 점검에 유용합니다.

### 2.3 날짜와 대상자

- `--date` 는 `YYYY-MM-DD` (예: `2026-12-04`). 생략하면 오늘입니다.
- `--user` 는 다음 중 하나입니다.
  - `me` (기본값, 현재 로그인 사용자)
  - 이메일 (`hong@example.com`)
  - accountId (`5b10...`, `712020:....-....`)
  - 표시 이름의 일부 (`김동호`) — 여러 명이면 이메일/accountId 로 지정
- 대상자가 애매하면 `jira users --query <이름>` 으로 accountId 를 확인합니다.

### 2.4 `--started` 형식

`jira add-worklog` / `jira update-worklog` 의 `--started` 는 아래 형식을
받아 Jira 표준(`2026-12-04T09:00:00.000+0900`)으로 자동 변환합니다.

| 입력 예 | 해석 |
| :--- | :--- |
| `2026-12-04T09:00:00.000+0900` | Jira 기본 형식 |
| `2026-12-04T09:00:00+09:00` | ISO8601 |
| `2026-12-04T09:00:00Z` | UTC |
| `2026-12-04 09:00` | 로컬 시간대 |
| `2026-12-04(금) 09:00` | GUI 표시형 그대로 복사/붙여넣기 가능 |
| `2026-12-04` | 그날 00:00 |
| `now` / `today` | 현재 시각 / 오늘 00:00 |

`--started` 를 생략하면 Jira 서버가 현재 시각으로 기록합니다. GUI의
`Log Work` 팝업은 항상 로컬 현재 시각을 명시적으로 보내므로, GUI와 완전히
같은 값을 원하면 `--started now` 를 지정하세요.

---

## 3. GUI 기능 → CLI 명령 대응표

| GUI 동작 (`main.py` / `weekly/weekly.py`) | CLI 명령 |
| :--- | :--- |
| 최초 인증 설정 (`Jira Member Adder`) | `auth status`, `auth set --email ...` |
| 대상자 드롭다운 | `jira users` |
| 조회날짜 선택 + 대상자 선택 + **조회** | `jira daily --date <날짜> --user <대상>` |
| Issue Key 더블클릭 → 이슈 상세 | `jira issue <KEY>` |
| Started / TimeSpent / Comment 더블클릭 수정 | `jira update-worklog <KEY> --worklog-id <ID> ...` |
| **워크로그추가** (Space → Column → Work Item → Log Work) | `jira search` 로 이슈 확인 후 `jira add-worklog <KEY> --time ...` |
| **Add Work Item** (Reporter/Assignee 자동, Column 이동) | `jira add-work-item --project ... --summary ... [--column ...]` |
| **주간업무초안** 엑셀 생성 | `jira weekly-draft --date <날짜> --user <대상>` |
| Weekly: Space 목록 / Space 새로고침 | `conf spaces` |
| Weekly: 블로그 목록 | `conf blogposts --space <KEY>` |
| Weekly: 선택 블로그 MD 저장 | `conf export --id <ID> --format md` |
| Weekly: 전체 블로그 MD 저장 | `conf export --space <KEY> --all --format md` |
| Weekly: 선택 블로그 PPTX 저장 | `conf export --id <ID> --format pptx` |
| Weekly: 출력폴더 열기 | `conf open-output` |
| 글자 크기 콤보박스 (80~250%) | `config font-scale <퍼센트>` |

> GUI의 `Weekly` 버튼은 `weekly/weekly.py` GUI를 띄우지만, CLI는 같은
> 변환 함수(`confluence_storage_to_md`, `_create_post_pptx`)를 직접 호출해
> **GUI 없이 동일한 MD/PPTX**를 만듭니다.

---

## 4. 자주 쓰는 명령

모든 예시는 프로젝트 루트에서 실행한다고 가정합니다.
`$PY` 를 쓰면 명령이 짧아집니다.

```powershell
$PY = "D:\github\JIRA_WORKLOG\.venv\Scripts\python.exe"
cd D:\github\JIRA_WORKLOG
```

### 4.1 인증 확인/설정

```powershell
# 저장된 인증 파일과 실제 연결 상태 확인 (토큰은 표시되지 않음)
& $PY atlassian_cli.py auth status

# 이메일/토큰 저장 — 저장 전에 Jira 연결을 검증한다.
& $PY atlassian_cli.py auth set --email "you@example.com"
# 위 명령은 토큰을 안전하게 입력받는다. 자동화에서는 --token 을 쓸 수 있지만
# 셸 히스토리에 남을 수 있으므로 환경변수/프롬프트 사용을 권장한다.
```

`auth set` 성공 시 `jira_api_email.txt` / `jira_api_token.txt` 가 갱신됩니다.
실패하면 기존 파일은 그대로 유지됩니다.

### 4.2 일일 Worklog 조회

```powershell
# 오늘, 내 계정
& $PY atlassian_cli.py jira daily

# 특정 날짜/대상자
& $PY atlassian_cli.py jira daily --date 2026-12-03 --user me

# 이름 일부로 대상자 지정
& $PY atlassian_cli.py jira daily --date 2026-12-03 --user "김동호"

# 자동 점검: 8~9시간/중복 시작이 아니면 종료 코드 1
& $PY atlassian_cli.py jira daily --date 2026-12-03 --user me --strict

# 기계 판독용 JSON
& $PY atlassian_cli.py --json jira daily --date 2026-12-03 --user me
```

출력에는 GUI와 같은 `ISSUE / WORKLOG / STARTED / SPENT / AUTHOR / COMMENT`
와 중복 표시(`FLAG=중복`), `전체합계시간` 이 포함됩니다. 행은 시작 시간순으로
정렬됩니다.

### 4.3 Worklog 수정 (GUI 더블클릭과 동일)

GUI에서 Started / TimeSpent / Comment 를 바꾸는 것과 같습니다.
`worklog-id` 는 `jira daily` 또는 `jira worklogs <KEY>` 출력에서 확인합니다.

```powershell
# TimeSpent 수정
& $PY atlassian_cli.py jira update-worklog A05BBPL-88 --worklog-id 86067 --time 2h --apply

# Comment 수정
& $PY atlassian_cli.py jira update-worklog A05BBPL-88 --worklog-id 86067 --comment "회의 및 정리" --apply

# Started 수정 (GUI 달력/시간 선택 대신 문자열 지정)
& $PY atlassian_cli.py jira update-worklog A05BBPL-88 --worklog-id 86067 --started "2026-12-03 16:00" --apply
```

먼저 `--apply` 없이 실행해 payload 를 확인하는 습관을 권장합니다.

### 4.4 Worklog / Work Item 추가

GUI의 **워크로그추가**는 Space → Column → Work Item 을 고르지만, CLI는
대상 이슈 키를 직접 지정합니다. 이슈를 먼저 찾으려면 `jira search` 를
사용합니다.

```powershell
# 이슈 찾기
& $PY atlassian_cli.py jira search --jql "project = A10ETC AND status = 'In Progress' ORDER BY updated DESC" --limit 20

# Worklog 추가 (기본 dry-run)
& $PY atlassian_cli.py jira add-worklog A05BBPL-88 --time 1h --comment "설계 검토" --started "2026-12-04 09:00"
& $PY atlassian_cli.py jira add-worklog A05BBPL-88 --time 1h --comment "설계 검토" --started "2026-12-04 09:00" --apply
```

**Add Work Item** (GUI의 `Add Work Item`) — Reporter/Assignee 는 기본적으로
현재 로그인 사용자, 시작일은 오늘입니다.

```powershell
# 먼저 dry-run
& $PY atlassian_cli.py jira add-work-item --project A10ETC --summary "[CLI] 신규 작업" --column "In Progress"

# 실제 생성 + 상태 전이
& $PY atlassian_cli.py jira add-work-item --project A10ETC --summary "[CLI] 신규 작업" --column "In Progress" --apply

# Reporter/Assignee 를 명시하거나 생략
& $PY atlassian_cli.py jira add-work-item --project A10ETC --summary "[CLI] 신규 작업" --assignee "other@example.com" --reporter none --apply
```

`--column` 은 생성 후 이동할 **실제 상태명**입니다. 보드 Column 이름과
상태명이 다를 수 있으므로, 애매하면 `jira createmeta --project <KEY>` 또는
Jira 화면에서 상태명을 확인하세요. 상태 전이에 실패해도 Work Item 생성
자체는 유지되며, CLI는 경고와 함께 종료 코드 `1` 을 반환합니다.

### 4.5 주간업무초안 엑셀 (GUI `주간업무초안`)

```powershell
# 기준 날짜가 속한 주(금주) + 다음 주를 집계해 output/<날짜>.xlsx 생성
& $PY atlassian_cli.py jira weekly-draft --date 2026-12-04 --user me

# 저장하지 않고 내용만 확인
& $PY atlassian_cli.py jira weekly-draft --date 2026-12-04 --user me --dry-run

# 생성 직후 엑셀 열기
& $PY atlassian_cli.py jira weekly-draft --date 2026-12-04 --user me --open

# 저장 위치 변경
& $PY atlassian_cli.py jira weekly-draft --date 2026-12-04 --user me --output-dir "D:\temp\weekly"
```

- 컬럼: `주차 | 업무내용 | 작업날짜 | 작성자`
- 금주는 `MM/DD 완료`, 다음주는 `MM/DD 목표`
- 업무내용 기준 정렬, 열 너비 자동 조정 — GUI와 동일
- 행이 0건이어도 헤더만 있는 엑셀을 생성합니다.

### 4.6 Confluence Weekly 내보내기 (GUI `Weekly`)

```powershell
# Space / 블로그 목록
& $PY atlassian_cli.py conf spaces --limit 20
& $PY atlassian_cli.py conf blogposts --space mech --limit 20

# 선택한 블로그 1개를 MD로
& $PY atlassian_cli.py conf export --id 117768713 --format md

# 여러 개 선택
& $PY atlassian_cli.py conf export --id 117768713 --id 117309530 --format md

# Space 전체 블로그를 MD로 (기본 전체, --limit 으로 제한 가능)
& $PY atlassian_cli.py conf export --space mech --all --format md

# PPTX로 저장 (A4 가로/표 서식 — GUI와 동일)
& $PY atlassian_cli.py conf export --id 117768713 --format pptx

# 저장 직후 파일 열기
& $PY atlassian_cli.py conf export --space mech --all --format md --open

# 출력 폴더 열기
& $PY atlassian_cli.py conf open-output
```

기본 저장 위치는 `weekly/output/` 입니다. `--output-dir` 로 변경할 수
있습니다.

### 4.7 글자 크기 설정 (GUI `글자 크기`)

CLI 자체 화면에는 영향이 없지만, GUI가 읽는 `ui_prefs.json` 을 동일하게
관리합니다. GUI를 다시 실행하면 적용됩니다.

```powershell
& $PY atlassian_cli.py config show
& $PY atlassian_cli.py config font-scale 150
& $PY atlassian_cli.py config font-scale 120%
```

허용 범위는 80~250% 입니다. 그 밖의 값은 오류(종료 코드 2)입니다.

---

## 5. 전체 명령 레퍼런스

### 5.1 공통

| 명령 | 설명 |
| :--- | :--- |
| `health` | 인증/도달/쓰기 권한 일괄 점검 |
| `whoami` | 현재 인증 사용자 |
| `auth status` | 인증 파일 존재 여부 + 실제 연결 확인 |
| `auth set --email <E> [--token <T>]` | 저장 전 검증 후 인증 파일 갱신 |
| `config show` | `ui_prefs.json` / 글자 크기 확인 |
| `config font-scale [<퍼센트>]` | 글자 크기 저장 (생략 시 현재 값) |

### 5.2 Jira

| 명령 | 설명 |
| :--- | :--- |
| `jira users [--query <Q>] [--limit N] [--all-accounts]` | 사용자 목록 |
| `jira daily [--date D] [--user U] [--strict]` | 일일 Worklog 조회 |
| `jira weekly-draft [--date D] [--user U] [--output-dir DIR] [--dry-run] [--open]` | 주간업무초안 엑셀 |
| `jira add-work-item --project K --summary S [...] [--apply]` | Work Item 생성(+상태 전이) |
| `jira projects [--limit N] [--query Q]` | 프로젝트 목록 |
| `jira search --jql "<JQL>" [--limit N] [--fields a,b] [--all]` | JQL 검색 |
| `jira issue <KEY>` | 이슈 상세 |
| `jira worklogs <KEY>` | 이슈의 Worklog 목록 |
| `jira add-worklog <KEY> --time T [--comment C] [--started S] [--apply]` | Worklog 추가 |
| `jira update-worklog <KEY> --worklog-id ID [--time T] [--comment C] [--started S] [--apply]` | Worklog 수정 |
| `jira comments <KEY>` | 코멘트 목록 |
| `jira comment <KEY> --text T [--apply]` | 코멘트 추가 |
| `jira create-issue --project K --summary S [...] [--apply]` | 이슈 생성 (저수준) |
| `jira update-issue <KEY> [...] [--apply]` | 이슈 필드 수정 |
| `jira transition <KEY> --to "상태명[,상태명]" [--comment C] [--apply]` | 상태 전이 |
| `jira delete-issue <KEY> [--subtasks] [--apply]` | 이슈 삭제 |
| `jira attach <KEY> --file <PATH> [--apply]` | 첨부 업로드 |
| `jira permissions [--project K] [--permissions a,b]` | 권한 확인 |
| `jira createmeta [--project K] [--limit N]` | 생성 가능 유형/필수 필드 |
| `jira boards [--limit N]` / `jira sprints --board ID [--state ...]` | 보드/스프린트 |

`jira create-issue` 의 주요 옵션:
`--type`(기본 `작업`), `--description`, `--assignee`, `--reporter`,
`--start`, `--due`, `--labels`, `--parent`.

`jira add-work-item` 의 주요 옵션:
`--type`, `--description`, `--assignee`, `--reporter`, `--start`, `--due`,
`--labels`, `--parent`, `--column`, `--apply`.

### 5.3 Confluence

| 명령 | 설명 |
| :--- | :--- |
| `conf spaces [--limit N] [--type global/personal/all]` | Space 목록 |
| `conf blogposts --space <KEY> [--limit N]` | 블로그 목록 |
| `conf export (--id ID ... 또는 --space K --all) [--format md/pptx] [--output-dir DIR] [--limit N] [--open]` | MD/PPTX 내보내기 |
| `conf open-output [--dir DIR]` | 출력 폴더 열기 |
| `conf search --cql "<CQL>" [--limit N] [--all]` | CQL 검색 |
| `conf page <ID> [--no-body] [--body-chars N]` | 페이지 조회 |
| `conf page-by-title --space K --title T` | 제목으로 페이지 조회 |
| `conf children <ID> [--limit N]` | 하위 페이지 |
| `conf create-page --space K --title T (--body H 또는 --body-file F) [--parent ID] [--apply]` | 페이지 생성 |
| `conf update-page --id ID --title T (--body H 또는 --body-file F) [--version-comment C] [--apply]` | 페이지 수정 |
| `conf delete-page --id ID [--apply]` | 페이지 삭제 |
| `conf download --path <_links.download> --dest <PATH>` | 첨부/리소스 다운로드 |

---

## 6. 자동화 예시

### 6.1 매일 퇴근 전 8~9시간 점검 (PowerShell)

```powershell
$PY = "D:\github\JIRA_WORKLOG\.venv\Scripts\python.exe"
& $PY atlassian_cli.py jira daily --date (Get-Date -Format "yyyy-MM-dd") --user me --strict
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Worklog 합계/중복을 확인하세요."
}
```

### 6.2 주간업무초안을 매주 금요일 생성

```powershell
$PY = "D:\github\JIRA_WORKLOG\.venv\Scripts\python.exe"
& $PY atlassian_cli.py jira weekly-draft --date (Get-Date -Format "yyyy-MM-dd") --user me --output-dir "D:\reports"
```

### 6.3 JSON 으로 합계만 추출

```powershell
$json = & $PY atlassian_cli.py --json jira daily --date 2026-12-03 --user me | ConvertFrom-Json
$json.total_hours
$json.in_range
$json.duplicate_started
```

### 6.4 Confluence 주간보고 전체를 PPTX로 백업

```powershell
& $PY atlassian_cli.py conf export --space mech --all --format pptx --limit 50
```

---

## 7. GUI와의 차이/주의사항

| 항목 | GUI | CLI |
| :--- | :--- | :--- |
| 주간업무초안 저장 후 열기 | 자동으로 엑셀 열기 | 기본은 열지 않음, `--open` |
| Confluence 내보내기 후 열기 | 자동으로 VS Code/PowerPoint 열기 | 기본은 열지 않음, `--open` |
| 워크로그추가 대상 선택 | Space/Column/Work Item 검색 팝업 | `jira search` 로 이슈 키 확인 후 `jira add-worklog` |
| Started 수정 | 달력/시간 선택 팝업 | `--started` 문자열 (GUI 표시형도 허용) |
| 저장 위치 | 실행 위치 기준 `output/` | 기본은 **프로젝트 루트** `output/` (`--output-dir` 로 변경) |
| 화면 피드백 | 색상/깜빡임/메시지박스 | 표, 경고(stderr), 종료 코드 |

> [!WARNING]
> * `--apply` 는 실제 Jira/Confluence 를 변경합니다. 먼저 dry-run 으로
>   payload 를 확인하세요.
> * `jira delete-issue` / `conf delete-page` 는 되돌릴 수 없습니다. 프로젝트
>   삭제 권한과 대상을 반드시 확인하세요.
> * 토큰은 `jira_api_token.txt` 에 평문 저장됩니다. Git/공유 폴더에
>   노출하지 마세요. CLI는 어떤 출력에도 토큰을 남기지 않습니다.

---

## 8. 문제 해결

| 증상 | 해결 |
| :--- | :--- |
| `ModuleNotFoundError: requests` | `.venv\Scripts\python.exe` 로 실행하거나 `uv sync` |
| 한글이 깨짐 | CLI가 UTF-8로 출력을 재설정합니다. Windows Terminal/PowerShell 7 사용 권장. 그래도 깨지면 `chcp 65001` |
| `[설정 오류] 자격증명을 찾을 수 없습니다` | `auth set --email ...` 로 최초 설정 |
| `HTTP 401` | 토큰 만료/오타. `auth set` 으로 재설정 |
| `jira users` 결과가 0명 | 기본은 활성 `atlassian` 계정만 표시. `--all-accounts` 또는 `--query` 사용 |
| `--user` 가 여러 명과 일치 | 이메일 또는 accountId 로 지정 |
| 주간초안이 느림 | 해당 주에 Worklog가 있는 이슈를 모두 조회합니다. `--date` 범위를 확인 |
| PPTX 생성 실패 | `python-pptx` 설치 확인 (`uv sync`) |
| `--open` 이 실패 | 원격/헤드리스 환경에서는 열 수 없습니다. 파일 경로를 직접 여세요 |

---

## 9. 검증

네트워크 없이 날짜 계산/행 생성/엑셀 저장/파서를 검증하는 테스트:

```powershell
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

실제 Jira/Confluence 읽기·쓰기 왕복 검증(별도):

```powershell
& .\.venv\Scripts\python.exe atlassian_selftest.py --project A10ETC --skip-confluence
```
