"""CLI 공용 출력 헬퍼.

``atlassian_cli.py`` 와 ``worklog_cli.py`` 가 같은 표/JSON/dry-run 출력
형식을 쓰도록 분리한 모듈이다. 화면 폭은 한글 등 넓은 문자를 2칸으로
근사 계산한다.
"""
from __future__ import annotations

import json
import sys
from typing import Any, Sequence


def out_json(data: Any) -> None:
    """원본 구조를 UTF-8 JSON 으로 출력한다."""
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def warn(message: str) -> None:
    """진단 메시지를 stderr 로 보낸다 (``--json`` 출력 순수성 유지)."""
    try:
        sys.stdout.flush()
    except Exception:
        pass
    print(message, file=sys.stderr, flush=True)


def truncate(text: Any, width: int) -> str:
    """표시 폭 기준으로 문자열을 자르고 말줄임표를 붙인다."""
    s = "" if text is None else str(text)
    return s if len(s) <= width else s[: width - 1] + "…"


def out_rows(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    """고정폭 표로 출력한다 (한글 표시폭은 단순 근사)."""

    def w(s: Any) -> int:
        return sum(2 if ord(c) > 0x2E80 else 1 for c in str(s))

    widths = [w(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            if i < len(widths):
                widths[i] = max(widths[i], w(cell))

    def pad(s: Any, width: int) -> str:
        return str(s) + " " * max(0, width - w(s))

    print("  ".join(pad(h, widths[i]) for i, h in enumerate(headers)))
    print("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        print("  ".join(pad(c, widths[i]) for i, c in enumerate(row)))


def print_result(result: dict, *, as_json: bool) -> None:
    """쓰기 명령의 dry-run/실행 결과를 일관된 형식으로 출력한다."""
    if as_json:
        out_json(result)
        return
    if result.get("dry_run"):
        print("[DRY-RUN] 실제 변경 없음 — 실행하려면 --apply 를 추가하세요.")
        print(f"{result.get('method')} {result.get('url')}")
        out_json(result.get("payload"))
        return
    out_json(result)


# 이전 버전과의 호환: atlassian_cli.py 가 밑줄 이름을 쓰던 곳이 있다.
_truncate = truncate
