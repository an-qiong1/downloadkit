"""Regression tests for isolated Douyin login probes."""

import pytest

from downloadkit.douyin_browser import DouyinBrowser


class FakePage:
    def __init__(self, url="about:blank", response=None):
        self.url = url
        self.response = response or {"ok": True, "logged_in": True, "msg": "ok"}
        self.closed = False
        self.navigations = []

    async def goto(self, url, **kwargs):
        self.navigations.append(url)
        self.url = url

    async def wait_for_timeout(self, _milliseconds):
        return None

    async def evaluate(self, _script, _args):
        return self.response

    async def close(self):
        self.closed = True


class FakeContext:
    def __init__(self, main_page):
        self.pages = [main_page]
        self.created = []

    async def new_page(self):
        page = FakePage()
        self.pages.append(page)
        self.created.append(page)
        return page


def make_browser(monkeypatch, tmp_path, context):
    browser = DouyinBrowser(profile_dir=tmp_path)
    browser._ctx = context

    async def no_start():
        return None

    monkeypatch.setattr(browser, "start", no_start)
    return browser


@pytest.mark.asyncio
async def test_login_probe_uses_and_closes_isolated_page(monkeypatch, tmp_path):
    main_page = FakePage("https://www.douyin.com/user/login")
    context = FakeContext(main_page)
    browser = make_browser(monkeypatch, tmp_path, context)

    logged_in, detail = await browser.check_login_via_api()

    assert (logged_in, detail) == (True, "ok")
    assert len(context.created) == 1
    assert context.created[0].closed is True
    assert context.created[0].navigations
    assert main_page.url == "https://www.douyin.com/user/login"
    assert main_page.navigations == []
    assert main_page.closed is False


@pytest.mark.asyncio
async def test_login_probe_closes_isolated_page_after_navigation_failure(monkeypatch, tmp_path):
    class FailingPage(FakePage):
        async def goto(self, url, **kwargs):
            self.navigations.append(url)
            raise RuntimeError("navigation aborted")

    class FailingContext(FakeContext):
        async def new_page(self):
            page = FailingPage()
            self.pages.append(page)
            self.created.append(page)
            return page

    main_page = FakePage("about:blank")
    context = FailingContext(main_page)
    browser = make_browser(monkeypatch, tmp_path, context)

    logged_in, detail = await browser.check_login_via_api()

    assert logged_in is False
    assert "navigation aborted" in detail
    assert context.created[0].closed is True
    assert main_page.navigations == []
