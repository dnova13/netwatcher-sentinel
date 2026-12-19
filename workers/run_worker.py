"""RQ 워커 실행: python -m workers.run_worker evidence collect classify

앞에 적은 큐를 먼저 처리한다. macOS 에서는 fork 가 불안정해서 SimpleWorker(같은 프로세스에서
실행)를 쓰고, 리눅스(컨테이너)에서는 작업마다 fork 하는 기본 Worker 를 쓴다.
"""

import sys

from rq import SimpleWorker, Worker

from workers.queues import queue, redis_conn


def main() -> None:
    from app.core.config import settings

    if not settings.is_db_mode:
        # local 모드는 주기 감시가 없고 서버가 저장하지 않으므로 워커가 필요 없다
        raise SystemExit("STORAGE_MODE=local 에서는 워커를 실행하지 않습니다 (db 모드 전용).")
    names = sys.argv[1:] or ["evidence", "collect", "classify"]
    worker_cls = SimpleWorker if sys.platform == "darwin" else Worker
    worker = worker_cls([queue(n) for n in names], connection=redis_conn())
    worker.work(with_scheduler=True)


if __name__ == "__main__":
    main()
