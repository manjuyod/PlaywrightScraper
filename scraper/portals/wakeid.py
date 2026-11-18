"""Wake County's WakeID -> NCEdCloud -> Campus Student entry flow."""

from __future__ import annotations

import asyncio
import re
from urllib.parse import urlsplit

from playwright.async_api import Page

from .base import LoginError
from .infinite_campus import InfiniteCampus


_WAKEID_HOST = "stargate.wcpss.net"
_CAMPUS_HOST = "920.ncsis.gov"
_CAMPUS_STUDENT_PATH = "/campus/nav-wrapper/student/portal/student/"


def _require_origin(page: Page, host: str) -> None:
    url = urlsplit(page.url)
    if url.scheme != "https" or url.netloc != host:
        raise RuntimeError("wakeid_unexpected_origin")


class WakeID(InfiniteCampus):
    """Authenticate through WakeID and reuse the Infinite Campus collectors."""

    portal_key = "wakeid"
    url_patterns = ("stargate.wcpss.net", "wakeid.wcpss.net", "wake id portal")

    async def _wait_for_login_result(self, host: str, path: str) -> None:
        destination = asyncio.create_task(
            self.page.wait_for_url(
                re.compile(r"^https://" + re.escape(host + path)),
                wait_until="domcontentloaded",
                timeout=30_000,
            )
        )
        rejection = asyncio.create_task(
            self.page.get_by_text(
                re.compile(
                    r"authentication failed|incorrect username and/or password", re.I
                )
            ).first.wait_for(state="visible", timeout=30_000)
        )
        try:
            done, _ = await asyncio.wait(
                {destination, rejection}, return_when=asyncio.FIRST_COMPLETED
            )
            if destination in done:
                await destination
            else:
                await rejection
                raise LoginError("portal login rejected")
        finally:
            destination.cancel()
            rejection.cancel()
            await asyncio.gather(destination, rejection, return_exceptions=True)
        _require_origin(self.page, host)

    async def login(self, first_name: str | None = None) -> None:
        del first_name  # This entry opens Campus Student, not a parent selector.
        entry = self.login_url.strip()
        parsed = urlsplit(entry)
        if entry.casefold() != "wake id portal" and not (
            parsed.scheme == "https"
            and parsed.netloc.casefold() in {_WAKEID_HOST, "wakeid.wcpss.net"}
        ):
            raise RuntimeError("wakeid_invalid_entry")

        self.logger.info("portal.login.started")
        await self.page.goto(
            "https://wakeid.wcpss.net/",
            wait_until="domcontentloaded",
            timeout=30_000,
        )
        username = self.page.get_by_role("textbox", name="Username", exact=True)
        await username.wait_for(state="visible")
        _require_origin(self.page, _WAKEID_HOST)
        await username.fill(self.sid)
        await self.page.get_by_role(
            "button", name="Continue to Log In", exact=True
        ).click()

        password = self.page.locator('input[type="password"]:visible')
        await password.wait_for(state="visible")
        # RapidIdentity exposes the field before its staged form has settled;
        # immediate submission can be ignored without an authentication request.
        await self.page.wait_for_timeout(1500)
        _require_origin(self.page, _WAKEID_HOST)
        await password.fill(self.pw)
        await self.page.get_by_role(
            "button", name="Continue to Log In", exact=True
        ).click()
        await self._wait_for_login_result(_WAKEID_HOST, "/p/portal")

        async with self.page.expect_popup(timeout=30_000) as popup:
            await self.page.get_by_text(
                "NCSIS (Infinite Campus Student)", exact=True
            ).first.click()
        self.page = await popup.value
        await self.page.wait_for_load_state("domcontentloaded")
        _require_origin(self.page, _CAMPUS_HOST)

        if not urlsplit(self.page.url).path.startswith(_CAMPUS_STUDENT_PATH):
            await self.page.get_by_role("link", name="NCEdCloud", exact=True).click()
            identification = self.page.locator("#identification")
            await identification.wait_for(state="visible")
            _require_origin(self.page, "idp.ncedcloud.org")
            await identification.fill(self.sid)
            await self.page.get_by_role("button", name="Go", exact=True).click()
            # NCEdCloud routes the student back through the existing WakeID
            # session. No second password submission is needed for this flow.
            await self._wait_for_login_result(_CAMPUS_HOST, _CAMPUS_STUDENT_PATH)

        await self.validate_login()
        self.logger.info("portal.login.succeeded")
