import asyncio
from unittest.mock import AsyncMock

import pytest
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

from scraper.portals.aeries import Aeries
from scraper.portals.aeries_agenda import (
    AeriesAgendaError,
    AeriesAgendaUnavailable,
    collect_aeries_agenda,
)
from scraper.portals.aeries_gradebook import is_trusted_aeries_url, parse_nmusd_report_card


LEGACY = "https://aeriesportal.nmusd.us"
CURRENT = "https://newportmesausd.aeries.net"
TUSTIN_LEGACY = "https://parentnet.tustin.k12.ca.us"
TUSTIN = "https://tustinusd.aeries.net"


@pytest.mark.parametrize("configured, current, expected", [
    (LEGACY, CURRENT, True),
    (CURRENT, CURRENT, True),
    (CURRENT, LEGACY, False),
    (TUSTIN_LEGACY, TUSTIN, True),
    (TUSTIN_LEGACY, CURRENT, False),
    (LEGACY, TUSTIN, False),
    (LEGACY, "https://newportmesausd.aeries.net.example.org", False),
    (LEGACY, "http://newportmesausd.aeries.net", False),
    (LEGACY, CURRENT + ":444", False),
    (LEGACY, CURRENT + ":0", False),
    (LEGACY, "https://@newportmesausd.aeries.net", False),
    (LEGACY + ":8443", CURRENT, False),
    ("https://other.aeries.net", CURRENT, False),
    ("https://other.aeries.net", "https://other.aeries.net", True),
])
def test_trusts_only_same_origin_and_verified_district_redirects(configured, current, expected):
    assert is_trusted_aeries_url(current + "/student/Dashboard.aspx", configured) is expected


REPORT = """<table>
  <tr id="math_ReadRow1"><td data-tcfc="CRS.CO"><label>Course</label>Math</td>
    <td data-tcfc="GRD.M1"><label>Progress</label>74</td>
    <td data-tcfc="GRD.M2"><label>Quarter</label>A</td>
    <td data-tcfc="GRD.M3"><label>Quarter</label>&nbsp;</td></tr>
  <tr id="art_ReadRow1"><td data-tcfc="CRS.CO">Art</td>
    <td data-tcfc="GRD.M1">0%</td><td data-tcfc="GRD.M2"></td></tr>
  <tr id="music_ReadRow1"><td data-tcfc="CRS.CO">Music</td>
    <td data-tcfc="GRD.M2">72%</td><td data-tcfc="GRD.M10">82.5%</td></tr>
  <tr id="science_ReadRow1"><td data-tcfc="CRS.CO">Science</td>
    <td data-tcfc="GRD.M1"><label>Grade</label></td><td data-tcfc="GRD.M2">N/A</td>
    <td data-tcfc="GRD.CIT">95</td></tr>
</table>"""


def test_report_labels_and_unavailable_marks_do_not_produce_grades():
    html = '''<table><tr id="x_ReadRow1"><td data-tcfc="CRS.CO">Math</td>
      <td data-tcfc="GRD.M1"><label>A</label>&nbsp;</td>
      <td data-tcfc="GRD.M2"><label>2</label>N/A</td>
      <td data-tcfc="GRD.M2COMMENT">99</td></tr></table>'''
    assert parse_nmusd_report_card(html) == {}


@pytest.mark.parametrize("configured, expected", [
    (LEGACY, {"MATH": 95.0, "ART": 0.0, "MUSIC": 82.5}),
    (CURRENT, {"MATH": 95.0, "ART": 0.0, "MUSIC": 82.5}),
    ("https://another.aeries.net", {"MATH": 95.0}),
])
def test_report_card_reads_published_marking_periods_only_for_newport_mesa(configured, expected):
    page = AsyncMock()
    host = CURRENT if configured == LEGACY else configured
    page.url = host + "/student/Dashboard.aspx"
    engine = Aeries(page, "student", "password", configured + "/student/LoginParent.aspx")
    engine._dashboard_snapshot = AsyncMock(return_value=BeautifulSoup('<div id="divClass"></div>', "html.parser"))

    async def open_report():
        page.url = host + "/student/Grades.aspx"
        return True

    engine.nav_to_grades = open_report
    page.content.return_value = REPORT
    assert asyncio.run(engine.fetch_grades()) == expected


MENU = '''<nav><a id="NavMainGrades">Grades</a>
    <a id="NavSubGrades" href="Grades.aspx">Grades</a>
    <a href="Transcripts.aspx">Transcripts</a></nav>'''


