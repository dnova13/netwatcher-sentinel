"""스크립트가 실행돼야 댓글이 나오는 페이지를 헤드리스 브라우저로 연다.

브라우저로 위장하지 않고(User-Agent 뒤에 프로그램 이름), 로그인·캡차를 우회하지 않는다.
페이지가 스스로 부르는 주소도 내부망이거나 robots.txt 가 막으면 요청하지 않는다.
"""

from urllib.parse import urlparse

from app.core.config import settings
from app.core.netguard import assert_public_url
from collectors.base import CollectorError
from collectors.http import PoliteClient

_SKIP = {"image", "media", "font"}
_DATA = {"document", "xhr", "fetch"}


async def guard_route(route, http: PoliteClient | None, skip: set[str] = _SKIP) -> None:
    req = route.request
    if urlparse(req.url).scheme in ("data", "blob", "about"):
        await route.continue_()
        return
    try:
        if req.resource_type in skip:
            raise CollectorError("필요 없는 파일")
        await assert_public_url(req.url)
        if http is not None and req.resource_type in _DATA and not await http.allowed(req.url):
            raise CollectorError("robots.txt")
    except CollectorError:
        await route.abort()
        return
    await route.continue_()


async def render_html(url: str, http: PoliteClient) -> str:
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
                    user_agent=ua, locale="ko-KR", timezone_id="Asia/Seoul",
                    viewport={"width": 1280, "height": 900}, service_workers="block",
                )  # fmt: skip
                await context.route("**/*", lambda r: guard_route(r, http))
                page = await context.new_page()
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
                if resp is not None and resp.status >= 400:
                    raise CollectorError(f"사이트가 HTTP {resp.status} 를 돌려줬습니다.")
                for _ in range(4):  # 스크롤해야 댓글을 불러오는 사이트
                    await page.mouse.wheel(0, 1200)
                    await page.wait_for_timeout(700)
                try:
                    await page.wait_for_load_state("networkidle", timeout=8_000)
                except PlaywrightError:
                    pass
                return await page.content()
            finally:
                await browser.close()
    except PlaywrightError as e:
        raise CollectorError(f"페이지를 열지 못했습니다: {e.message.splitlines()[0]}") from e
