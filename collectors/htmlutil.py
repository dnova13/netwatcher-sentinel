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


_AGO = re.compile(r"(\d+)\s*(초|분|시간|일|주|개월|달|년)\s*전")
_AGO_EN = re.compile(r"\b(\d+|an?)\s+(second|minute|hour|day|week|month|year)s?\s+ago\b", re.I)
_EN_UNIT = {"second": "초", "minute": "분", "hour": "시간", "day": "일", "week": "주",
            "month": "개월", "year": "년"}  # fmt: skip
_AGO_UNIT = {
    "초": timedelta(seconds=1),
    "분": timedelta(minutes=1),
    "시간": timedelta(hours=1),
    "일": timedelta(days=1),
    "주": timedelta(weeks=1),
    "개월": timedelta(days=30),
    "달": timedelta(days=30),
    "년": timedelta(days=365),
}
_KOREAN = re.compile(
    r"(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일(?:\s*(오전|오후)?\s*(\d{1,2})(?::|시\s*)(\d{1,2})?)?"
)
_AMPM = re.compile(r"(\d{2,4}[-./]\s*\d{1,2}[-./]\s*\d{1,2})\.?\s*(오전|오후)\s*(\d{1,2}):(\d{2})")


def _hour(ampm: str | None, hour: int) -> int:
    if ampm == "오후" and hour < 12:
        return hour + 12
    return 0 if ampm == "오전" and hour == 12 else hour


def parse_loose(value: str, now: datetime | None = None) -> datetime | None:
    """처음 보는 사이트의 시간 표기: parse_kst + ISO, '3시간 전', '12월 19일 오후 3:20'."""
    v = _WS.sub(" ", value).strip()
    if not v or len(v) > 60:
        return None
    now = now or now_kst()
    try:
        if found := parse_kst(v, now):
            return found
        if v in ("방금", "방금 전", "조금 전"):
            return now
        if m := _AGO.search(v):
            return now - int(m[1]) * _AGO_UNIT[m[2]]
        if m := _AGO_EN.search(v):
            n = int(m[1]) if m[1].isdigit() else 1
            return now - n * _AGO_UNIT[_EN_UNIT[m[2].lower()]]
        if m := re.match(r"\d{4}-\d{2}-\d{2}T\S+", v):
            d = datetime.fromisoformat(m[0].replace("Z", "+00:00"))
            return d if d.tzinfo else d.replace(tzinfo=KST)
        if m := _AMPM.search(v):
            day = parse_kst(m[1].replace(" ", ""), now)
            return day and day.replace(hour=_hour(m[2], int(m[3])), minute=int(m[4]))
        if m := _KOREAN.search(v):
            d = datetime(
                int(m[1] or now.year), int(m[2]), int(m[3]),
                _hour(m[4], int(m[5] or 0)), int(m[6] or 0), tzinfo=KST,
            )  # fmt: skip
            return d.replace(year=d.year - 1) if not m[1] and d > now + timedelta(days=1) else d
        # '2026.12.19. 15:20', '작성 2026-12-19 15:20' 처럼 앞뒤에 글자가 붙은 경우
        m = re.search(
            r"(\d{2,4})[-./]\s?(\d{1,2})[-./]\s?(\d{1,2})\.?(?:\s+(\d{1,2}:\d{2}(?::\d{2})?))?", v
        )
        if m:
            return parse_kst(f"{m[1]}-{m[2]}-{m[3]} {m[4] or ''}".strip(), now)
    except (ValueError, OverflowError):
        pass  # 13월 같은 값은 시간이 아니다
    return None
