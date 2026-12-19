"""robots.txt 해석 (설계서 5.6 "정상 접근이 가능한 공개 페이지만 수집").

파이썬 표준 urllib.robotparser 는 '*' 와 '$' 와일드카드를 지원하지 않아서 직접 구현한다.
규칙은 RFC 9309 를 따른다:
- 내 User-Agent 이름과 맞는 그룹이 있으면 그 그룹, 없으면 '*' 그룹을 쓴다
- 경로(+쿼리)에 맞는 규칙 중 가장 긴 것이 이긴다. 길이가 같으면 Allow 가 이긴다
"""

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse


@dataclass(slots=True)
class _Group:
    agents: list[str] = field(default_factory=list)
    rules: list[tuple[bool, str]] = field(default_factory=list)  # (allow, pattern)
    crawl_delay: float | None = None


def _pattern_to_regex(pattern: str) -> re.Pattern[str]:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = "".join(".*" if ch == "*" else re.escape(ch) for ch in body)
    return re.compile(regex + ("$" if anchored else ""))


class RobotsRules:
    def __init__(self, text: str) -> None:
        self.groups: list[_Group] = []
        current: _Group | None = None
        last_was_agent = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            key, value = (p.strip() for p in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if current is None or not last_was_agent:
                    current = _Group()
                    self.groups.append(current)
                current.agents.append(value.lower())
                last_was_agent = True
                continue
            last_was_agent = False
            if current is None:
                continue
            if key in ("allow", "disallow"):
                if value == "" and key == "disallow":
                    continue  # 빈 Disallow 는 "모두 허용"
                current.rules.append((key == "allow", value))
            elif key == "crawl-delay":
                try:
                    current.crawl_delay = float(value)
                except ValueError:
                    pass

    def _group_for(self, agent: str) -> _Group | None:
        agent = agent.lower()
        specific = [g for g in self.groups if any(a != "*" and a in agent for a in g.agents)]
        if specific:
            merged = _Group(agents=[agent])
            for g in specific:
                merged.rules.extend(g.rules)
                merged.crawl_delay = merged.crawl_delay or g.crawl_delay
            return merged
        star = [g for g in self.groups if "*" in g.agents]
        if not star:
            return None
        merged = _Group(agents=["*"])
        for g in star:
            merged.rules.extend(g.rules)
            merged.crawl_delay = merged.crawl_delay or g.crawl_delay
        return merged

    def allowed(self, url: str, agent: str) -> bool:
        group = self._group_for(agent)
        if group is None:
            return True
        u = urlparse(url)
        target = (u.path or "/") + (f"?{u.query}" if u.query else "")
        best: tuple[int, bool] | None = None  # (길이, allow)
        for allow, pattern in group.rules:
            if not pattern.startswith("/") and not pattern.startswith("*"):
                continue
            if _pattern_to_regex(pattern).match(target):
                score = (len(pattern), allow)
                if best is None or score > best:
                    best = score
        return True if best is None else best[1]

    def crawl_delay(self, agent: str) -> float | None:
        group = self._group_for(agent)
        return group.crawl_delay if group else None
