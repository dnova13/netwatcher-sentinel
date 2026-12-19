"""외부 LLM 전송 전 마스킹과 전송 금지 검사 (설계서 2장 원칙 4, 13장).

외부 모델에는 익명화된 본문과 최소 맥락만 보낸다. 본문 안에 들어 있는 URL, 이메일,
전화번호, @멘션은 가리고, 전송 직전에 남은 식별자 패턴이 있으면 전송을 막는다.
"""

import re

URL_RE = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"(?<!\d)01[016789][-\s.]?\d{3,4}[-\s.]?\d{4}(?!\d)")
MENTION_RE = re.compile(r"(?<![\w@])@[\w.\-가-힣]{2,30}")
# YouTube 채널 ID (UC + 22자), 댓글 ID 형태
YT_CHANNEL_RE = re.compile(r"\bUC[\w-]{22}\b")

_RULES: list[tuple[re.Pattern[str], str]] = [
    (URL_RE, "[URL]"),
    (EMAIL_RE, "[EMAIL]"),
    (PHONE_RE, "[PHONE]"),
    (YT_CHANNEL_RE, "[ID]"),
    (MENTION_RE, "[MENTION]"),
]

_FORBIDDEN: list[re.Pattern[str]] = [URL_RE, EMAIL_RE, PHONE_RE, YT_CHANNEL_RE]


class UnsafePayloadError(ValueError):
    """외부로 보내면 안 되는 식별자가 payload 에 남아 있음."""


def mask_text(text: str) -> str:
    for pattern, token in _RULES:
        text = pattern.sub(token, text)
    return text


def assert_safe_payload(*texts: str) -> None:
    for text in texts:
        for pattern in _FORBIDDEN:
            if pattern.search(text):
                raise UnsafePayloadError(f"전송 금지 패턴 발견: {pattern.pattern}")
