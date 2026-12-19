"""RFC 3161 시점 증명 (설계서 9.1 4).

파일의 SHA-256 해시만 시점 증명 서버(TSA)에 보내고,
서명된 토큰(TimeStampToken, DER)을 받아 저장한다.
나중에 `openssl ts -verify` 로 "이 해시의 파일이 이 시각에 존재했다"를 확인할 수 있다.
여기서는 응답 상태, 해시 일치, nonce 일치까지 확인한다 (TSA 인증서 체인 검증은 제출 시 openssl 로).
"""

import secrets
from dataclasses import dataclass
from datetime import datetime

import httpx
from asn1crypto import core, tsp

from app.core.config import settings


class TsaError(Exception):
    pass


@dataclass(slots=True)
class TsaResult:
    token: bytes
    gen_time: datetime


def build_request(digest: bytes, nonce: int) -> bytes:
    return tsp.TimeStampReq(
        {
            "version": 1,
            "message_imprint": {
                "hash_algorithm": {"algorithm": "sha256"},
                "hashed_message": digest,
            },
            "nonce": nonce,
            "cert_req": True,
        }
    ).dump()


def parse_response(body: bytes, digest: bytes, nonce: int) -> TsaResult:
    try:
        # 거절 응답에는 토큰이 없는데 asn1crypto 의 TimeStampResp 는 토큰을 필수로 본다.
        # 그래서 상태(첫 원소)를 먼저 따로 읽는다
        outer = core.Sequence.load(body)
        status = tsp.PKIStatusInfo.load(outer[0].dump())["status"].native
    except Exception as e:  # noqa: BLE001 - asn1crypto 는 여러 종류의 예외를 낸다
        raise TsaError(f"시점 증명 응답을 해석할 수 없습니다: {e}") from e
    if status not in ("granted", "granted_with_mods"):
        raise TsaError(f"시점 증명 거절: {status}")
    token = tsp.TimeStampResp.load(body)["time_stamp_token"]
    info = token["content"]["encap_content_info"]["content"].parsed
    if info["message_imprint"]["hashed_message"].native != digest:
        raise TsaError("시점 증명 토큰의 해시가 파일 해시와 다릅니다.")
    if info["nonce"].native != nonce:
        raise TsaError("시점 증명 응답의 nonce 가 요청과 다릅니다.")
    return TsaResult(token=token.dump(), gen_time=info["gen_time"].native)


async def timestamp(digest: bytes, client: httpx.AsyncClient | None = None) -> TsaResult:
    if not settings.TSA_URL:
        raise TsaError("TSA_URL 이 비어 있어 시점 증명을 하지 않습니다.")
    nonce = secrets.randbits(63)
    own = client is None
    client = client or httpx.AsyncClient(timeout=20)
    try:
        res = await client.post(
            settings.TSA_URL,
            content=build_request(digest, nonce),
            headers={"Content-Type": "application/timestamp-query"},
        )
    except httpx.HTTPError as e:
        raise TsaError(f"시점 증명 서버 연결 실패: {e}") from e
    finally:
        if own:
            await client.aclose()
    if res.status_code != 200:
        raise TsaError(f"시점 증명 서버 오류 HTTP {res.status_code}")
    return parse_response(res.content, digest, nonce)
