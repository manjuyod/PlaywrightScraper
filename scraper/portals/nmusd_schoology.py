"""Grade reports and submission lists from an authenticated NMUSD Schoology tab."""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup, Tag
from playwright.async_api import Page

from scraper.agenda_contract import AgendaRecord, AgendaStatus
from scraper.assignment_metadata import (
    normalize_assignment_category,
    normalize_assignment_score,
)
from .base import GradeMap
from .utils import canonicalize_course_title, canonicalize_grade


_ORIGIN = "https://nmusd.schoology.com"
_REPORT = f"{_ORIGIN}/grades/grades"
_HOME = f"{_ORIGIN}/home"
_UPCOMING = f"{_HOME}/upcoming_submissions_ajax"
_OVERDUE = f"{_HOME}/overdue_submissions_ajax"
_DISTRICT_ZONE = "America/Los_Angeles"
_CLOCK = re.compile(r"\b(\d{1,2}:\d{2}\s*[ap]m)\b", re.IGNORECASE)


class SchoologyReportError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("nmusd_schoology_report_unavailable")


def _text(node: Tag | None) -> str:
    return " ".join(node.get_text(" ", strip=True).split()) if node else ""


def _report_courses(html: str) -> tuple[list[Tag], set[str]]:
    soup = BeautifulSoup(html, "html.parser")
    courses = soup.select(".gradebook-course")
    if not courses:
        raise SchoologyReportError()
    for label in soup.select(".gradebook-course .visually-hidden"):
        label.decompose()
    title_counts = Counter(
        _course_name(course.select_one(".gradebook-course-title a"), set())
        for course in courses
    )
    return courses, {name for name, count in title_counts.items() if count > 1}


def _course_name(element: Tag | None, repeated_titles: set[str]) -> str:
    full_title = canonicalize_course_title(_text(element))
    name = full_title.partition(":")[0].strip()
    if not name:
        raise SchoologyReportError()
    if name in repeated_titles:
        return re.sub(r"\s*:\s*", ": ", full_title)
    return name


def parse_nmusd_schoology_grades(html: str) -> GradeMap:
    grades: GradeMap = {}
    courses, repeated_titles = _report_courses(html)
    for course in courses:
        name = _course_name(
            course.select_one(".gradebook-course-title a"), repeated_titles
        )
        summary = course.select_one(".summary-course .course-grade-value")
        if summary is None:
            raise SchoologyReportError()
        if summary.select_one(".no-grade"):
            continue
        value = summary.select_one(".numeric-grade") or summary.select_one(
            ".alpha-grade"
        )
        grade = canonicalize_grade(_text(value))
        if grade is None or name in grades:
            raise SchoologyReportError()
        grades[name] = grade
    return grades


def _source_id(anchor: Tag | None) -> str:
    href = anchor.get("href") if anchor else None
    if not isinstance(href, str) or not href:
        raise SchoologyReportError()
    link = urlsplit(urljoin(_ORIGIN, href))
    if (
        link.scheme != "https"
        or link.netloc != "nmusd.schoology.com"
        or not link.path.strip("/")
    ):
        raise SchoologyReportError()
    return link.path


def _local_time(text: str) -> str | None:
    match = _CLOCK.search(text)
    if match is None:
        return None
    try:
        return datetime.strptime(match[1].replace(" ", "").upper(), "%I:%M%p").strftime(
            "%H:%M"
        )
    except ValueError:
        raise SchoologyReportError() from None


def _submission_list(
    html: str, status: AgendaStatus, repeated_titles: set[str]
) -> dict[str, AgendaRecord]:
    # Schoology returns all entries in the list, including the initially
    # collapsed items behind the dashboard's "more overdue" action.
    soup = BeautifulSoup(html, "html.parser")
    root = soup.select_one(".upcoming-events .upcoming-list")
    if root is None:
        if not html.strip():
            return {}
        raise SchoologyReportError()
    records: dict[str, AgendaRecord] = {}
    for event in root.select(".upcoming-event.course-event"):
        link = event.select_one(".event-title a")
        source = _source_id(link)
        title = _text(link)
        timestamp = event.get("data-start")
        if not title or not isinstance(timestamp, str) or not timestamp.isdecimal():
            raise SchoologyReportError()
        try:
            day = datetime.fromtimestamp(
                int(timestamp), ZoneInfo(_DISTRICT_ZONE)
            ).date()
        except (OSError, OverflowError, ValueError):
            raise SchoologyReportError() from None
        # A date-only entry also has an epoch value. Its subtitle omits
        # the clock. Overdue cards put the original clock in the warning.
        warning = event.select_one('img[alt^="Overdue Warning"]')
        due_label = (
            str(warning["alt"])
            if warning
            else _text(event.select_one(".event-subtitle"))
        )
        records[source] = {
            "course": _course_name(
                event.select_one(".realm-main-titles"), repeated_titles
            ),
            "title": title,
            "sourceId": source,
            "dueDate": day.isoformat(),
            "dueTime": _local_time(due_label),
            "status": status,
        }
    return records


