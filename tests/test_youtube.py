import httpx
import pytest
import respx

from collectors.base import CollectorError, QuotaExceededError
from collectors.youtube import API_BASE, YouTubeAdapter

VID = "dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.youtube.com/watch?v={VID}",
        f"https://youtube.com/watch?v={VID}&t=42s&si=abc",
        f"https://m.youtube.com/watch?v={VID}",
        f"https://youtu.be/{VID}?si=tracking",
        f"https://www.youtube.com/shorts/{VID}",
        f"https://www.youtube.com/live/{VID}",
        f"youtube.com/watch?v={VID}",
    ],
)
def test_url_variants_normalize_to_watch_url(url: str) -> None:
    a = YouTubeAdapter(api_key="k")
    assert a.match(url)
    assert a.normalize_url(url) == f"https://www.youtube.com/watch?v={VID}"


@pytest.mark.parametrize(
    "url",
    ["https://www.youtube.com/@channel", "https://example.com/watch?v=" + VID, "https://youtu.be/"],
)
def test_non_video_urls_do_not_match(url: str) -> None:
    assert not YouTubeAdapter(api_key="k").match(url)


def _comment(
    cid: str, text: str, author: str = "작성자", channel: str = "UCaaaaaaaaaaaaaaaaaaaaaa"
):
    return {
        "id": cid,
        "snippet": {
            "textDisplay": text,
            "authorDisplayName": author,
            "authorChannelId": {"value": channel},
            "publishedAt": "2026-12-17T10:00:00Z",
            "updatedAt": "2026-12-17T10:00:00Z",
        },
    }


def _thread(cid: str, text: str, replies: list | None = None, total: int | None = None):
    replies = replies or []
    return {
        "snippet": {
            "topLevelComment": _comment(cid, text),
            "totalReplyCount": len(replies) if total is None else total,
        },
        "replies": {"comments": replies},
    }


@respx.mock
async def test_fetch_paginates_and_loads_extra_replies() -> None:
    respx.get(f"{API_BASE}/videos").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "snippet": {
                            "title": "제목",
                            "description": "설명" * 200,
                            "publishedAt": "2026-12-16T00:00:00Z",
                        }
                    }
                ]
            },
        )
    )
    threads = respx.get(f"{API_BASE}/commentThreads")
    threads.side_effect = [
        httpx.Response(
            200,
            json={
                "items": [_thread("t1", "첫 댓글", [_comment("t1.r1", "답글")])],
                "nextPageToken": "P2",
            },
        ),
        # 답글이 7개인데 5개만 딸려 온 스레드 → comments.list 로 전부 다시 가져와야 한다
        httpx.Response(200, json={"items": [_thread("t2", "둘째", [], total=7)]}),
    ]
    respx.get(f"{API_BASE}/comments").mock(
        return_value=httpx.Response(
            200, json={"items": [_comment(f"t2.r{i}", f"답{i}") for i in range(7)]}
        )
    )

    res = await YouTubeAdapter(api_key="k").fetch(f"https://youtu.be/{VID}")

    assert res.post.title == "제목"
    assert len(res.post.context()) <= len("제목") + 1 + 201  # 제목 + 설명 앞 200자
    assert [c.external_id for c in res.comments] == ["t1", "t1.r1", "t2"] + [
        f"t2.r{i}" for i in range(7)
    ]
    assert res.comments[1].parent_external_id == "t1"
    assert res.comments[3].parent_external_id == "t2"
    assert res.comments[0].author_platform_id == "UCaaaaaaaaaaaaaaaaaaaaaa"
    assert res.complete is True
    assert res.cost_units == 4  # videos 1 + commentThreads 2 + comments 1
    assert threads.calls[1].request.url.params["pageToken"] == "P2"
    assert threads.calls[0].request.url.params["key"] == "k"


@respx.mock
async def test_page_limit_marks_result_incomplete() -> None:
    respx.get(f"{API_BASE}/videos").mock(
        return_value=httpx.Response(200, json={"items": [{"snippet": {"title": "t"}}]})
    )
    respx.get(f"{API_BASE}/commentThreads").mock(
        return_value=httpx.Response(200, json={"items": [_thread("x", "a")], "nextPageToken": "N"})
    )
    res = await YouTubeAdapter(api_key="k", max_pages=2).fetch(f"https://youtu.be/{VID}")
    # 끝까지 못 읽었으면 삭제 감지에 쓰면 안 된다
    assert res.complete is False


@respx.mock
async def test_comments_disabled_and_quota_errors() -> None:
    respx.get(f"{API_BASE}/videos").mock(
        return_value=httpx.Response(200, json={"items": [{"snippet": {"title": "t"}}]})
    )
    route = respx.get(f"{API_BASE}/commentThreads")

    route.mock(
        return_value=httpx.Response(
            403, json={"error": {"errors": [{"reason": "commentsDisabled"}]}}
        )
    )
    with pytest.raises(CollectorError, match="비활성화"):
        await YouTubeAdapter(api_key="k").fetch(f"https://youtu.be/{VID}")

    route.mock(
        return_value=httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}})
    )
    adapter = YouTubeAdapter(api_key="k")
    with pytest.raises(QuotaExceededError):
        await adapter.fetch(f"https://youtu.be/{VID}")
    assert adapter.last_units == 1  # 실패해도 videos 호출분은 기록


@respx.mock
async def test_missing_video() -> None:
    respx.get(f"{API_BASE}/videos").mock(return_value=httpx.Response(200, json={"items": []}))
    with pytest.raises(CollectorError, match="찾을 수 없습니다"):
        await YouTubeAdapter(api_key="k").fetch(f"https://youtu.be/{VID}")


@respx.mock
async def test_limit_stops_at_newest_n_comments() -> None:
    """v3: 최신순 최대 limit 개. 상한에 걸리면 limit_reached 이고 삭제 감지 금지."""
    respx.get(f"{API_BASE}/videos").mock(
        return_value=httpx.Response(200, json={"items": [{"snippet": {"title": "t"}}]})
    )
    threads = respx.get(f"{API_BASE}/commentThreads")
    threads.mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [_thread(f"c{i}", "a", [_comment(f"c{i}.r", "답")]) for i in range(3)],
                "nextPageToken": "N",
            },
        )
    )
    seen: list[int] = []
    res = await YouTubeAdapter(api_key="k").fetch(
        f"https://youtu.be/{VID}", limit=5, on_progress=seen.append
    )
    assert [c.external_id for c in res.comments] == ["c0", "c0.r", "c1", "c1.r", "c2"]
    assert res.limit_reached is True and res.complete is False
    assert threads.call_count == 1  # 상한에 도달하면 다음 페이지를 읽지 않는다
    assert seen == [5]


@respx.mock
async def test_under_limit_is_complete() -> None:
    respx.get(f"{API_BASE}/videos").mock(
        return_value=httpx.Response(200, json={"items": [{"snippet": {"title": "t"}}]})
    )
    respx.get(f"{API_BASE}/commentThreads").mock(
        return_value=httpx.Response(200, json={"items": [_thread("a", "x"), _thread("b", "y")]})
    )
    res = await YouTubeAdapter(api_key="k").fetch(f"https://youtu.be/{VID}", limit=2)
    assert len(res.comments) == 2
    assert res.limit_reached is False and res.complete is True
