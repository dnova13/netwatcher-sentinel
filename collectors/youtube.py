"""YouTube Data API v3 어댑터.

쿼터: videos.list, commentThreads.list, comments.list 모두 호출 1회당 1 unit.
댓글 스레드 1페이지(최대 100개)에 답글은 최대 5개만 딸려 오므로, 답글이 더 많은 스레드는
comments.list(parentId)로 나머지를 가져온다.
"""

import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.core.config import settings
from collectors.base import (
    CollectorError,
    CommentRaw,
    FetchResult,
    PostRaw,
    ProgressFn,
    QuotaExceededError,
)

API_BASE = "https://www.googleapis.com/youtube/v3"
_VIDEO_ID = re.compile(r"^[\w-]{11}$")
_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}


class _TransientError(Exception):
    pass


def _parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


class YouTubeAdapter:
    name = "youtube"
    platform = "youtube"

    def __init__(
        self,
        api_key: str | None = None,
        client: httpx.AsyncClient | None = None,
        max_pages: int = 50,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.YOUTUBE_API_KEY
        self._client = client
        self.max_pages = max_pages
        self.last_units = 0

    # ---- URL 처리 -------------------------------------------------------------
    def match(self, url: str) -> bool:
        try:
            self.external_id(url)
            return True
        except ValueError:
            return False

    def external_id(self, url: str) -> str:
        u = urlparse(url if "://" in url else f"https://{url}")
        host = (u.hostname or "").lower()
        if host not in _HOSTS:
            raise ValueError("YouTube 주소가 아닙니다.")
        vid: str | None = None
        if host == "youtu.be":
            vid = u.path.lstrip("/").split("/")[0]
        elif u.path == "/watch":
            vid = parse_qs(u.query).get("v", [None])[0]
        else:
            parts = [p for p in u.path.split("/") if p]
            if len(parts) >= 2 and parts[0] in {"shorts", "live", "embed", "v"}:
                vid = parts[1]
        if not vid or not _VIDEO_ID.match(vid):
            raise ValueError("영상 ID 를 찾을 수 없습니다.")
        return vid

    def normalize_url(self, url: str) -> str:
        return f"https://www.youtube.com/watch?v={self.external_id(url)}"

    @staticmethod
    def comment_url(video_id: str, comment_id: str) -> str:
        """해당 댓글이 상단에 고정되어 열리는 주소 (증거 캡처용, 설계서 9.1)."""
        return f"https://www.youtube.com/watch?v={video_id}&lc={comment_id}"

    # ---- API 호출 -------------------------------------------------------------
    @retry(
        retry=retry_if_exception_type(_TransientError),
        wait=wait_exponential(multiplier=1, min=1, max=20),
        stop=stop_after_attempt(4),
        reraise=True,
    )
    async def _get(self, client: httpx.AsyncClient, path: str, params: dict[str, Any]) -> dict:
        res = await client.get(f"{API_BASE}/{path}", params={**params, "key": self.api_key})
        if res.status_code >= 500 or res.status_code == 429:
            raise _TransientError(f"YouTube API {res.status_code}")
        if res.status_code >= 400:
            reason = ""
            try:
                errors = res.json().get("error", {}).get("errors", [])
                reason = errors[0].get("reason", "") if errors else ""
            except ValueError:
                pass
            if reason in {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"}:
                raise QuotaExceededError(f"YouTube 쿼터 소진 ({reason})")
            if reason == "commentsDisabled":
                raise CollectorError("이 영상은 댓글이 비활성화되어 있습니다.", "comments_off")
            raise CollectorError(
                f"YouTube API 오류 {res.status_code} {reason}".strip(),
                "not_found" if res.status_code == 404 else "api_key",
            )
        return res.json()

    async def fetch(
        self, url: str, limit: int | None = None, on_progress: ProgressFn | None = None
    ) -> FetchResult:
        """최신순으로 댓글(답글 포함)을 최대 limit 개 가져온다 (설계서 v3 1.3)."""
        limit = limit or settings.MAX_ITEMS_PER_ANALYSIS
        if not self.api_key:
            raise CollectorError("YOUTUBE_API_KEY 가 설정되지 않았습니다.", "api_key")
        video_id = self.external_id(url)
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=15, headers={"User-Agent": settings.HTTP_USER_AGENT}
        )
        units = 0
        try:
            data = await self._get(client, "videos", {"part": "snippet", "id": video_id})
            units += 1
            items = data.get("items", [])
            if not items:
                raise CollectorError("영상을 찾을 수 없습니다 (삭제 또는 비공개).", "not_found")
            sn = items[0]["snippet"]
            post = PostRaw(
                external_id=video_id,
                url=self.normalize_url(url),
                title=sn.get("title"),
                description=sn.get("description"),
                posted_at=_parse_time(sn.get("publishedAt")),
            )

            comments: list[CommentRaw] = []
            need_replies: list[str] = []
            page_token: str | None = None
            complete = True
            limit_reached = False
            for page in range(self.max_pages):
                params = {
                    "part": "snippet,replies",
                    "videoId": video_id,
                    "maxResults": 100,
                    "textFormat": "plainText",
                    "order": "time",
                }
                if page_token:
                    params["pageToken"] = page_token
                data = await self._get(client, "commentThreads", params)
                units += 1
                for thread in data.get("items", []):
                    if len(comments) >= limit:
                        limit_reached = True
                        break
                    top = thread["snippet"]["topLevelComment"]
                    comments.append(self._to_comment(top))
                    replies = thread.get("replies", {}).get("comments", [])
                    if thread["snippet"].get("totalReplyCount", 0) > len(replies):
                        need_replies.append(top["id"])
                    else:
                        room = limit - len(comments)
                        if len(replies) > room:
                            limit_reached = True
                        comments.extend(self._to_comment(r, top["id"]) for r in replies[:room])
                if on_progress:
                    on_progress(len(comments))
                page_token = data.get("nextPageToken")
                if limit_reached or not page_token:
                    break
                if page == self.max_pages - 1:
                    complete = False

            for parent_id in need_replies:
                if len(comments) >= limit:
                    limit_reached = True
                    break
                token: str | None = None
                while len(comments) < limit:
                    params = {
                        "part": "snippet",
                        "parentId": parent_id,
                        "maxResults": 100,
                        "textFormat": "plainText",
                    }
                    if token:
                        params["pageToken"] = token
                    data = await self._get(client, "comments", params)
                    units += 1
                    items = data.get("items", [])
                    room = limit - len(comments)
                    if len(items) > room:
                        limit_reached = True
                    comments.extend(self._to_comment(r, parent_id) for r in items[:room])
                    token = data.get("nextPageToken")
                    if not token:
                        break
                    if len(comments) >= limit:
                        limit_reached = True
                if on_progress:
                    on_progress(len(comments))

            return FetchResult(
                post=post,
                comments=comments,
                # 상한에 걸려 끝까지 못 읽었으면 삭제 감지에 쓰면 안 된다
                complete=complete and not limit_reached,
                limit_reached=limit_reached,
                cost_units=units,
            )
        finally:
            if owns_client:
                await client.aclose()
            # 실패해도 쓴 쿼터는 기록해야 하므로 마지막 사용량을 남긴다
            self.last_units = units

    @staticmethod
    def _to_comment(item: dict, parent_id: str | None = None) -> CommentRaw:
        sn = item["snippet"]
        return CommentRaw(
            external_id=item["id"],
            parent_external_id=parent_id or sn.get("parentId"),
            author_display=sn.get("authorDisplayName"),
            author_platform_id=(sn.get("authorChannelId") or {}).get("value"),
            body=sn.get("textDisplay") or "",
            posted_at=_parse_time(sn.get("publishedAt")),
            updated_at=_parse_time(sn.get("updatedAt")),
        )