def _report_due(label: str) -> tuple[date, str | None]:
    match = re.fullmatch(
        r"(\d{1,2}/\d{1,2}/(?:\d{4}|\d{2}))(?:\s+(\d{1,2}:\d{2}\s*[ap]m))?", label, re.I
    )
    if match is None:
        raise SchoologyReportError()
    year_format = "%Y" if len(match[1].rsplit("/", 1)[1]) == 4 else "%y"
    try:
        day = datetime.strptime(match[1], "%m/%d/" + year_format).date()
    except ValueError:
        raise SchoologyReportError() from None
    return day, _local_time(match[2] or "")


def _graded_item(
    row: Tag,
    *,
    course: str,
    day: date,
    time: str | None,
    source: str,
    submission: AgendaRecord | None,
    today: date,
) -> AgendaRecord | None:
    if "dropped" in row.get("class", ()) or row.select_one(".exception-icon.excused"):
        return None
    grade = row.select_one(".grade-column")
    if grade is None:
        raise SchoologyReportError()
    earned = _text(grade.select_one(".rounded-grade, .rubric-grade-value"))
    maximum = _text(grade.select_one(".max-grade"))
    score = normalize_assignment_score(earned + maximum)
    percentage = None
    if score and score.endswith("%"):
        percentage = float(score[:-1])
    elif score:
        points, possible = score.split("/")
        percentage = float(points) / float(possible) * 100

    status: AgendaStatus
    if (
        grade.select_one(".exception-icon.missing")
        or percentage == 0
        or (submission and submission["status"] == "missing")
    ):
        status = "missing"
    elif percentage is not None and percentage < 80:
        status = "low_score"
    elif grade.select_one(".awarded-grade, .has-dropbox-icon, .has-discussion-comment"):
        return None
    elif submission or (day >= today and grade.select_one(".no-grade")):
        status = "due"
    else:
        return None
    title = _text(row.select_one(".title-column .title a"))
    if not title:
        raise SchoologyReportError()
    record: AgendaRecord = {
        "course": course,
        "title": title,
        "sourceId": source,
        "dueDate": day.isoformat(),
        "dueTime": time,
        "status": status,
    }
    if score:
        record["score"] = score
    return record


def parse_nmusd_schoology_agenda(
    report_html: str,
    upcoming_html: str,
    overdue_html: str,
    *,
    reference: date | None = None,
) -> list[AgendaRecord]:
    courses, repeated_titles = _report_courses(report_html)
    records = _submission_list(upcoming_html, "due", repeated_titles)
    records.update(_submission_list(overdue_html, "missing", repeated_titles))
    today = reference or datetime.now(ZoneInfo(_DISTRICT_ZONE)).date()
    for course in courses:
        name = _course_name(
            course.select_one(".gradebook-course-title a"), repeated_titles
        )
        categories = {
            category.get("data-id"): normalize_assignment_category(
                _text(category.select_one(".title"))
            )
            for category in course.select("tr.category-row[data-id]")
        }
        for row in course.select("tr.item-row"):
            due = row.select_one(".due-date")
            if due is None:
                # Manual grade columns can carry scores or exceptions without
                # carrying a due date. The agenda requires a calendar date.
                continue
            source = _source_id(row.select_one(".title-column .title a"))
            day, time = _report_due(_text(due))
            submission = records.pop(source, None)
            record = _graded_item(
                row,
                course=name,
                day=day,
                time=time,
                source=source,
                submission=submission,
                today=today,
            )
            if record is not None:
                category = categories.get(row.get("data-parent-id"))
                if category:
                    record["category"] = category
                records[source] = record
    return list(records.values())


def _check_district_page(page: Page) -> None:
    parsed = urlsplit(page.url)
    if (parsed.scheme, parsed.netloc) != ("https", "nmusd.schoology.com"):
        raise SchoologyReportError()


async def _report_html(page: Page) -> str:
    _check_district_page(page)
    response = await page.goto(_REPORT, wait_until="domcontentloaded", timeout=30_000)
    if response is None or not response.ok or page.url != _REPORT:
        raise SchoologyReportError()
    return await response.text()


async def collect_nmusd_schoology_grades(page: Page) -> GradeMap:
    return parse_nmusd_schoology_grades(await _report_html(page))


async def collect_nmusd_schoology_agenda(page: Page) -> list[AgendaRecord]:
    _check_district_page(page)
    async with (
        page.expect_response(_UPCOMING, timeout=30_000) as upcoming,
        page.expect_response(_OVERDUE, timeout=30_000) as overdue,
    ):
        await page.goto(_HOME, wait_until="domcontentloaded", timeout=30_000)
        if page.url != _HOME:
            raise SchoologyReportError()
    fragments: list[str] = []
    for pending in (upcoming, overdue):
        response = await pending.value
        if not response.ok:
            raise SchoologyReportError()
        payload = await response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("html"), str):
            raise SchoologyReportError()
        fragments.append(payload["html"])
    return parse_nmusd_schoology_agenda(
        await _report_html(page), fragments[0], fragments[1]
    )
