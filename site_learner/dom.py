"""HTML 의 반복 구조에서 댓글 목록을 찾는다.

같은 태그·클래스가 반복되는 요소 묶음마다 작성자·시간·본문처럼 보이는 자리를 찾고 점수를 매긴다.
점수는 사람에게 보여줄 순서를 정할 뿐이고, 쓸지 말지는 사람이 미리보기를 보고 정한다.
"""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from selectolax.lexbor import LexborHTMLParser, LexborNode

from collectors.generic import ExtractRules, extract
from collectors.htmlutil import parse_loose, text_of

_CLASS_OK = re.compile(r"^[A-Za-z_][\w-]*$")
_STATE = re.compile(
    r"^(active|on|off|first|last|odd|even|best|hot|new|show|hide|open)$|\d{3,}", re.I
)
_COMMENT = re.compile(r"comment|reply|replies|cmt|repl|review|댓글|opinion", re.I)
_AUTHOR = re.compile(r"author|nick|user|writer|member|name|profile|작성자", re.I)
_TIME = re.compile(r"time|date|when|ago|작성일", re.I)
_BODY = re.compile(r"body|content|text|message|memo|desc|comment|cmt|본문", re.I)
_NOISE = re.compile(
    r"\b(nav|menu|gnb|lnb|breadcrumb|pagination|paging|banner|related|footer)", re.I
)
_ITEM_TAGS = {"li", "div", "article", "section", "tr", "dl", "p"}
MAX_CANDIDATES = 3
MIN_SCORE = 5.0  # 작성자·시간·본문이 다 있거나, 이름에 댓글 표시가 있는 정도


@dataclass(slots=True)
class Candidate:
    rules: ExtractRules
    score: float
    count: int
    samples: list[dict] = field(default_factory=list)


def _classes(node: LexborNode) -> list[str]:
    names = (node.attributes.get("class") or "").split()
    return [c for c in names if _CLASS_OK.match(c) and not _STATE.search(c)]


def _selector(node: LexborNode) -> str:
    return node.tag + "".join(f".{c}" for c in sorted(set(_classes(node)))[:3])


def _hint(node: LexborNode) -> str:
    return f"{node.attributes.get('class') or ''} {node.attributes.get('id') or ''}"


def _ancestors(node: LexborNode, depth: int = 4):
    p = node.parent
    while p is not None and depth and p.tag not in ("body", "html", "-undef"):
        yield p
        p, depth = p.parent, depth - 1


def _anchored(node: LexborNode) -> str | None:
    """클래스가 없는 요소는 클래스나 id 가 있는 조상부터 적는다 (table.cmt > tbody > tr)."""
    sel = node.tag
    for p in _ancestors(node, 3):
        own = _selector(p)
        ident = p.attributes.get("id") or ""
        if "." not in own and _CLASS_OK.match(ident) and not _STATE.search(ident):
            own = f"#{ident}"
        sel = f"{own} > {sel}"
        if own != p.tag:
            return sel
    return None


def _groups(tree: LexborHTMLParser) -> dict[str, list[LexborNode]]:
    groups: dict[str, list[LexborNode]] = defaultdict(list)
    for node in tree.css(",".join(sorted(_ITEM_TAGS))):
        sel = _selector(node)
        if "." not in sel and (sel := _anchored(node)) is None:
            continue
        groups[sel].append(node)
    return {s: ns for s, ns in groups.items() if 2 <= len(ns) <= 2000}


def _is_time(node: LexborNode) -> bool:
    if node.tag == "time" and parse_loose(node.attributes.get("datetime") or ""):
        return True
    return parse_loose(text_of(node)) is not None


def _inner(node: LexborNode) -> dict[str, LexborNode]:
    """item 안의 선택자별 첫 요소."""
    out: dict[str, LexborNode] = {}
    for n in node.css("*"):
        if n.mem_id != node.mem_id and n.tag not in ("br", "img", "svg", "path", "button", "input"):
            sel = _selector(n)
            out.setdefault(sel, n)
            if "." not in sel and n.parent is not None and "." in (up := _selector(n.parent)):
                out.setdefault(f"{up} > {sel}", n)  # 클래스가 없으면 부모로 구분한다
    return out


def _contains(outer: LexborNode, inner: LexborNode) -> bool:
    p = inner
    while p is not None:
        if p.mem_id == outer.mem_id:
            return True
        p = p.parent
    return False


