"""증거 저장소 (설계서 9.1 5~6).

- S3Store: MinIO(S3 호환). 버킷은 오브젝트 잠금을 켜고 만들며, 파일마다 governance 모드 보관 기한을
  건다. 보관 기간이 정해지면 compliance 모드로 바꾼다 (설계서 9.1)
- FilesystemStore: 로컬 폴더에 덮어쓰기 금지·읽기 전용으로 저장. 테스트와 간이 실행용
- DB 에는 경로와 해시만 기록한다. 열람은 짧게 유효한 서명 링크로만 한다
"""

import asyncio
import hashlib
import hmac
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from app.core.config import settings


class StoreError(Exception):
    pass


class EvidenceStore(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> str: ...
    async def read(self, path: str) -> bytes: ...
    def signed_url(self, path: str, filename: str, ttl: int, inline: bool = False) -> str | None:
        """브라우저가 바로 받을 수 있는 서명 링크. None 이면 API 가 직접 내려준다."""
        ...


class FilesystemStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root or settings.EVIDENCE_DIR)

    def _file(self, path: str) -> Path:
        rel = path.removeprefix("file://")
        target = (self.root / rel).resolve()
        if self.root.resolve() not in target.parents:
            raise StoreError("잘못된 증거 경로입니다.")
        return target

    async def put(self, key: str, data: bytes, content_type: str) -> str:
        target = self._file(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        # O_EXCL: 같은 이름이 있으면 실패 (덮어쓰기 금지)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return f"file://{key}"

    async def read(self, path: str) -> bytes:
        return self._file(path).read_bytes()

    def signed_url(self, path: str, filename: str, ttl: int, inline: bool = False) -> str | None:
        return None


class S3Store:
    def __init__(self, client=None, bucket: str | None = None) -> None:
        import boto3
        from botocore.config import Config

        self.bucket = bucket or settings.S3_BUCKET
        self.client = client or boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT_URL,
            aws_access_key_id=settings.S3_ACCESS_KEY,
            aws_secret_access_key=settings.S3_SECRET_KEY,
            region_name=settings.S3_REGION,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
        self._ready = False

    def _ensure_bucket(self) -> None:
        if self._ready:
            return
        from botocore.exceptions import ClientError

        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError:
            # 오브젝트 잠금은 버킷을 만들 때만 켤 수 있다 (버전 관리도 함께 켜진다)
            self.client.create_bucket(Bucket=self.bucket, ObjectLockEnabledForBucket=True)
        lock = self.client.get_object_lock_configuration(Bucket=self.bucket)
        if lock.get("ObjectLockConfiguration", {}).get("ObjectLockEnabled") != "Enabled":
            raise StoreError(f"버킷 {self.bucket} 에 오브젝트 잠금이 꺼져 있습니다.")
        self._ready = True

    def _put(self, key: str, data: bytes, content_type: str) -> str:
        self._ensure_bucket()
        until = datetime.now(UTC) + timedelta(days=settings.EVIDENCE_RETENTION_DAYS)
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            ChecksumSHA256=_b64(hashlib.sha256(data).digest()),  # 저장소도 받는 순간 해시 확인
            ObjectLockMode="GOVERNANCE",
            ObjectLockRetainUntilDate=until,
        )
        return f"s3://{self.bucket}/{key}"

    def _key(self, path: str) -> str:
        prefix = f"s3://{self.bucket}/"
        if not path.startswith(prefix):
            raise StoreError("잘못된 증거 경로입니다.")
        return path.removeprefix(prefix)

    async def put(self, key: str, data: bytes, content_type: str) -> str:
        return await asyncio.to_thread(self._put, key, data, content_type)

    async def read(self, path: str) -> bytes:
        def _get() -> bytes:
            return self.client.get_object(Bucket=self.bucket, Key=self._key(path))["Body"].read()

        return await asyncio.to_thread(_get)

    def signed_url(self, path: str, filename: str, ttl: int, inline: bool = False) -> str | None:
        mode = "inline" if inline else "attachment"
        return self.client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": self._key(path),
                "ResponseContentDisposition": f"{mode}; filename*=UTF-8''{quote(filename)}",
            },
            ExpiresIn=ttl,
        )


def _b64(raw: bytes) -> str:
    import base64

    return base64.b64encode(raw).decode()


_store: EvidenceStore | None = None


def get_store() -> EvidenceStore:
    global _store
    if _store is None:
        _store = S3Store() if settings.EVIDENCE_STORAGE == "s3" else FilesystemStore()
    return _store


def set_store(store: EvidenceStore | None) -> None:
    """테스트용."""
    global _store
    _store = store


# ---- API 가 직접 내려줄 때 쓰는 서명 (FilesystemStore) ---------------------------------
def _sig(file_id: int, exp: int) -> str:
    msg = f"evidence:{file_id}:{exp}".encode()
    return hmac.new(settings.JWT_SECRET.encode(), msg, hashlib.sha256).hexdigest()


def sign_download(file_id: int, ttl: int) -> tuple[int, str]:
    exp = int(time.time()) + ttl
    return exp, _sig(file_id, exp)


def verify_download(file_id: int, exp: int, sig: str) -> bool:
    return exp >= time.time() and hmac.compare_digest(_sig(file_id, exp), sig)
