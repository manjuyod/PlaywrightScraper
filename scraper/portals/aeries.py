from __future__ import annotations

from time import monotonic
from typing import ClassVar
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, Tag
from playwright.async_api import TimeoutError as PlaywrightTimeout
from typing_extensions import override

from scraper.agenda_contract import AgendaRecord
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from .aeries_agenda import collect_aeries_agenda
from .aeries_gradebook import (
    collect_tustin_grades,
    is_nmusd_url,
    is_trusted_aeries_url,
    is_tustin_url,
    parse_nmusd_report_card,
)
from .aeries_nmusd import NmusdLoginError, complete_nmusd_login
from .aeries_okta import IusdOktaError, complete_iusd_okta_login, is_iusd_portal
from .base import GradeMap, PortalEngine, UniversalLoginConfig
from .utils import (
    canonicalize_course_title,
    canonicalize_grade,
    exists,
    grades_table_to_dict,
    universal_login_flow,
    wait_after_nav,
)


class Aeries(PortalEngine):
    portal_key: ClassVar[str] = "aeries"
    url_patterns: ClassVar[tuple[str, ...]] = (
        "aeries",
        "LoginParent.aspx",
        "Dashboard.aspx",
    )
    agenda_capable: ClassVar[bool] = True
    login_config: ClassVar[UniversalLoginConfig | None] = UniversalLoginConfig(
        username_selector="input#portalAccountUsername",
        password_selector="input#portalAccountPassword",
        sso_entry_selector="#LoginButton",
        google_sso=True,
        alternate_sso=True,
    )

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # The retired SVUSD host now serves a public directory instead of a
        # login form. Use the Family Portal linked by that district directory.
        if self.login_url == "https://familyportal.svusd.org/ParentPortal/LoginParent.aspx":
            self.login_url = "https://saddlebackvalleyusd.aeries.net/student/LoginParent.aspx"

    @override
    async def login(self, first_name: str | None = None) -> None:
        if not is_nmusd_url(self.login_url):
            return await super().login(first_name=first_name)

        self.logger.info("portal.login.nmusd.started")
        try:
            await complete_nmusd_login(
                self.page, login_url=self.login_url, username=self.sid, password=self.pw,
            )
        except (self.LoginError, NmusdLoginError) as exc:
            self.logger.warning("portal.login.%s", str(exc))
            raise
        self.logger.info("portal.login.succeeded")

    async def _is_logged_in(self) -> bool:
        url = self.page.url or ""
        page_name = urlsplit(url).path.rsplit("/", 1)[-1].lower()
        if page_name.startswith("login") or page_name == "changepassword.aspx":
            return False

        success_selectors = [
            "#StudentNameDropDown",
            "#NavMainGrades",
            "#divClass",
            "a[href*='Dashboard']",
            "a[href*='Grades']",
        ]

        for sel in success_selectors:
            try:
                if await exists(self.page.locator(sel), timeout=700):
                    return True
            except Exception:
                pass

        return False

    async def _has_login_error(self) -> bool:
        if urlsplit(self.page.url).path.lower().endswith("/changepassword.aspx"):
            self.logger.warning("portal.login.password_change_required")
            return True
        error_targets = [
            self.page.get_by_role("alert"),
            self.page.locator(".alert"),
            self.page.locator(".validation-summary-errors"),
            self.page.locator("#divError"),
            self.page.locator("text=/invalid credentials|incorrect|login failed|try again/i"),
        ]

        for target in error_targets:
            try:
                if await exists(target, timeout=700):
                    return True
            except Exception:
                pass

        return False

    async def _wait_for_login_result(self, timeout_ms: int = 12000) -> bool:
        deadline = monotonic() + (timeout_ms / 1000)

        while monotonic() < deadline:
            try:
                await self.page.wait_for_load_state("domcontentloaded", timeout=800)
            except Exception:
                pass

            if await self._is_logged_in():
                return True

            if await self._has_login_error():
                return False

            await self.page.wait_for_timeout(500)

        raise PlaywrightTimeout(f"Timed out waiting for Aeries login result (url={self.page.url})")

    @override
    async def validate_login(self) -> None:
        if not await self._wait_for_login_result(timeout_ms=14000):
            raise self.LoginError("portal login rejected")

    @override
    async def after_login(self, first_name: str | None) -> None:
        _ = first_name
        try:
            await wait_after_nav(
                self.page, pattern="**/Dashboard**", timeout=10000
            )
        except Exception:
            if not await self._is_logged_in():
                raise

    @override
    async def alternate_sso_login(self) -> None:
        if is_iusd_portal(self.login_url):
            # PortalEngine.login also retries timeouts in post-login hooks.
            # Keep this guard on the engine so those retries cannot resubmit.
            if getattr(self, "_iusd_okta_attempted", False):
                raise IusdOktaError("iusd_okta_already_attempted")
            self._iusd_okta_attempted = True
            self.logger.info("portal.login.iusd_okta.started")
            await complete_iusd_okta_login(
                self.page, username=self.sid, password=self.pw,
                login_url=self.login_url,
            )
            self.logger.info("portal.login.iusd_okta.completed")
            return

        username_selector = "#input28"
        pw_selector = "#input62"
        await universal_login_flow(
            self.page,
            self.page.url,
            self.sid,
            self.pw,
            username_selector,
            pw_selector,
        )

    async def nav_to_grades(self) -> bool:
        main_grades_selector = "#NavMainGrades"
        sub_grades_selector = "#NavSubGrades"
        if is_nmusd_url(self.login_url) and not await self.page.locator(main_grades_selector).is_visible():
            # The responsive navbar hides the published report link behind its hamburger.
            report_link = self.page.locator("a#NavSubGrades[href], #NavSubGrades a[href]").first
            if not await report_link.count():
                return False
            target = await report_link.evaluate("link => link.href")
            if (
                not is_trusted_aeries_url(self.page.url, self.login_url)
                or not is_trusted_aeries_url(target, self.login_url)
                or urlsplit(target).hostname != urlsplit(self.page.url).hostname
                or not urlsplit(target).path.lower().endswith("/grades.aspx")
            ):
                raise RuntimeError("aeries_gradebook_origin_unverified")
            await self.page.goto(target, wait_until="domcontentloaded", timeout=30_000)
            return True
        await self.page.click(main_grades_selector)
        sub_grades_elem = self.page.locator(sub_grades_selector)
        if await exists(sub_grades_elem):
            await self.page.click(sub_grades_selector)
            await wait_after_nav(self.page, pattern="**/Grades**", timeout=5000)
            return True
        return False

    async def _dashboard_snapshot(self) -> BeautifulSoup:
        """Wait for asynchronous grades before preserving the fallback DOM."""
        deadline = monotonic() + 10
        previous = None
        while True:
            soup = await self.get_soup()
            classes = soup.find("div", id="divClass")
            if not isinstance(classes, Tag):
                return soup  # The existing student-selection flow owns this case.
            signature = []
            for card in classes.select("div.Card"):
                title = card.select_one("a.TextHeading")
                grade = card.select_one("div.Grade span")
                if title is not None and grade is not None:
                    signature.append((title.get_text(" ", strip=True), grade.get_text(" ", strip=True)))
            ready = any(title and canonicalize_grade(grade) is not None for title, grade in signature)
            if (ready and signature == previous) or monotonic() >= deadline:
                return soup
            previous = signature
            await self.page.wait_for_timeout(250)

    @override
    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=4, max=10),
        retry=retry_if_exception_type(PlaywrightTimeout),
    )
    async def fetch_grades(self) -> GradeMap:
        self.logger.info("portal.fetch.started")
        if is_tustin_url(self.login_url):
            grades = await collect_tustin_grades(self.page, login_url=self.login_url)
            self.logger.info("portal.fetch.completed", extra={"course_count": len(grades)})
            return grades
        try:
            nmusd = is_nmusd_url(self.login_url)
            if nmusd and not is_trusted_aeries_url(self.page.url, self.login_url):
                raise RuntimeError("aeries_gradebook_origin_unverified")
            await self.raise_login_error_if("Dashboard" not in self.page.url)
            await self.page.wait_for_timeout(3000)

            soup = await self._dashboard_snapshot()
            class_table = soup.find("div", id="divClass")
            if class_table is None and not (nmusd and soup.select_one("#NavSubGrades")):
                await self.page.click("#StudentNameDropDown")
                await self.page.click("#StudentNameDropDownMenu")
                await self.page.wait_for_load_state()
                await self.page.wait_for_timeout(3000)
                soup = await self._dashboard_snapshot()
                class_table = soup.find("div", id="divClass")

            grades_page_exists = await self.nav_to_grades()
            if grades_page_exists:
                if nmusd:
                    if not is_trusted_aeries_url(self.page.url, self.login_url) or not urlsplit(
                        self.page.url
                    ).path.lower().endswith("/grades.aspx"):
                        raise RuntimeError("aeries_gradebook_origin_unverified")
                    courses_dict = parse_nmusd_report_card(await self.page.content())
                else:
                    courses_dict = await grades_table_to_dict(
                        self.page,
                        "tr[id$='ReadRow1']",
                        "td[data-tcfc='CRS.CO']",
                        "td[data-tcfc='GRD.M2']",
                        decompose_labels=True,
                    )
                if courses_dict:
                    self.logger.info(
                        "portal.fetch.completed", extra={"course_count": len(courses_dict)}
                    )
                    return courses_dict
            # Report cards can exist before any grades are published. Keep the
            # dashboard snapshot taken before navigation as the fallback.
            if not grades_page_exists or not courses_dict:
                self.logger.info("portal.fetch.dashboard_fallback")
                courses_dict: GradeMap = {}

                if isinstance(class_table, Tag) and len(class_table.select("div.Card")) > 0:
                    class_cards = class_table.select("div.Card")
                    self.logger.debug(
                        "portal.fetch.course_cards_found",
                        extra={"course_count": len(class_cards)},
                    )
                    for card in class_cards:
                        class_link = card.find("a", class_="TextHeading")
                        if class_link is None:
                            continue
                        course_name = class_link.get_text(" ", strip=True)

                        grade_div = card.find("div", class_="Grade")
                        if not isinstance(grade_div, Tag):
                            continue
                        grade_span = grade_div.find("span")
                        if grade_span is None:
                            continue
                        grade_str = grade_span.get_text(" ", strip=True)
                        if not grade_str:
                            continue
                        title = canonicalize_course_title(course_name)
                        grade = canonicalize_grade(grade_str)
                        if grade is not None:
                            courses_dict[title] = grade

                self.logger.info(
                    "portal.fetch.completed", extra={"course_count": len(courses_dict)}
                )
                return courses_dict

        except Exception:
            raise

    async def logout(self) -> None:
        await self.page.wait_for_timeout(500)

    @override
    async def get_agenda(self) -> list[AgendaRecord]:
        if is_nmusd_url(self.login_url) or is_tustin_url(self.login_url):
            return await collect_aeries_agenda(self.page, login_url=self.login_url)
        return await collect_aeries_agenda(self.page)
