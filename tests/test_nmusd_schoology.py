import asyncio
from datetime import date, datetime
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from scraper.portals.nmusd_schoology import (
    SchoologyReportError,
    collect_nmusd_schoology_agenda,
    collect_nmusd_schoology_grades,
    parse_nmusd_schoology_agenda,
    parse_nmusd_schoology_grades,
)


def _course(name, summary, rows=""):
    return f"""<div class="gradebook-course">
        <div class="gradebook-course-title"><a>{name}: Period 1<span class="visually-hidden">Course</span></a></div>
        <div class="gradebook-course-grades"><div class="summary-course">
          <span class="course-grade-value">{summary}</span></div>
          <table>{rows}</table></div></div>"""


def _assignment(number, grade, *, due="11/18/26 8:15am", extra="", category="p-c"):
    date_html = (
        f'<span class="due-date"><span class="visually-hidden">Due </span>{due}</span>'
        if due
        else ""
    )
    return f"""<tr class="report-row item-row {extra}" data-parent-id="{category}">
        <th class="title-column"><span class="title"><a href="/assignment/{number}">Task {number}<span class="visually-hidden">Assignment</span></a></span>{date_html}</th>
        <td class="grade-column">{grade}</td></tr>"""


def _score(earned, possible, rubric=False):
    selector = "rubric-grade-value" if rubric else "rounded-grade"
    return f'<span class="awarded-grade"><span class="{selector}">{earned}</span></span><span class="max-grade">/ {possible}</span>'


def _feed(*events):
    return (
        '<div class="upcoming-events"><div class="upcoming-list">'
        + "".join(events)
        + "</div></div>"
    )


def _event(path, name, *, day=18, timed=True):
    stamp = int(
        datetime(
            2026, 11, day, 8, 15, tzinfo=ZoneInfo("America/Los_Angeles")
        ).timestamp()
    )
    time_label = "8:15 am" if timed else ""
    return f"""<div class="upcoming-event course-event hidden-important" data-start="{stamp}">
        <span class="event-title"><a href="{path}">{name}</a></span>
        <span class="event-subtitle">Due November {day}, 2026 at {time_label}</span>
        <div class="realm-main-titles"><span class="realm-title-course">Geometry</span> : Period 1</div>
        </div>"""


def test_course_grades_prefer_numeric_summary_and_skip_ungraded_courses():
    summary = '<span class="alpha-grade">B+</span> <span class="numeric-grade">(88.75%)</span>'
    rows = _assignment(2, _score(1, 10))
    html = (
        _course("Geometry", summary, rows)
        + _course("Art", '<span class="alpha-grade">A-</span>')
        + _course("Advisory", '<span class="no-grade">N/G</span>')
    )

    assert parse_nmusd_schoology_grades(html) == {"GEOMETRY": 88.75, "ART": 90.0}


def test_agenda_merges_submission_feeds_with_dated_gradebook_items():
    blank = '<span class="no-grade">—</span>'
    missing = '<span class="exception-icon missing"></span>' + blank
    excused = '<span class="exception-icon excused"></span>' + blank
    category = '<tr class="category-row" data-id="p-c"><th><span class="title">Formative<span class="visually-hidden">Category</span></span></th></tr>'
    rows = category + "".join(
        [
            _assignment(1, missing, due="11/12/26"),
            _assignment(2, _score(5.5, 10, rubric=True)),
            _assignment(3, blank),
            _assignment(4, blank, due="11/10/26 8:15am"),
            _assignment(5, _score(8, 10)),
            _assignment(6, excused),
            _assignment(7, _score(0, 10)),
            _assignment(8, missing, due=""),
            _assignment(9, _score(4, 10), extra="dropped"),
            _assignment(10, blank, due="11/08/26"),
            _assignment(11, blank + '<span class="has-dropbox-icon"></span>'),
        ]
    )
    upcoming = _feed(
        _event("/assignment/3", "Task 3"),
        _event("/assignment/6", "Task 6"),
        _event("/course/11/materials/discussion/view/12", "Discussion", timed=False),
    )
    overdue = _feed(_event("/assignment/4", "Task 4", day=10))
    records = parse_nmusd_schoology_agenda(
        _course("Geometry", "", rows), upcoming, overdue, reference=date(2026, 11, 16)
    )
    by_title = {r["title"]: r for r in records}

    assert len(records) == len(by_title) == 6
    assert {k: v["status"] for k, v in by_title.items()} == {
        "Task 1": "missing",
        "Task 2": "low_score",
        "Task 3": "due",
        "Task 4": "missing",
        "Task 7": "missing",
        "Discussion": "due",
    }
    assert by_title["Task 2"]["score"] == "5.5/10"
    assert by_title["Task 3"]["category"] == "formative"
    assert by_title["Task 4"]["dueDate"] == "2026-11-10"
    assert by_title["Task 4"]["dueTime"] == "08:15"
    assert by_title["Task 1"]["dueTime"] is None
    assert by_title["Discussion"]["dueTime"] is None
    assert {r["course"] for r in records} == {"GEOMETRY"}


