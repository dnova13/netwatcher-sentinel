"""배치 분류 (설계서 6.4).

- 같은 게시글의 댓글을 batch_size 개씩 묶어 한 번에 호출한다.
- 응답에서 빠지거나 형식이 틀린 항목은 1건씩 다시 요청한다.
- 그래도 실패하면 error 로 남긴다 (다음 실행에서 다시 분류 대상이 된다).
"""

import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.core.masking import mask_text
from classifiers.base import (
    Classifier,
    Context,
    Item,
    RateLimitedError,
    Result,
    TooLargeError,
    Usage,
)


@dataclass(slots=True)
class Outcome:
    key: tuple[int, int]
    status: str  # ok | blocked | error
    result: Result | None
    batch_id: uuid.UUID
    usage: Usage
    error: str | None = None


# 호출 직전에 불리는 훅: 예산 확인·차감. False 를 돌려주면 호출하지 않는다
BeforeCall = Callable[[], Awaitable[bool]]


class BudgetExhaustedError(Exception):
    pass


@dataclass(slots=True)
class BatchRun:
    outcomes: list[Outcome]
    # 중간에 멈춘 이유: None(끝까지 처리) | "budget"(일일 한도) | "rate_limited"(429·일시 장애)
    stopped: str | None = None


async def classify_items(
    classifier: Classifier,
    items: list[Item],
    context: Context,
    batch_size: int = 25,
    before_call: BeforeCall | None = None,
) -> BatchRun:
    """한도 초과로 중간에 멈춰도 그때까지 끝난 결과는 돌려준다 (호출자가 저장)."""
    run = BatchRun(outcomes=[])
    try:
        await _classify(classifier, items, context, batch_size, before_call, run.outcomes)
    except BudgetExhaustedError:
        run.stopped = "budget"
    except RateLimitedError:
        run.stopped = "rate_limited"
    return run


async def _classify(
    classifier: Classifier,
    items: list[Item],
    context: Context,
    batch_size: int,
    before_call: BeforeCall | None,
    outcomes: list[Outcome],
) -> None:
    masked_ctx = Context(platform=context.platform, text=mask_text(context.text))

    async def call(chunk: list[Item]):
        if before_call is not None and not await before_call():
            raise BudgetExhaustedError(f"{classifier.provider} 일일 호출 한도 소진")
        return await classifier.classify_batch([mask_text(i.text) for i in chunk], masked_ctx)

    queue = deque(items[i : i + batch_size] for i in range(0, len(items), batch_size))
    while queue:
        chunk = queue.popleft()
        batch_id = uuid.uuid4()
        try:
            res = await call(chunk)
        except TooLargeError as e:
            if len(chunk) == 1:
                outcomes.append(Outcome(chunk[0].key, "error", None, batch_id, Usage(), str(e)))
            else:  # 반으로 나눠 다시 보낸다
                half = len(chunk) // 2
                queue.extendleft([chunk[half:], chunk[:half]])
            continue
        if res.blocked:
            # 배치 전체가 막히면 어떤 댓글 때문인지 알 수 없으므로 1건씩 다시 확인한다
            missing = list(range(len(chunk)))
        else:
            for idx, r in res.results.items():
                outcomes.append(Outcome(chunk[idx].key, "ok", r, batch_id, res.usage))
            missing = [i for i in range(len(chunk)) if i not in res.results]

        for idx in missing:
            item = chunk[idx]
            single_id = uuid.uuid4()
            one = await call([item])
            if one.blocked:
                outcomes.append(Outcome(item.key, "blocked", None, single_id, one.usage))
            elif 0 in one.results:
                r = one.results[0]
                outcomes.append(Outcome(item.key, "ok", r, single_id, one.usage))
            else:
                outcomes.append(
                    Outcome(item.key, "error", None, single_id, one.usage, "응답 형식 오류")
                )
