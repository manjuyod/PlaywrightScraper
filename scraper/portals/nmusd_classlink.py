"""Newport-Mesa's published ClassLink to Schoology launch."""

from __future__ import annotations

import asyncio
import re
from time import monotonic
from urllib.parse import urlsplit

from playwright.async_api import ElementHandle, Page, TimeoutError as PlaywrightTimeout

from .base import LoginError


_ENTRY = "https://login.classlink.com/my/nmusd"
_HOME = re.compile(r"^https://myapps\.classlink\.com/home/?(?:[?#].*)?$")
_SCHOOLOGY_HOME = re.compile(r"^https://nmusd\.schoology\.com/home(?:[/?#]|$)")
_REJECTED = re.compile(r"(?:invalid|incorrect|wrong) (?:username|password|credentials)|(?:username or password|credentials) (?:is|are) incorrect", re.I)
_VERIFICATION = re.compile(r"verify your identity|verify you are human|verify you're human|not a robot|verification code|multi.factor authentication|account (?:is )?locked", re.I)


class NmusdClasslinkError(RuntimeError):
    """A fixed reason for an incomplete district handoff."""


def is_nmusd_classlink_entry(url: str | None) -> bool:
    try:
        parsed = urlsplit((url or "").strip())
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and parsed.netloc.lower() == "login.classlink.com"
        and parsed.path.rstrip("/") == "/my/nmusd"
    )


async def launch_nmusd_schoology(page: Page, username: str, password: str) -> Page:
    await page.goto(_ENTRY, wait_until="domcontentloaded")
    verification = page.get_by_text(_VERIFICATION).first
    if await verification.is_visible():
        raise NmusdClasslinkError("nmusd_classlink_interaction_required")
    # Bind both fields to the original document so a redirect cannot retarget
    # a pending fill to another login page.
    user_field: ElementHandle | None = await page.wait_for_selector("#username:visible")
    password_field = await page.wait_for_selector("input#password[type=password]:visible")
    if user_field is None or password_field is None or not is_nmusd_classlink_entry(page.url):
        raise NmusdClasslinkError("nmusd_classlink_unexpected_entry")
    if not is_nmusd_classlink_entry(await password_field.evaluate("el => el.ownerDocument.URL")):
        raise NmusdClasslinkError("nmusd_classlink_unexpected_entry")
    if await verification.is_visible():
        raise NmusdClasslinkError("nmusd_classlink_interaction_required")
    await user_field.fill(username)
    await password_field.fill(password)
    await password_field.press("Enter")

    rejected = page.get_by_text(_REJECTED).first
    deadline = monotonic() + 30
    while not _HOME.fullmatch(page.url):
        if await verification.is_visible():
            raise NmusdClasslinkError("nmusd_classlink_interaction_required")
        if urlsplit(page.url).netloc == "login.classlink.com" and await rejected.is_visible():
            raise LoginError("portal login rejected")
        if monotonic() >= deadline:
            raise NmusdClasslinkError("nmusd_classlink_launchpad_unavailable")
        await asyncio.sleep(0.2)

    tile = page.get_by_text("Schoology", exact=True)
    try:
        await tile.wait_for(state="visible", timeout=15_000)
    except PlaywrightTimeout:
        raise NmusdClasslinkError("nmusd_schoology_tile_unavailable") from None
    existing_pages = set(page.context.pages)
    await tile.click()
    deadline = monotonic() + 30
    while monotonic() < deadline:
        for candidate in page.context.pages:
            if candidate is page or candidate not in existing_pages:
                if _SCHOOLOGY_HOME.match(candidate.url):
                    await candidate.wait_for_load_state("domcontentloaded")
                    if _SCHOOLOGY_HOME.match(candidate.url):
                        return candidate
        await asyncio.sleep(0.2)
    raise NmusdClasslinkError("nmusd_schoology_handoff_incomplete")
