"""자동으로 읽어도 되는 사이트와 다시 읽는 간격."""

from datetime import datetime, timedelta

# 사용자가 누를 때만 읽기로 한 사이트 (DC 이용약관 제16조가 동의 없는 크롤링을 금지한다)
MANUAL_ONLY = {"dc": "DC인사이드는 자동으로 수집하지 않습니다. 필요할 때 직접 분석해 주세요."}

MIN_INTERVAL = timedelta(hours=1)  # 사용자가 더 짧게 정해도 이보다 자주 읽지 않는다


def refusal(platform: str) -> str | None:
    """자동 수집을 하지 않는 사이트면 그 이유."""
    return MANUAL_ONLY.get(platform)


def clamp(interval: timedelta) -> timedelta:
    return max(interval, MIN_INTERVAL)


def next_interval(base: timedelta, posted_at: datetime | None, now: datetime) -> timedelta | None:
    """오래된 글일수록 길게, 60일이 지나면 감시 중단(None). 게시판은 작성일이 없어 기본 간격."""
    base = clamp(base)
    if posted_at is None:
        return base
    age = now - posted_at
    if age > timedelta(days=60):
        return None
    if age > timedelta(days=14):
        return max(base, timedelta(hours=6))
    return base
