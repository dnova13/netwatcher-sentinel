"""합의 엔진 표, 승격·저장 흐름, 사람 검토, 정답 세트 평가, 모델 품질."""

import uuid

import pytest
from sqlalchemy import select, text

from app.models import ClassificationFinal, ClassificationRun, GoldEval, GoldItem, ReviewQueue
from app.schemas.review import Label
from app.services import consensus, gold, review
from app.services.classification import pending_items, save_outcomes
from app.services.ingest import ingest
from app.services.quality import quality
from classifiers.base import CallResult, Context, RateLimitedError, Result, Usage
from classifiers.batch import Outcome
from classifiers.chain import BudgetGate
from classifiers.config import load_config
from collectors.base import CommentRaw, FetchResult, PostRaw
from consensus.engine import decide
from tests.conftest import login, make_target, make_user


def R(polarity="부정", primary="분노", intensity=2, flag=None, conf=0.9, emotions=None, idx=0):
    return Result(idx=idx, polarity=polarity, primary=None if polarity == "중립" else primary,
                  emotions=emotions or [], intensity=intensity, legal_flag=flag,
                  legal_reason="이유" if flag else None, confidence=conf)  # fmt: skip


@pytest.mark.parametrize(
    ("votes", "agreement", "reason", "polarity", "flag"),
    [
        ([R()], None, "low_votes", "부정", None),
        ([R(), R(intensity=3)], "full", None, "부정", None),
        ([R(flag="모욕"), R(flag="모욕")], "full", "legal", "부정", "모욕"),
        ([R(), R(primary="불만")], "soft", "tie", "부정", None),
        ([R(), R(primary="불만"), R(primary="불만")], "soft", None, "부정", None),
        ([R(intensity=1), R(intensity=3)], "soft", None, "부정", None),
        ([R(), R("긍정", "기쁨")], "hard", "hard_disagree", "부정", None),
        ([R("긍정", "기쁨"), R(), R()], "hard", "hard_disagree", "부정", None),
        ([R(), R(flag="협박")], "hard", "hard_disagree", "부정", "협박"),
        ([R("중립"), R("중립")], "full", None, "중립", None),
    ],
)
def test_engine_table(votes, agreement, reason, polarity, flag) -> None:
    d = decide(votes)
    assert (d.agreement, d.review) == (agreement, reason)
    assert (d.final.polarity, d.final.legal_flag) == (polarity, flag)


def test_engine_majority_values() -> None:
    d = decide([R(primary="불만", intensity=1), R(primary="분노"), R(primary="분노", intensity=3)])
    assert d.final.primary == "분노" and d.final.intensity == 2 and d.final.confidence == 1.0
    assert d.final.emotions == ["분노"]
    assert decide([R(), R(), R("중립")]).final.confidence == pytest.approx(0.667)


class FreeCounters:
    async def get(self, key):
        return 0

    async def add(self, key, amount): ...

    async def try_consume(self, key, limit, amount=1):
        return True


class Voter:
    """본문에 따라 정해진 답을 하는 가짜 모델."""

    def __init__(self, provider: str, answers: dict | None = None, error=None) -> None:
        self.provider, self.model = provider, "m"
        self.answers, self.error, self.seen = answers or {}, error, []

    async def classify_batch(self, items, context) -> CallResult:
        if self.error:
            raise self.error
        self.seen += items
        out = {}
        for i, t in enumerate(items):
            r = self.answers.get(t, R())
            out[i] = r.model_copy(update={"idx": i})
        return CallResult(results=out, usage=Usage(latency_ms=100, input_tokens=10))


async def _seed(session, singles: dict[str, Result]):
    """본문 → 기본 모델(groq)의 단독 판정"""
    user = await make_user(session)
    target, src = await make_target(session, user.id)
    raws = [CommentRaw(external_id=f"c{i}", body=b) for i, b in enumerate(singles)]
    post = PostRaw(external_id="p", url="https://www.youtube.com/watch?v=p", title="t")
    st = await ingest(session, src, FetchResult(post=post, comments=raws), target.id)
    items = await pending_items(session, st.post_id)
    batch = uuid.uuid4()
    await save_outcomes(
        session,
        [Outcome(i.key, "ok", singles[i.text], batch, Usage(latency_ms=50)) for i in items],
        "groq", "m", "v3",
    )  # fmt: skip
    await session.commit()
    return user.id, st.post_id, {i.text: i.key for i in items}


