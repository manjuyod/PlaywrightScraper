from __future__ import annotations

import asyncio
from urllib.parse import urlsplit

import pytest
from playwright.async_api import async_playwright

from scraper.agenda import is_agenda_eligible
from scraper.portals import LoginError, get_portal
from scraper.runner import student_from_context


@pytest.mark.parametrize(
    "entry",
    [
        "https://stargate.wcpss.net",
        "https://wakeid.wcpss.net/",
        "https://stargate.wcpss.net/idp/AuthnEngine#/authn",
        "wake id portal",
    ],
)
def test_wakeid_entries_are_runnable_for_grades_and_agenda(entry: str) -> None:
    student = student_from_context(
        {
            "crmstudentid": 123,
            "portal": "unknown",
            "portal1": entry,
            "p1username": "test-student",
            "p1password": "test-password",
        }
    )
    assert student["portal"] == "wakeid"
    assert is_agenda_eligible(student)


@pytest.mark.parametrize("strict_csp", [False, True])
def test_wakeid_login_reaches_campus_through_the_ncedcloud_handoff(
    strict_csp: bool,
) -> None:
    engine_type = get_portal("wakeid")

    async def run() -> None:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            context = await browser.new_context()
            observed: list[str] = []

            async def serve(route) -> None:
                parsed = urlsplit(route.request.url)
                observed.append(parsed.hostname + parsed.path)
                if (
                    parsed.hostname == "idp.ncedcloud.org"
                    and parsed.path == "/login.js"
                ):
                    await route.fulfill(
                        content_type="text/javascript",
                        body="""document.querySelector('button').onclick = () => {
                            if (document.querySelector('input').value !== 'test-student') {
                                document.body.textContent = 'Authentication Failed';
                                return;
                            }
                            setTimeout(() => {
                                location.href = 'https://920.ncsis.gov/campus/nav-wrapper/student/portal/student/home';
                            }, 300);
                        };""",
                    )
                    return
                if parsed.hostname == "wakeid.wcpss.net":
                    html = '<script>location.href="https://stargate.wcpss.net/idp/AuthnEngine"</script>'
                elif (
                    parsed.hostname == "stargate.wcpss.net"
                    and parsed.path == "/idp/AuthnEngine"
                ):
                    html = """<input aria-label="Username"><button>Continue to Log In</button>
                    <script>
                    document.querySelector('button').onclick = () => {
                        if (document.querySelector('input').value !== 'test-student') {
                            document.body.textContent = 'Authentication Failed';
                            return;
                        }
                        document.body.innerHTML = `<input type="password" placeholder="Password">
                            <button>Continue to Log In</button>`;
                        const readyAt = Date.now() + 1000;
                        document.querySelector('button').onclick = () => {
                            if (Date.now() < readyAt) return;
                            if (document.querySelector('input').value !== 'test-password') {
                                document.body.textContent = 'Authentication Failed';
                                return;
                            }
                            location.href = '/p/portal';
                        };
                    };
                    </script>"""
                elif (
                    parsed.hostname == "stargate.wcpss.net"
                    and parsed.path == "/p/portal"
                ):
                    html = '<a target="_blank" href="https://920.ncsis.gov/campus/portal/students/psu920wakeco.jsp">NCSIS (Infinite Campus Student)</a>'
                elif parsed.hostname == "920.ncsis.gov" and parsed.path.endswith(
                    ".jsp"
                ):
                    html = '<a href="https://idp.ncedcloud.org/idp/AuthnEngine">NCEdCloud</a>'
                elif parsed.hostname == "idp.ncedcloud.org":
                    html = '<input id="identification"><button>Go</button><script src="/login.js"></script>'
                elif parsed.hostname == "920.ncsis.gov":
                    html = "<main>Campus Student</main>"
                else:
                    raise AssertionError("Unexpected navigation origin")
                headers = (
                    {"Content-Security-Policy": "script-src 'self'"}
                    if strict_csp and parsed.hostname == "idp.ncedcloud.org"
                    else {}
                )
                await route.fulfill(
                    content_type="text/html", body=html, headers=headers
                )

            await context.route("**/*", serve)
            page = await context.new_page()
            engine = engine_type(
                page, "test-student", "test-password", "wake id portal"
            )
            try:
                await engine.login()
                assert engine.page is not page
                assert (
                    engine.page.url
                    == "https://920.ncsis.gov/campus/nav-wrapper/student/portal/student/home"
                )
                assert "idp.ncedcloud.org/idp/AuthnEngine" in observed
                assert (
                    await engine.page.locator("main").inner_text() == "Campus Student"
                )
            finally:
                await browser.close()

    asyncio.run(run())


def test_wakeid_rejects_untrusted_entry_before_navigation() -> None:
    engine_type = get_portal("wakeid")

    async def run() -> None:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            page = await browser.new_page()
            try:
                engine = engine_type(
                    page,
                    "test-student",
                    "test-password",
                    "https://stargate.wcpss.net.attacker.test",
                )
                with pytest.raises(RuntimeError, match="wakeid_invalid_entry"):
                    await engine.login()
                assert page.url == "about:blank"
            finally:
                await browser.close()

    asyncio.run(run())


def test_wakeid_rejected_password_is_a_login_failure() -> None:
    engine_type = get_portal("wakeid")

    async def run() -> None:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            context = await browser.new_context()

            async def serve(route) -> None:
                if urlsplit(route.request.url).hostname == "wakeid.wcpss.net":
                    html = '<script>location.href="https://stargate.wcpss.net/idp/AuthnEngine"</script>'
                else:
                    html = """<input aria-label="Username"><button onclick="
                      document.body.innerHTML = `<input type='password' placeholder='Password'>
                      <button onclick='document.body.innerHTML=\u0026quot;Authentication Failed\u0026quot;'>Continue to Log In</button>`;
                    ">Continue to Log In</button>"""
                await route.fulfill(content_type="text/html", body=html)

            await context.route("**/*", serve)
            page = await context.new_page()
            try:
                engine = engine_type(
                    page, "test-student", "test-password", "https://stargate.wcpss.net"
                )
                with pytest.raises(LoginError):
                    await engine.login()
            finally:
                await browser.close()

    asyncio.run(run())
