"""프롬프트 파일 로드와 렌더링 (prompts/<version>/)."""

import json
from functools import lru_cache
from typing import get_args

from app.core.config import settings
from classifiers.base import BatchResult, Context, Emotion, LegalFlag, Polarity


@lru_cache
def _load(version: str, name: str) -> str:
    return (settings.PROMPTS_DIR / version / f"{name}.md").read_text(encoding="utf-8")


def system_prompt(version: str) -> str:
    return _load(version, "system")


def user_prompt(version: str, items: list[str], context: Context) -> str:
    # 댓글은 JSON 배열로 넣는다: 줄바꿈·따옴표가 섞여도 경계가 무너지지 않는다
    comments = json.dumps(
        [{"idx": i, "text": t} for i, t in enumerate(items)], ensure_ascii=False, indent=0
    )
    return _load(version, "user").format(
        platform=context.platform, context=context.text or "(없음)", comments=comments
    )


def output_json_schema() -> dict:
    """json_schema 모드용 스키마. Pydantic 모델에서 자동 생성한다."""
    return BatchResult.model_json_schema()


def strict_output_schema() -> dict:
    """엄격 스키마를 요구하는 공급자(Claude 구조화 출력, Ollama format)용.

    숫자 범위(intensity 1~3, confidence 0~1)는 enum·Pydantic 검사로 맡긴다
    (구조화 출력이 minimum/maximum 을 지원하지 않는 공급자가 있어서).
    """

    def nullable(schema: dict) -> dict:
        return {"anyOf": [schema, {"type": "null"}]}

    emotion = {"type": "string", "enum": list(get_args(Emotion))}
    row = {
        "type": "object",
        "properties": {
            "idx": {"type": "integer"},
            "polarity": {"type": "string", "enum": list(get_args(Polarity))},
            "emotions": {"type": "array", "items": emotion},
            "primary": nullable(emotion),
            "intensity": {"type": "integer", "enum": [1, 2, 3]},
            "legal_flag": nullable({"type": "string", "enum": list(get_args(LegalFlag))}),
            "legal_reason": nullable({"type": "string"}),
            "confidence": {"type": "number"},
        },
        "required": [
            "idx",
            "polarity",
            "emotions",
            "primary",
            "intensity",
            "legal_flag",
            "legal_reason",
            "confidence",
        ],  # fmt: skip
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {"results": {"type": "array", "items": row}},
        "required": ["results"],
        "additionalProperties": False,
    }
