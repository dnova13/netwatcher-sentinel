"""Ollama(로컬 모델) 분류기 (설계서 7.2). 기본 경로에서는 쓰지 않고, 설정하면 동작한다.

/api/chat 에 format=JSON 스키마를 주면 그 형식으로만 답한다.
"""

import time

import httpx

from app.core.masking import assert_safe_payload
from classifiers.base import CallResult, ClassifierError, Context, RateLimitedError, Usage
from classifiers.openai_compat import parse_results
from classifiers.prompt import strict_output_schema, system_prompt, user_prompt


class OllamaClassifier:
    def __init__(
        self,
        model: str,
        base_url: str = "http://localhost:11434",
        prompt_version: str = "v3",
        timeout: float = 300,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.provider = "ollama"
        self.model = model
        self.prompt_version = prompt_version
        self.client = client or httpx.AsyncClient(base_url=base_url, timeout=timeout)

    async def classify_batch(self, items: list[str], context: Context) -> CallResult:
        user = user_prompt(self.prompt_version, items, context)
        assert_safe_payload(user)  # 로컬이어도 같은 규칙을 지킨다
        started = time.perf_counter()
        try:
            res = await self.client.post(
                "/api/chat",
                json={
                    "model": self.model,
                    "stream": False,
                    "format": strict_output_schema(),
                    "options": {"temperature": 0},
                    "messages": [
                        {"role": "system", "content": system_prompt(self.prompt_version)},
                        {"role": "user", "content": user},
                    ],
                },
            )
        except httpx.HTTPError as e:
            raise RateLimitedError(f"ollama 연결 실패: {e}") from e
        if res.status_code == 404:
            raise ClassifierError(f"ollama 에 모델이 없습니다: {self.model} (ollama pull 필요)")
        if res.status_code >= 500:
            raise RateLimitedError(f"ollama 오류 HTTP {res.status_code}")
        if res.status_code >= 400:
            raise ClassifierError(f"ollama 잘못된 요청 HTTP {res.status_code}")
        data = res.json()
        usage = Usage(
            input_tokens=data.get("prompt_eval_count"),
            output_tokens=data.get("eval_count"),
            latency_ms=int((time.perf_counter() - started) * 1000),
            model_version=data.get("model", self.model),
        )
        try:
            results = parse_results(data.get("message", {}).get("content", ""), len(items))
        except ValueError:
            results = {}
        return CallResult(results=results, usage=usage)
