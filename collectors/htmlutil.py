"""HTML 어댑터 공통 도구: 텍스트 추출, 한국 시간 해석."""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from selectolax.lexbor import LexborHTMLParser, LexborNode

KST = ZoneInfo("Asia/Seoul")
_WS = re.compile(r"[ \t\r\f\v]+")
_NL = re.compile(r"\n\s*\n+")


def parse(html: str) -> LexborHTMLParser:
    return LexborHTMLParser(html)


def text_of(node: LexborNode | None) -> str:
    """줄바꿈(<br>, 블록)은 살리고 공백은 하나로 줄인 텍스트."""
    if node is None:
        return ""
    for br in node.css("br"):
        br.replace_with("\n")
    raw = node.text(separator="", strip=False)
    lines = [_WS.sub(" ", ln).strip() for ln in raw.split("\n")]
    return _NL.sub("\n\n", "\n".join(lines)).strip()


def meta(tree: LexborHTMLParser, prop: str) -> str | None:
    node = tree.css_first(f'meta[property="{prop}"]') or tree.css_first(f'meta[name="{prop}"]')
    return node.attributes.get("content") if node else None


def now_kst() -> datetime:
    return datetime.now(KST)


def parse_kst(value: str, now: datetime | None = None) -> datetime | None:
    """게시판에서 흔한 시간 표기를 한국 시간으로 해석한다.

    2026-12-19 08:48:12 / 2026.12.19 (09:07:42) / 26.12.19 09:08 / 2026.12.18 / 26.12.18 /
    26/12/18 / 12.18 / 09:11 (오늘)
    """
    v = value.strip().replace("(", " ").replace(")", " ")
    v = _WS.sub(" ", v).strip()
    now = now or now_kst()
    m = re.fullmatch(
        r"(\d{2,4})[-./](\d{1,2})[-./](\d{1,2})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", v
    )
    if m:
        y = int(m[1])
        y = y + 2000 if y < 100 else y
        return datetime(
            y, int(m[2]), int(m[3]), int(m[4] or 0), int(m[5] or 0), int(m[6] or 0), tzinfo=KST
        )
    m = re.fullmatch(r"(\d{1,2})[-./](\d{1,2})", v)
    if m:
        d = datetime(now.year, int(m[1]), int(m[2]), tzinfo=KST)
        return d.replace(year=now.year - 1) if d > now + timedelta(days=1) else d
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", v)
    if m:
        d = now.replace(hour=int(m[1]), minute=int(m[2]), second=int(m[3] or 0), microsecond=0)
        return d - timedelta(days=1) if d > now + timedelta(minutes=5) else d
    return None
