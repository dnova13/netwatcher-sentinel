"""OpenAI 호환 API 분류기: Groq, OpenRouter, Z.ai, OpenAI 를 base_url 만 바꿔 공용으로 쓴다."""

import json
import time
from typing import Any

import openai
from openai import AsyncOpenAI
from pydantic import ValidationError

from app.core.masking import assert_safe_payload
from classifiers.base import (
    CallResult,
    ClassifierError,
    Context,
    RateLimitedError,
    Result,
    TooLargeError,
    Usage,
)
from classifiers.prompt import output_json_schema, system_prompt, user_prompt


def _extract_json(text: str) -> Any:
    """응답에서 JSON 객체를 꺼낸다. 코드펜스나 앞뒤 설명이 붙어 와도 처리한다."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("\n") + 1 :] if "\n" in text else text
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("JSON 객체가 없습니다.")
    return json.loads(text[start : end + 1])


def parse_results(text: str, n_items: int) -> dict[int, Result]:
    """항목별로 따로 검사한다. 일부가 틀려도 나머지는 살린다 (빠진 idx 는 호출자가 재요청)."""
    data = _extract_json(text)
    rows = data.get("results", []) if isinstance(data, dict) else data
    out: dict[int, Result] = {}
    for row in rows if isinstance(rows, list) else []:
        try:
            r = Result.model_validate(row)
        except ValidationError:
            continue
        if 0 <= r.idx < n_items and r.idx not in out:
            out[r.idx] = r
    return out


class OpenAICompatClassifier:
    def __init__(
        self,
        provider: str,
        model: str,
        base_url: str,
        api_key: str,
        prompt_version: str = "v2",
        response_format: str = "json_object",
        max_output_tokens: int = 6000,
        timeout: float = 60,
        client: AsyncOpenAI | None = None,
        extra_body: dict | None = None,
    ) -> None:
        if not api_key and client is None:
            raise ClassifierError(f"{provider} API 키가 설정되지 않았습니다.")
        self.provider = provider
        self.model = model
        self.prompt_version = prompt_version
        self.response_format = response_format
        self.max_output_tokens = max_output_tokens
        self.extra_body = extra_body
        # 재시도는 상위(배치 처리기/작업 큐)에서 관리하므로 SDK 자체 재시도는 끈다
        self.client = client or AsyncOpenAI(
            base_url=base_url, api_key=api_key, timeout=timeout, max_retries=0
        )

    async def complete(self, system: str, user: str) -> tuple[str, Usage]:
        """분류가 아닌 JSON 질문 1건 (사이트 구조 분석용)."""
        assert_safe_payload(user)
        try:
            resp = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                **self._limits(2000),
                response_format={"type": "json_object"},
                extra_body=self.extra_body,
            )
        except openai.OpenAIError as e:
            raise ClassifierError(f"{self.provider} 호출 실패 ({type(e).__name__})") from e
        usage = Usage(
            input_tokens=getattr(resp.usage, "prompt_tokens", None),
            output_tokens=getattr(resp.usage, "completion_tokens", None),
        )
        return resp.choices[0].message.content or "", usage

    def _limits(self, max_tokens: int) -> dict:
        """OpenAI 의 추론 모델은 max_tokens 와 temperature 를 받지 않는다. 나머지는 기존 방식."""
        if self.provider == "openai":
            return {"max_completion_tokens": max_tokens}
        return {"temperature": 0, "max_tokens": max_tokens}

    def _response_format(self) -> dict:
        if self.response_format == "json_schema":
            return {
                "type": "json_schema",
                "json_schema": {"name": "batch_result", "schema": output_json_schema()},
            }
        return {"type": "json_object"}

    async def classify_batch(self, items: list[str], context: Context) -> CallResult:
        system = system_prompt(self.prompt_version)
        user = user_prompt(self.prompt_version, items, context)
        # 외부 전송 직전 마지막 검사: URL·이메일·전화번호·채널 ID 가 남아 있으면 보내지 않는다
        assert_safe_payload(user)

        started = time.perf_counter()
        try:
            resp = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                **self._limits(self.max_output_tokens),
                response_format=self._response_format(),
                extra_body=self.extra_body,
            )
        except openai.RateLimitError as e:
            raise RateLimitedError(f"{self.provider} 한도 초과") from e
        except (openai.AuthenticationError, openai.PermissionDeniedError) as e:
            raise ClassifierError(f"{self.provider} 인증 실패") from e
        except openai.BadRequestError as e:
            # 안전 필터에 걸린 경우는 차단(blocked)으로 기록하고 합의에서 제외한다
            if "content" in str(e).lower() and "filter" in str(e).lower():
                return CallResult(blocked=True)
            raise ClassifierError(f"{self.provider} 잘못된 요청: {e}") from e
        except (openai.APIConnectionError, openai.APITimeoutError, openai.InternalServerError) as e:
            raise RateLimitedError(f"{self.provider} 일시 장애") from e
        except openai.APIStatusError as e:
            if e.status_code == 413:
                raise TooLargeError(f"{self.provider} 요청이 한도보다 큼") from e
            raise ClassifierError(f"{self.provider} 호출 실패 ({e.status_code})") from e

        latency = int((time.perf_counter() - started) * 1000)
        choice = resp.choices[0]
        usage = Usage(
            input_tokens=getattr(resp.usage, "prompt_tokens", None),
            output_tokens=getattr(resp.usage, "completion_tokens", None),
            latency_ms=latency,
            model_version=resp.model,
        )
        if choice.finish_reason == "content_filter" or getattr(choice.message, "refusal", None):
            return CallResult(blocked=True, usage=usage)
        try:
            results = parse_results(choice.message.content or "", len(items))
        except ValueError:
            results = {}
        return CallResult(results=results, usage=usage)
