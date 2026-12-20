"""Playwright 로 게시글을 열어 증거를 확보한다 (설계서 9.1 3).

확보 항목: 전체 페이지 스크린샷, 해당 댓글(또는 글) 영역 스크린샷, HTML, MHTML, 확보 기록(manifest).
- 브라우저로 위장하지 않는다: 기본 User-Agent 뒤에 이 프로그램 이름을 붙인다
- 로그인·캡차 우회는 하지 않는다. 안 열리면 실패로 남기고 사람이 직접 캡처해 올린다 (9.4)
"""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.core.config import settings
from site_learner.render import guard_route


class CaptureError(Exception):
    pass


@dataclass(slots=True)
class CapturedFile:
    kind: str  # screenshot_full | screenshot_item | html | mhtml | manifest
    data: bytes
    content_type: str
    ext: str


@dataclass(slots=True)
class Capture:
    url: str
    final_url: str
    http_status: int | None
    item_found: bool
    captured_at: datetime
    files: list[CapturedFile] = field(default_factory=list)


def item_selector(platform: str | None, kind: str, external_id: str) -> str | None:
    """후보가 가리키는 댓글(글) 영역. 못 찾으면 전체 화면만 남긴다."""
    if platform == "youtube":
        # &lc=<댓글 ID> 로 열면 그 댓글이 '강조된 댓글'로 맨 위에 온다
        return "ytd-comment-thread-renderer"
    if platform == "ruliweb":
        return ".board_main_view" if kind == "post" else f"#ct_{external_id}"
    if platform == "dc":
        return ".view_content_wrap"
    return None


async def capture_page(url: str, selector: str | None, platform: str | None = None) -> Capture:
    from playwright.async_api import Error as PlaywrightError
    from playwright.async_api import async_playwright

    timeout = settings.CAPTURE_TIMEOUT_SECONDS * 1000
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                probe = await browser.new_page()
                ua = f"{await probe.evaluate('navigator.userAgent')} {settings.HTTP_USER_AGENT}"
                await probe.close()
                context = await browser.new_context(
                    user_agent=ua,
                    viewport={"width": 1280, "height": 900},
                    locale="ko-KR",
                    timezone_id="Asia/Seoul",
                )
                if platform == "generic":
                    # 처음 보는 사이트: 페이지가 내부망 주소를 부르지 못하게 막는다
                    await context.route("**/*", lambda r: guard_route(r, None, skip=set()))
                page = await context.new_page()
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
                try:
                    await page.wait_for_load_state("networkidle", timeout=15_000)
                except PlaywrightError:
                    pass  # 광고·실시간 요청이 끝나지 않는 사이트가 많다
                if platform == "youtube":
                    # 댓글은 스크롤해야 불러온다
                    for _ in range(4):
                        await page.mouse.wheel(0, 900)
                        await page.wait_for_timeout(1200)
                captured_at = datetime.now(UTC)
                files = [
                    CapturedFile(
                        "screenshot_full",
                        await page.screenshot(full_page=True, timeout=timeout),
                        "image/png",
                        "png",
                    )
                ]
                item_found = False
                if selector:
                    loc = page.locator(selector).first
                    try:
                        await loc.wait_for(state="visible", timeout=10_000)
                        await loc.scroll_into_view_if_needed()
                        files.append(
                            CapturedFile(
                                "screenshot_item", await loc.screenshot(), "image/png", "png"
                            )
                        )
                        item_found = True
                    except PlaywrightError:
                        item_found = False
                html = (await page.content()).encode("utf-8")
                files.append(CapturedFile("html", html, "text/html; charset=utf-8", "html"))
                try:
                    cdp = await context.new_cdp_session(page)
                    snap = await cdp.send("Page.captureSnapshot", {"format": "mhtml"})
                    files.append(
                        CapturedFile(
                            "mhtml", snap["data"].encode("utf-8"), "multipart/related", "mhtml"
                        )
                    )
                except PlaywrightError:
                    pass
                result = Capture(
                    url=url,
                    final_url=page.url,
                    http_status=resp.status if resp else None,
                    item_found=item_found,
                    captured_at=captured_at,
                    files=files,
                )
                await context.close()
            finally:
                await browser.close()
    except PlaywrightError as e:
        raise CaptureError(f"페이지를 열지 못했습니다: {e.message.splitlines()[0]}") from e
    if result.http_status and result.http_status >= 400:
        raise CaptureError(f"페이지가 HTTP {result.http_status} 를 돌려줬습니다 (삭제·차단 가능).")
    return result


def manifest(cap: Capture, extra: dict, hashes: dict[str, str]) -> CapturedFile:
    """확보 기록: 무엇을 언제 어떤 환경에서 확보했는지와 파일별 해시."""
    body = {
        "url": cap.url,
        "final_url": cap.final_url,
        "http_status": cap.http_status,
        "captured_at": cap.captured_at.isoformat(),
        "item_found": cap.item_found,
        "files_sha256": hashes,
        "tool": f"{settings.APP_NAME} (Playwright Chromium)",
        **extra,
    }
    data = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
    return CapturedFile("manifest", data, "application/json", "json")
