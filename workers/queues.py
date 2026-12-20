"""RQ 큐 정의와 중복 없는 작업 등록."""

from functools import lru_cache

from redis import Redis
from rq import Queue, Retry
from rq.exceptions import NoSuchJobError
from rq.job import Job

from app.core.config import settings
from workers.runtime import log

COLLECT = "collect"
CLASSIFY = "classify"
EVIDENCE = "evidence"  # 삭제 전에 확보해야 하므로 워커가 가장 먼저 처리한다

_ACTIVE = {"queued", "started", "deferred", "scheduled"}


@lru_cache
def redis_conn() -> Redis:
    return Redis.from_url(settings.REDIS_URL)


def queue(name: str) -> Queue:
    return Queue(name, connection=redis_conn())


def _is_active(job_id: str) -> bool:
    try:
        job = Job.fetch(job_id, connection=redis_conn())
    except NoSuchJobError:
        return False
    return job.get_status(refresh=False) in _ACTIVE


def enqueue_once(
    queue_name: str, func: str, job_id: str, *args, job_timeout: int = 600, **kwargs
) -> bool:
    """같은 job_id 작업이 대기·실행 중이면 다시 넣지 않는다. 넣었으면 True."""
    if _is_active(job_id):
        return False
    queue(queue_name).enqueue(
        func,
        *args,
        job_id=job_id,
        retry=Retry(max=3, interval=[10, 60, 300]),
        job_timeout=job_timeout,
        result_ttl=3600,
        failure_ttl=7 * 24 * 3600,
        **kwargs,
    )
    return True


# RQ 작업 ID 에는 영문·숫자·_·- 만 쓸 수 있다 (':' 불가)
def classify_job_id(post_id: int) -> str:
    return f"classify-{post_id}"


def enqueue_classify(post_id: int) -> bool:
    # 6분이 지나면 스스로 끝내지만, 예비 모델로 넘어가는 중이면 마지막 묶음이 오래 걸릴 수 있다
    return enqueue_once(
        CLASSIFY,
        "workers.classify.classify_post",
        classify_job_id(post_id),
        post_id,
        job_timeout=1200,
    )


def enqueue_site_learn(profile_id: int) -> bool:
    return enqueue_once(
        COLLECT, "workers.site_learn.learn_site", f"site-learn-{profile_id}", profile_id
    )


def enqueue_eval(eval_id: int) -> bool:
    # 정답 세트 전체를 한 번에 채점하므로 느린 모델을 생각해 길게 준다
    return enqueue_once(
        CLASSIFY, "workers.evaluate.run_eval", f"eval-{eval_id}", eval_id, job_timeout=2 * 3600
    )


def evidence_job_id(candidate_id: int) -> str:
    return f"evidence-{candidate_id}"


def enqueue_evidence(candidate_id: int) -> bool:
    return enqueue_once(
        EVIDENCE, "workers.evidence.capture_candidate", evidence_job_id(candidate_id), candidate_id
    )


def try_enqueue_evidence(candidate_id: int) -> bool:
    """큐 등록 실패(Redis 중단 등)를 오류로 보지 않는다. 스케줄러가 대기 건을 다시 넣는다."""
    try:
        return enqueue_evidence(candidate_id)
    except Exception as e:  # noqa: BLE001
        log.warning("evidence.enqueue_failed", candidate_id=candidate_id, error=type(e).__name__)
        return False
