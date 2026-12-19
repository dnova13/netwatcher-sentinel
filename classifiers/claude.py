"""Claude(Anthropic) 분류기. 공식 anthropic SDK 를 쓴다 (설계서 7.2, 유료).

- 응답 형식은 구조화 출력(output_config.format, JSON 스키마)으로 강제한다
- 생각(thinking)은 모델 기본값(적응형)에 맡기고 깊이는 effort 로 조절한다. 분류는 low 로 충분하다
- 안전 정책으로 거부(refusal)되면 서버 측 폴백("default")이 같은 요청을 다른 모델로 다시 처리한다.
  그래도 거부되면 blocked 로 기록한다
- temperature 는 보내지 않는다 (최신 모델은 받지 않는다)
"""

import time

import anthropic
from anthropic import AsyncAnthropic

from app.core.masking import assert_safe_payload
from classifiers.base import CallResult, ClassifierError, Context, RateLimitedError, Usage
from classifiers.openai_compat import parse_results
from classifiers.prompt import strict_output_schema, system_prompt, user_prompt

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeClassifier:
    def __init__(
        self,
        model: str,
        api_key: str,
        prompt_version: str = "v3",
        effort: str = "low",
        max_output_tokens: int = 16000,
        timeout: float = 120,
        client: AsyncAnthropic | None = None,
    ) -> None:
        if not api_key and client is None:
            raise ClassifierError("anthropic API 키가 설정되지 않았습니다.")
        self.provider = "anthropic"
        self.model = model
        self.prompt_version = prompt_version
        self.effort = effort
        # 적응형 생각이 출력 토큰을 함께 쓰므로 넉넉히 둔다 (모자라면 JSON 이 잘린다)
        self.max_output_tokens = max(max_output_tokens, 16000)
        # 재시도는 상위(배치 처리기·폴백 체인·작업 큐)에서 관리하므로 SDK 재시도는 끈다
        self.client = client or AsyncAnthropic(api_key=api_key, timeout=timeout, max_retries=0)

    async def classify_batch(self, items: list[str], context: Context) -> CallResult:
        system = system_prompt(self.prompt_version)
        user = user_prompt(self.prompt_version, items, context)
        assert_safe_payload(user)  # 외부 전송 직전 마지막 검사

        started = time.perf_counter()
        try:
            resp = await self.client.beta.messages.create(
                model=self.model,
                max_tokens=self.max_output_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={
                    "effort": self.effort,
                    "format": {"type": "json_schema", "schema": strict_output_schema()},
                },
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except (anthropic.RateLimitError, anthropic.OverloadedError) as e:
            raise RateLimitedError("anthropic 한도 초과") from e
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
            raise ClassifierError("anthropic 인증 실패") from e
        except anthropic.BadRequestError as e:
            raise ClassifierError(f"anthropic 잘못된 요청: {e.message}") from e
        except (anthropic.APIConnectionError, anthropic.InternalServerError) as e:
            raise RateLimitedError("anthropic 일시 장애") from e
        except anthropic.APIStatusError as e:
            raise ClassifierError(f"anthropic 오류 HTTP {e.status_code}") from e

        usage = Usage(
            input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens,
            latency_ms=int((time.perf_counter() - started) * 1000),
            model_version=resp.model,  # 폴백이 처리했으면 그 모델 이름이 온다
        )
        if resp.stop_reason == "refusal":
            return CallResult(blocked=True, usage=usage)
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            results = parse_results(text, len(items))
        except ValueError:
            results = {}  # max_tokens 로 잘린 경우 등: 빠진 항목은 배치 처리기가 1건씩 다시 묻는다
        return CallResult(results=results, usage=usage)