def _fields(nodes: list[LexborNode]) -> tuple[str | None, str | None, str | None, float]:
    """(작성자, 시간, 본문 선택자, 시간을 읽은 비율)"""
    sample = nodes[:30]
    inner = [_inner(n) for n in sample]
    seen = Counter(s for m in inner for s in m)
    common = [s for s, n in seen.items() if n >= 0.6 * len(sample)]

    time_sel, time_rate = None, 0.0
    for s in common:
        found = [m[s] for m in inner if s in m]
        rate = sum(_is_time(n) for n in found) / len(sample)
        # 같은 비율이면 더 안쪽(나중에 나온) 요소를 고른다
        if rate >= 0.6 and (rate, bool(_TIME.search(s))) >= (
            time_rate, bool(time_sel and _TIME.search(time_sel))
        ):  # fmt: skip
            time_sel, time_rate = s, rate

    def texts(s: str) -> list[str]:
        return [text_of(m[s]) for m in inner if s in m]

    def holds(s: str, other: str | None) -> bool:
        return other is not None and any(
            s in m and other in m and _contains(m[s], m[other]) for m in inner
        )

    author_sel, best = None, 0.0
    for s in common:
        if s == time_sel or holds(s, time_sel):
            continue
        vals = [t for t in texts(s) if t]
        if len(vals) < 0.6 * len(sample) or max(map(len, vals)) > 40 or "\n" in "".join(vals):
            continue
        # 프로필 링크(…/user/…)도 작성자라는 표시로 본다
        hint = " ".join(
            f"{_hint(m[s])} {m[s].attributes.get('href') or ''}" for m in inner[:3] if s in m
        )
        score = (2.0 if _AUTHOR.search(hint) else 0) - (1.0 if _BODY.search(hint) else 0)
        score += (
            len(set(vals)) / len(vals) * 0.5
        )  # '답글', '신고' 처럼 똑같은 글자는 작성자가 아니다
        if len(set(vals)) == 1 and len(vals) > 2:
            score -= 1.5
        if score > best and score >= 1:
            author_sel, best = s, score

    body_sel, best = None, 0.0
    for s in common:
        if s in (time_sel, author_sel) or holds(s, time_sel) or holds(s, author_sel):
            continue
        vals = texts(s)
        filled = [t for t in vals if t]
        if len(filled) < 0.6 * len(sample) or (len(set(filled)) == 1 and len(filled) > 2):
            continue
        hint = " ".join(_hint(m[s]) for m in inner[:3] if s in m)
        avg = sum(map(len, filled)) / len(filled)
        score = avg * (1.6 if _BODY.search(hint) else 1.0)
        if score >= best:  # 같으면 더 안쪽
            body_sel, best = s, score
    return author_sel, time_sel, body_sel, time_rate


def _id_attr(nodes: list[LexborNode]) -> str | None:
    names = Counter(a for n in nodes for a in n.attributes if a == "id" or a.startswith("data-"))
    ranked = sorted(names, key=lambda a: (not re.search(r"(^|[-_])(id|no|srl|key)$", a), a != "id"))
    for a in ranked:
        if not re.search(r"(^|[-_])(id|no|srl|key|idx|seq)$", a):
            continue
        vals = [n.attributes.get(a) for n in nodes]
        if all(vals) and len(set(vals)) == len(vals):
            return a
    return None


def _link_ratio(node: LexborNode) -> float:
    total = len(text_of(node)) or 1
    return sum(len(text_of(a)) for a in node.css("a") if a.mem_id != node.mem_id) / total


def sample_rows(tree: LexborHTMLParser, rules: ExtractRules, n: int = 5) -> list[dict]:
    return [
        {
            "author": c.author_display,
            "posted_at": c.posted_at.isoformat() if c.posted_at else None,
            "body": c.body[:300],
        }
        for c in extract(tree, rules)[:n]
    ]


def find_candidates(tree: LexborHTMLParser, render: bool = False) -> list[Candidate]:
    for n in tree.css("script, style, noscript, template, head, select, iframe"):
        n.decompose()
    found: list[Candidate] = []
    for sel, nodes in _groups(tree).items():
        author, time_sel, body, time_rate = _fields(nodes)
        if not time_sel and not author:
            continue  # 작성자도 시간도 없으면 댓글로 볼 근거가 없다
        if body is None and author is None:
            continue
        rules = ExtractRules(
            item=sel, author=author, time=time_sel, body=body, id_attr=_id_attr(nodes),
            render=render,
        )  # fmt: skip
        rows = extract(tree, rules)
        if not rows or len(rows) < 0.5 * len(nodes):
            continue
        near = " ".join([_hint(nodes[0]), *(_hint(a) for a in _ancestors(nodes[0]))])
        links = sum(_link_ratio(n) for n in nodes[:20]) / len(nodes[:20])
        avg = sum(len(r.body) for r in rows) / len(rows)
        score = 2.0 * bool(author) + 2.0 * time_rate + 1.0 * bool(body)
        score += 3.0 * bool(_COMMENT.search(near)) + min(len(rows), 20) / 20 + min(avg, 60) / 60
        score -= 3.0 * max(0.0, links - 0.5) * 2 + 3.0 * bool(_NOISE.search(near))
        found.append(Candidate(rules, round(score, 2), len(rows)))
    found.sort(key=lambda c: -c.score)

    # 같은 댓글을 감싼 바깥·안쪽 요소가 따로 잡히므로 내용이 같은 후보는 하나만 남긴다
    out: list[Candidate] = []
    keys: set[tuple] = set()
    for c in found:
        if c.score < MIN_SCORE:
            break
        c.samples = sample_rows(tree, c.rules)
        key = (c.count, tuple(s["body"] for s in c.samples[:3]))
        if key in keys:
            continue
        keys.add(key)
        out.append(c)
        if len(out) == MAX_CANDIDATES:
            break
    return out