async def _open_reasons(session) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for r in (
        await session.execute(select(ReviewQueue).where(ReviewQueue.status == "open"))
    ).scalars():
        await session.refresh(r)
        out.setdefault(r.comment_id, []).append(r.reason)
    return out


async def _run(session, post_id, models, everything=False):
    return await consensus.run_consensus(
        session, post_id, load_config(), models, BudgetGate(load_config(), FreeCounters()),
        Context(platform="youtube", text="t"), everything,
    )  # fmt: skip


async def test_only_unsure_items_are_promoted_and_base_vote_is_reused(session) -> None:
    uid, post_id, keys = await _seed(
        session,
        {"확실": R(), "애매": R(conf=0.4), "갈림": R(conf=0.4), "플래그": R(flag="모욕")},
    )
    base = Voter("groq")  # 이미 투표했으므로 다시 부르면 안 된다
    other = Voter("openrouter", {"갈림": R("긍정", "기쁨"), "플래그": R(flag="모욕")})
    counts = await _run(session, post_id, [base, other])
    assert base.seen == [] and sorted(other.seen) == ["갈림", "애매", "플래그"]
    assert counts == {"full": 2, "soft": 0, "hard": 1, "low_votes": 0}

    finals = {
        f.comment_id: f for f in (await session.execute(select(ClassificationFinal))).scalars()
    }
    assert finals[keys["확실"][0]].method == "single"
    assert finals[keys["애매"][0]].agreement == "full"
    assert finals[keys["갈림"][0]].agreement == "hard"
    reasons = await _open_reasons(session)
    assert reasons == {keys["갈림"][0]: ["hard_disagree"], keys["플래그"][0]: ["legal"]}
    # 한 번 물어본 건은 다시 묻지 않는다
    assert await _run(session, post_id, [base, other]) == {}


async def test_unavailable_model_leaves_item_for_next_time(session) -> None:
    _, post_id, keys = await _seed(session, {"애매": R(conf=0.4)})
    down = Voter("openrouter", error=RateLimitedError("429"))
    assert not any((await _run(session, post_id, [Voter("groq"), down])).values())
    assert await _open_reasons(session) == {keys["애매"][0]: ["low_conf"]}  # 사람 검토는 그대로
    assert (await _run(session, post_id, [Voter("groq"), Voter("openrouter")]))["full"] == 1
    assert await _open_reasons(session) == {}


async def test_parallel_mode_takes_everything_and_source_override_wins(session) -> None:
    _, post_id, _ = await _seed(session, {"확실": R(), "확실2": R()})
    cfg = load_config()
    assert await consensus.mode_for(session, post_id, cfg) == "single"
    await session.execute(text("UPDATE sources SET mode_override = 'parallel'"))
    assert await consensus.mode_for(session, post_id, cfg) == "parallel"
    voters = [Voter("groq"), Voter("openrouter")]
    assert (await _run(session, post_id, voters, everything=True))["full"] == 2


async def test_human_resolve_is_final(session) -> None:
    uid, post_id, keys = await _seed(session, {"애매": R(conf=0.4)})
    other = await make_user(session, "bob")
    await session.commit()
    page = await review.list_open(session, uid, 10)
    assert page.total == 1 and page.items[0].votes[0].model == "groq:m"
    assert (await review.list_open(session, other.id, 10)).total == 0
    with pytest.raises(Exception, match="찾을 수 없"):
        await review.resolve(session, other.id, page.items[0].id, Label(polarity="중립"))

    label = Label(polarity="부정", primary="혐오", intensity=3, legal_flag="모욕")
    created = await review.resolve(session, uid, page.items[0].id, label)
    assert len(created) == 1
    f = await session.get(ClassificationFinal, keys["애매"])
    await session.refresh(f)
    assert (f.method, f.primary_emotion, f.legal_flag) == ("human", "혐오", "모욕")
    assert (await review.list_open(session, uid, 10)).total == 0

    # 이후 모델 합의나 재검증이 사람의 판정을 바꾸지 않는다
    from app.services.legal import reverify_flagged

    assert await _run(session, post_id, [Voter("groq"), Voter("openrouter")], True) == {}
    rv = await reverify_flagged(
        session, post_id, Voter("anthropic"), Context(platform="youtube", text=""), "v3"
    )
    assert not any(rv.values())