def test_newport_student_without_class_cards_opens_own_grades_without_switching_students():
    page = AsyncMock()
    page.url = CURRENT + "/student/Dashboard.aspx"
    engine = Aeries(page, "student", "password", LEGACY)
    engine._dashboard_snapshot = AsyncMock(return_value=BeautifulSoup(MENU, "html.parser"))

    async def open_report():
        page.url = CURRENT + "/student/Grades.aspx"
        return True

    engine.nav_to_grades = open_report
    page.content.return_value = REPORT
    assert asyncio.run(engine.fetch_grades())["MUSIC"] == 82.5
    page.click.assert_not_awaited()


def test_report_navigation_to_another_tenant_is_rejected_before_reading_marks():
    page = AsyncMock()
    page.url = CURRENT + "/student/Dashboard.aspx"
    engine = Aeries(page, "student", "password", LEGACY)
    engine._dashboard_snapshot = AsyncMock(return_value=BeautifulSoup(MENU, "html.parser"))

    async def other_district_report():
        page.url = TUSTIN + "/student/Grades.aspx"
        return True

    engine.nav_to_grades = other_district_report
    with pytest.raises(RuntimeError, match="origin_unverified"):
        asyncio.run(engine.fetch_grades())
    page.content.assert_not_awaited()


def test_narrow_dashboard_uses_only_newport_mesas_published_report_link():
    async def run():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            try:
                page = await browser.new_page(viewport={"width": 929, "height": 917})
                page.set_default_timeout(500)
                hidden_menu = '''<style>@media(max-width: 960px) { nav { display: none } }</style>
                    <button id="AeriesFullPageHamburger">Menu</button>''' + MENU
                await page.route("**/*", lambda route: route.fulfill(
                    body=REPORT if route.request.url.endswith("Grades.aspx") else hidden_menu,
                    content_type="text/html",
                ))
                await page.goto(CURRENT + "/student/Dashboard.aspx")
                engine = Aeries(page, "student", "password", LEGACY)
                assert await engine.nav_to_grades()
                assert page.url == CURRENT + "/student/Grades.aspx"

                await page.goto(CURRENT + "/student/Dashboard.aspx")
                await page.locator("#NavSubGrades").evaluate(
                    "(a, url) => a.href = url", TUSTIN + "/student/Grades.aspx",
                )
                with pytest.raises(RuntimeError, match="origin_unverified"):
                    await engine.nav_to_grades()
                assert page.url == CURRENT + "/student/Dashboard.aspx"
            finally:
                await browser.close()

    asyncio.run(run())


def test_another_district_still_uses_the_grades_menu(monkeypatch):
    page = AsyncMock()
    page.url = "https://other.aeries.net/student/Dashboard.aspx"
    page.locator = lambda selector: AsyncMock()
    engine = Aeries(page, "student", "password", page.url)
    monkeypatch.setattr("scraper.portals.aeries.exists", AsyncMock(return_value=True))
    monkeypatch.setattr("scraper.portals.aeries.wait_after_nav", AsyncMock())
    assert asyncio.run(engine.nav_to_grades())
    assert [call.args[0] for call in page.click.await_args_list] == ["#NavMainGrades", "#NavSubGrades"]
    page.goto.assert_not_awaited()


def test_confirmed_newport_menu_without_assignment_access_is_unavailable():
    page = AsyncMock()
    page.url = CURRENT + "/student/Dashboard.aspx"
    page.content.return_value = MENU
    selector = AsyncMock()
    selector.is_visible.return_value = False
    page.locator = lambda _: selector
    with pytest.raises(AeriesAgendaUnavailable, match="aeries_agenda_unavailable"):
        asyncio.run(Aeries(page, "student", "password", LEGACY).get_agenda())
    page.goto.assert_not_awaited()


@pytest.mark.parametrize("dashboard, final", [
    (MENU + '<a href="GradebookSummary.aspx">Gradebook</a>', "GradebookDetails.aspx"),
    (MENU + '<a href="GradebookDetails.aspx">Gradebook Details</a>', "GradebookDetails.aspx"),
    ("<html><body>Loading...</body></html>", "LoginParent.aspx"),
])
def test_available_or_incomplete_menus_keep_normal_agenda_collection(dashboard, final):
    page = AsyncMock()
    page.url = CURRENT + "/student/Dashboard.aspx"
    page.content.return_value = dashboard

    async def navigate(url, **kwargs):
        page.url = CURRENT + "/student/" + final

    page.goto.side_effect = navigate
    selector = AsyncMock()
    selector.is_visible.return_value = False
    page.locator = lambda _: selector
    page.evaluate.return_value = [{
        "course": "Math", "html": '<div id="test_assignmentsView"></div>',
    }]
    if final == "LoginParent.aspx":
        with pytest.raises(AeriesAgendaError, match="origin_unverified"):
            asyncio.run(collect_aeries_agenda(page, login_url=LEGACY))
    else:
        assert asyncio.run(collect_aeries_agenda(page, login_url=LEGACY)) == []
        page.evaluate.assert_awaited_once()
    page.goto.assert_awaited_once()
