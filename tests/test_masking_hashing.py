import pytest

from app.core.hashing import author_key, body_hash
from app.core.masking import UnsafePayloadError, assert_safe_payload, mask_text


def test_mask_text_hides_identifiers() -> None:
    raw = (
        "여기 봐 https://example.com/a?b=1 www.test.kr 메일 foo.bar@mail.co.kr "
        "번호 010-1234-5678 채널 UCabcdefghijklmnopqrstuv @홍길동 님"
    )
    masked = mask_text(raw)
    for token in ["[URL]", "[EMAIL]", "[PHONE]", "[ID]", "[MENTION]"]:
        assert token in masked
    for leak in ["example.com", "test.kr", "mail.co.kr", "1234", "UCabc", "홍길동"]:
        assert leak not in masked
    assert_safe_payload(masked)


def test_assert_safe_payload_blocks_urls() -> None:
    with pytest.raises(UnsafePayloadError):
        assert_safe_payload("본문", "https://www.youtube.com/watch?v=abc")


def test_body_hash_ignores_whitespace_differences() -> None:
    assert body_hash("좋아요  진짜\n") == body_hash(" 좋아요 진짜")
    assert body_hash("좋아요") != body_hash("싫어요")


def test_author_key_is_keyed_hmac() -> None:
    a = author_key("youtube", "UC123", secret="s1")
    assert a == author_key("youtube", "UC123", secret="s1")
    assert a != author_key("youtube", "UC123", secret="s2")  # 키가 다르면 대입 공격 불가
    assert a != author_key("dc", "UC123", secret="s1")  # 플랫폼별로 분리
    assert author_key("youtube", None) is None
    assert "UC123" not in a
