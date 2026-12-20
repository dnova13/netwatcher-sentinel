"""처음 보는 사이트 분석: HTML → (스크립트 실행한) HTML → 모델 순서로 댓글 위치를 찾는다."""

from dataclasses import dataclass

from collectors.base import CollectorError
from collectors.generic import guarded_client, load_html
from collectors.htmlutil import parse
from collectors.http import PoliteClient
from site_learner.dom import Candidate, find_candidates, sample_rows
from site_learner.llm import Ask, ask_rules

STRONG = 7.0  # 작성자·시간·본문이 있고 이름에도 댓글 표시가 있는 정도


@dataclass(slots=True)
class Learned:
    extractor: str  # dom | llm
    candidates: list[Candidate]


async def learn(
    url: str, ask: Ask | None = None, http: PoliteClient | None = None, render: bool = True
) -> Learned:
    """후보가 하나도 없으면 CollectorError."""
    client = http or guarded_client()
    try:
        static = parse(await load_html(url, False, client))
        found = find_candidates(static)
        tree, rendered = static, False
        if render and (not found or found[0].score < STRONG):
            try:
                live = parse(await load_html(url, True, client))
                more = find_candidates(live, render=True)
                if more and (not found or more[0].score > found[0].score + 0.5):
                    found, tree, rendered = more, live, True
                elif not found:
                    tree, rendered = live, True
            except CollectorError:
                if not found and ask is None:
                    raise
        if found:
            return Learned("dom", found)
        if ask is not None:
            rules = await ask_rules(tree, ask, rendered)
            rows = sample_rows(tree, rules) if rules else []
            if rules and rows and (rules.author is None or any(r["author"] for r in rows)):
                return Learned("llm", [Candidate(rules, 0.0, len(tree.css(rules.item)), rows)])
        raise CollectorError(
            "댓글 목록을 찾지 못했습니다. 댓글이 2개 이상 달린 글 링크로 다시 해 보거나, "
            "로그인해야 보이는 사이트라면 '직접 붙여넣기'를 이용하세요."
        )
    finally:
        if http is None:
            await client.client.aclose()