# ---- 정답 세트와 평가 ----------------------------------------------------------------
def test_score_counts_misses_and_unanswered() -> None:
    lab = {
        "1": Label(polarity="부정", primary="분노", legal_flag="모욕").model_dump(),
        "2": Label(polarity="부정", primary="불만", legal_flag="협박").model_dump(),
        "3": Label(polarity="긍정", primary="기쁨", intensity=1).model_dump(),
        "4": Label(polarity="중립").model_dump(),
    }
    pred = {
        "1": R(flag="명예훼손_의심").model_dump(),
        "2": R("중립").model_dump(),
        "3": R("긍정", "기쁨", intensity=3).model_dump(),
    }
    m = gold.score(lab, pred)
    assert m["answered"] == 3 and m["polarity_accuracy"] == pytest.approx(0.6667)
    assert m["confusion"]["부정"] == {"긍정": 0, "중립": 1, "부정": 1}
    assert m["recall"] == {"긍정": 1.0, "중립": None, "부정": 0.5}
    assert m["legal_recall"] == 0.5 and m["legal_precision"] == 1.0
    assert m["primary_accuracy"] == pytest.approx(0.6667)
    assert m["intensity_close"] == pytest.approx(0.6667)


async def test_gold_sample_masks_text_and_evaluates(session, monkeypatch) -> None:
    from workers import evaluate

    singles = {f"글 {i} https://x.test/{i}": R() for i in range(6)}
    singles["플래그 글"] = R(flag="모욕")
    uid, _, _ = await _seed(session, singles)
    assert await gold.sample(session, uid, 3) == 3
    assert await gold.sample(session, uid, 100) == 4  # 이미 뽑은 글은 다시 뽑지 않는다
    items = (await session.execute(select(GoldItem))).scalars().all()
    assert "플래그 글" in {g.body for g in items[:3]}  # 드문 종류부터 뽑는다
    assert not any("x.test" in g.body for g in items)

    with pytest.raises(gold.GoldError):
        await gold.start_eval(session, uid, "groq:openai/gpt-oss-120b", load_config())
    for g in items[:4]:
        flag = "모욕" if g.body == "플래그 글" else None
        await gold.label(
            session, uid, g.id, Label(polarity="부정", primary="분노", legal_flag=flag)
        )
    with pytest.raises(gold.GoldError):
        await gold.start_eval(session, uid, "openai:없는모델", load_config())
    eid = await gold.start_eval(session, uid, "groq:openai/gpt-oss-120b", load_config())
    monkeypatch.setattr(evaluate.factory, "build", lambda ref, cfg: Voter("groq"))
    assert (await evaluate._evaluate(eid))["status"] == "done"
    ev = await session.get(GoldEval, eid)
    await session.refresh(ev)
    assert ev.metrics["answered"] == 4 and ev.metrics["polarity_accuracy"] == 1.0
    assert ev.metrics["legal_recall"] == 0.0

    eid = await gold.start_eval(session, uid, "groq:openai/gpt-oss-120b", load_config())
    down = Voter("groq", error=RateLimitedError("429"))
    monkeypatch.setattr(evaluate.factory, "build", lambda ref, cfg: down)
    assert (await evaluate._evaluate(eid))["status"] == "failed"


async def test_quality_report(session) -> None:
    uid, post_id, _ = await _seed(session, {"애매": R(conf=0.4), "갈림": R(conf=0.4)})
    await _run(session, post_id, [Voter("groq"), Voter("openrouter", {"갈림": R("중립")})])
    q = await quality(session, uid, 30, load_config())
    rows = {m.provider: m for m in q.models}
    assert rows["groq"].items == 2 and rows["groq"].calls == 1
    assert (rows["openrouter"].vote_n, rows["openrouter"].vote_same) == (2, 1)
    assert q.agreement == {"full": 1, "hard": 1}
    assert {b.key for b in q.budgets} >= {"groq", "openrouter", "유료 모델"}
    other = await make_user(session, "bob")
    assert (await quality(session, other.id, 30, load_config())).models == []
    assert (await session.execute(select(ClassificationRun.id))).all()


def test_stage6_apis_require_login_and_work_empty(client) -> None:
    h = login(client)
    for path in ("/review/queue", "/models/quality", "/models/gold", "/models/evals"):
        assert client.get(f"/api/v1{path}").status_code == 401
        assert client.get(f"/api/v1{path}", headers=h).status_code == 200, path
    assert client.get("/api/v1/models/gold/next", headers=h).json() is None
    assert client.post("/api/v1/models/gold/sample", json={"count": 5}, headers=h).json() == {
        "added": 0
    }
    refs = {m["ref"] for m in client.get("/api/v1/models/gold", headers=h).json()["models"]}
    assert "groq:openai/gpt-oss-120b" in refs
