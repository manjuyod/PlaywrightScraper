import asyncio
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import pytest
from playwright.async_api import async_playwright

from scraper import agenda
from scraper.agenda import is_agenda_eligible
from scraper.portals import LoginError, get_portal
from scraper.portals.aeries_agenda import AeriesAgendaUnavailable
from scraper.runner import student_from_context


ENTRY = "https://login.classlink.com/my/nmusd"
HOME = "https://myapps.classlink.com/home"
SCHOOLOGY = "https://nmusd.schoology.com/home"


@pytest.mark.parametrize("stored", ["classlink", "unknown"])
def test_only_nmusd_classlink_students_gain_agenda_support(stored):
    def student(url):
        return student_from_context({
            "crmstudentid": 1, "portal": stored, "portal1": url,
            "p1username": "test", "p1password": "test",
        })

    assert student(ENTRY)["portal"] == "classlink"
    assert is_agenda_eligible(student(ENTRY))
    for other in ("https://login.classlink.com/my/other",
                  "https://login.classlink.com/my/nmusd-other",
                  "https://other.example/?continue=" + ENTRY):
        assert not is_agenda_eligible(student(other))


def test_report_only_aeries_preserves_failure_and_secondary_schoology_slot(monkeypatch):
    async def collect(browser, student, slot, **kwargs):
        if slot.number == 1:
            raise AeriesAgendaUnavailable()
        return {"2026-11-16": {"Math": {"due": [{"title": "Example"}]}}}

    student = student_from_context({
        "crmstudentid": 1, "portal1": "https://aeriesportal.nmusd.us",
        "p1username": "test", "p1password": "test", "portal2": ENTRY,
        "p2username": "district-user", "p2password": "district-password",
    })
    monkeypatch.setattr(agenda, "_collect_slot", collect)
    report = AsyncMock()
    result, _ = asyncio.run(agenda.fetch_agenda(object(), student, on_slot_result=report))
    assert result.failures == {"agenda1": "unsupported_portal"}
    assert result.bundle["agenda2"]["portal"] == "classlink"
    assert result.bundle["agenda2"]["weeks"]
    assert {call.args[0]: call.args[2] for call in report.await_args_list} == {
        "agenda1": "unsupported_portal", "agenda2": None,
    }


@pytest.mark.parametrize("target", ["_blank", "_self", "rejected", "verification"])
def test_nmusd_login_uses_published_tile_and_labels_only_explicit_rejection(target):
    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            ctx = await browser.new_context()
            page = await ctx.new_page()
            submits = []

            async def serve(route):
                url = route.request.url.split("?")[0]
                if url == ENTRY:
                    html = '<form action="/submit"><input id="username"><input id="password" type="password"><button>Sign In</button></form>'
                elif urlsplit(url).path == "/submit":
                    submits.append(1)
                    if target == "rejected":
                        html = '<p role="alert">Invalid username or password</p>'
                    elif target == "verification":
                        html = '<p>Verify your identity</p>'
                    else:
                        html = f"<script>location.replace('{HOME}')</script>"
                elif url == HOME:
                    html = f'<a href="{SCHOOLOGY}" target="{target}"><p>Schoology</p></a>'
                elif url == SCHOOLOGY:
                    html = "<main>Course Dashboard</main>"
                else:
                    await route.abort()
                    return
                await route.fulfill(content_type="text/html", body=html)

            await ctx.route("**/*", serve)
            engine = get_portal("classlink")(page, "test", "test", ENTRY)
            try:
                if target == "rejected":
                    with pytest.raises(LoginError):
                        await engine.login()
                elif target == "verification":
                    with pytest.raises(RuntimeError, match="interaction_required"):
                        await engine.login()
                else:
                    await engine.login()
                    assert engine.page.url == SCHOOLOGY
                assert len(submits) == 1
            finally:
                await browser.close()

    asyncio.run(run())