def test_unrecognized_pages_fail_instead_of_returning_empty_agendas():
    with pytest.raises(SchoologyReportError):
        parse_nmusd_schoology_grades("<h1>Sign in</h1>")
    with pytest.raises(SchoologyReportError):
        parse_nmusd_schoology_agenda(
            _course("Geometry", ""), "<p>Service error</p>", _feed()
        )
    assert parse_nmusd_schoology_agenda(_course("Geometry", ""), _feed(), _feed()) == []


def test_percentage_only_scores_and_matching_section_names_across_sources():
    grade = '<span class="alpha-grade">A</span>'
    item_score = (
        '<span class="awarded-grade"><span class="rounded-grade">55%</span></span>'
    )
    first = _course("Geometry", grade, _assignment(1, item_score))
    second = _course("Geometry", grade).replace("Period 1", "Period 2")
    item = _event("/assignment/2", "Project").replace("Period 1", "Period 2")
    assert parse_nmusd_schoology_grades(first + second) == {
        "GEOMETRY: PERIOD 1": 95.0,
        "GEOMETRY: PERIOD 2": 95.0,
    }
    records = {
        r["title"]: r
        for r in parse_nmusd_schoology_agenda(first + second, _feed(item), _feed())
    }
    assert records["Task 1"]["course"] == "GEOMETRY: PERIOD 1"
    assert records["Task 1"]["status"] == "low_score"
    assert records["Task 1"]["score"] == "55%"
    assert records["Project"]["course"] == "GEOMETRY: PERIOD 2"


@pytest.mark.parametrize(
    "collect", [collect_nmusd_schoology_grades, collect_nmusd_schoology_agenda]
)
def test_collectors_require_the_authenticated_district_origin_before_navigation(
    collect,
):
    page = AsyncMock()
    page.url = "https://other.schoology.com/home"
    with pytest.raises(SchoologyReportError):
        asyncio.run(collect(page))
    page.goto.assert_not_awaited()


@pytest.mark.parametrize("feed_available", [True, False])
def test_collector_reads_both_dashboard_responses_before_leaving_for_the_report(
    feed_available,
):
    origin = "https://nmusd.schoology.com"
    home = origin + "/home"
    report = origin + "/grades/grades"
    upcoming = home + "/upcoming_submissions_ajax"
    overdue = home + "/overdue_submissions_ajax"
    page = Mock(url=home)
    watched = []

    @asynccontextmanager
    async def expect_response(url, **kwargs):
        watched.append(url)
        fragment = (
            _feed(_event("/assignment/4", "Practice")) if url == upcoming else _feed()
        )
        response = Mock(
            ok=feed_available, json=AsyncMock(return_value={"html": fragment})
        )

        loaded = asyncio.get_running_loop().create_future()
        loaded.set_result(response)
        yield SimpleNamespace(value=loaded)

    async def navigate(url, **kwargs):
        assert set(watched) == {upcoming, overdue}
        page.url = url
        return SimpleNamespace(
            ok=True, text=AsyncMock(return_value=_course("Geometry", ""))
        )

    page.expect_response = expect_response
    page.goto = AsyncMock(side_effect=navigate)
    if feed_available:
        items = asyncio.run(collect_nmusd_schoology_agenda(page))
        assert [r["title"] for r in items] == ["Practice"]
        assert [c.args[0] for c in page.goto.await_args_list] == [home, report]
    else:
        with pytest.raises(SchoologyReportError):
            asyncio.run(collect_nmusd_schoology_agenda(page))
        assert [c.args[0] for c in page.goto.await_args_list] == [home]
