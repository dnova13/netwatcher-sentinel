"""합의 엔진 (설계서 8장). 여러 모델의 판정을 하나로 정하고 사람이 볼 이유를 돌려준다.

- full: 극성·대표 감정·법적 플래그가 같고 강도 차이가 1 이하 → 자동 확정
- soft: 극성·법적 플래그는 같고 세부 감정이나 강도만 다름 → 다수결, 강도는 중앙값. 동점이면 검토
- hard: 극성이나 법적 플래그가 다름 → 검토 (심판 모델을 쓰지 않는다)
- 법적 플래그는 하나라도 붙으면 남긴다 (놓치는 것보다 사람이 한 번 더 보는 쪽)
"""

from collections import Counter
from dataclasses import dataclass
from statistics import median_low

from classifiers.base import Result


@dataclass(slots=True)
class Decision:
    final: Result
    agreement: str | None  # full | soft | hard | None(표가 모자람)
    method: str  # single | majority
    review: str | None  # low_votes | tie | hard_disagree | legal | None


def _top(values: list) -> tuple[object, int, bool]:
    """(가장 많은 값, 표 수, 동점 여부). 동점이면 먼저 나온 값(기본 모델)을 쓴다."""
    ranked = Counter(values).most_common()
    return ranked[0][0], ranked[0][1], len(ranked) > 1 and ranked[0][1] == ranked[1][1]


def decide(votes: list[Result]) -> Decision:
    """votes 는 정상 응답만, 기본 모델의 판정을 맨 앞에 둔다."""
    if not votes:
        raise ValueError("판정이 하나도 없습니다.")
    if len(votes) == 1:
        return Decision(votes[0], None, "single", "low_votes")

    polarity, n_pol, _ = _top([v.polarity for v in votes])
    same_polarity = n_pol == len(votes)
    same_flag = len({v.legal_flag for v in votes}) == 1
    agreeing = [v for v in votes if v.polarity == polarity]
    primary, n_primary, tie = _top([v.primary for v in agreeing])
    levels = [v.intensity for v in agreeing]

    flags = [v.legal_flag for v in votes if v.legal_flag]
    flag = _top(flags)[0] if flags else None
    reason = next((v.legal_reason for v in votes if v.legal_flag == flag), None) if flag else None

    # 과반이 고른 감정만 남긴다 (2개 모델이면 둘 다 고른 것). 대표 감정은 항상 포함된다
    counts = Counter(e for v in agreeing for e in set(v.emotions))
    emotions = [e for e, n in counts.items() if n * 2 > len(agreeing)]
    final = Result(
        idx=0, polarity=polarity, emotions=sorted(emotions), primary=primary,
        intensity=median_low(levels), legal_flag=flag, legal_reason=reason,
        confidence=round(n_pol / len(votes), 3),
    )  # fmt: skip
    if not same_polarity or not same_flag:
        return Decision(final, "hard", "majority", "hard_disagree")
    if n_primary == len(votes) and max(levels) - min(levels) <= 1:
        return Decision(final, "full", "majority", "legal" if flag else None)
    return Decision(final, "soft", "majority", "tie" if tie else ("legal" if flag else None))
