"""분류기 공통 타입 (설계서 6.3, 7.1)."""

from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import BaseModel, Field, model_validator

POSITIVE = ("기쁨", "감동", "감사", "응원", "칭찬", "기대", "공감", "안도")
NEGATIVE = ("분노", "혐오", "실망", "슬픔", "불안", "불신", "조롱", "불만", "피로", "위협")

Polarity = Literal["긍정", "부정", "중립"]
Emotion = Literal[
    "기쁨", "감동", "감사", "응원", "칭찬", "기대", "공감", "안도",
    "분노", "혐오", "실망", "슬픔", "불안", "불신", "조롱", "불만", "피로", "위협",
]  # fmt: skip
LegalFlag = Literal["모욕", "명예훼손_의심", "협박", "성적_비하", "개인정보_노출"]


class Result(BaseModel):
    """댓글 1건의 판정. LLM 응답은 반드시 이 모델로 검사한 뒤 저장한다."""

    idx: int
    polarity: Polarity
    emotions: list[Emotion] = Field(default_factory=list)
    primary: Emotion | None = None
    intensity: int = Field(ge=1, le=3)
    legal_flag: LegalFlag | None = None
    legal_reason: str | None = None
    confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _consistency(self) -> "Result":
        # 중립이면 감정 없음, primary 는 emotions 안에 있어야 한다
        if self.polarity == "중립":
            self.emotions, self.primary = [], None
        elif self.primary is not None and self.primary not in self.emotions:
            self.emotions = [self.primary, *self.emotions]
        elif self.primary is None and self.emotions:
            self.primary = self.emotions[0]
        if self.legal_flag is None:
            self.legal_reason = None
        return self


class BatchResult(BaseModel):
    results: list[Result]


@dataclass(slots=True)
class Item:
    """분류 대상 1건. key 는 내부 식별용이고 외부로 보내지 않는다."""

    key: tuple[int, int]  # (comment_id, version)
    text: str


@dataclass(slots=True)
class Context:
    platform: str
    text: str


@dataclass(slots=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None
    model_version: str | None = None
    # 폴백 체인에서 실제로 처리한 공급자·모델 (단일 분류기면 비어 있다)
    provider: str | None = None
    model: str | None = None
    cost_usd: float | None = None  # 유료 공급자만 (단가표 기준 추정)


@dataclass(slots=True)
class CallResult:
    """공급자 호출 1회의 결과. results 는 idx 기준이며 일부가 빠져 있을 수 있다."""

    results: dict[int, Result] = field(default_factory=dict)
    blocked: bool = False
    usage: Usage = field(default_factory=Usage)


class ClassifierError(Exception):
    """재시도해도 같은 결과가 예상되는 오류 (인증 실패, 잘못된 요청 등)."""


class TooLargeError(ClassifierError):
    """요청 하나가 이 모델의 한도보다 크다 (413). 더 작게 보내거나 다른 모델을 쓰면 된다."""


class RateLimitedError(ClassifierError):
    """429 등 한도 초과. 잠시 후 재시도하거나 폴백한다."""


class Classifier(Protocol):
    provider: str
    model: str

    async def classify_batch(self, items: list[str], context: Context) -> CallResult:
        """items 의 순번이 idx 가 된다. 텍스트는 이미 마스킹되어 있어야 한다."""
        ...
