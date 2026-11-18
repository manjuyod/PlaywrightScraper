"""Newport-Mesa's native Aeries and Google sign-in screens."""

from __future__ import annotations

import asyncio
import re
from urllib.parse import urlsplit

from playwright.async_api import ElementHandle, Error as PlaywrightError, Page
from playwright.async_api import TimeoutError as PlaywrightTimeout

from .aeries_gradebook import is_nmusd_url
from .base import LoginError
from .clever_entry import https_origin


LOGIN_TIMEOUT_SECONDS = 60
_GOOGLE = "https://accounts.google.com"
_INTERACTION = re.compile(
    r"2-step verification|not a robot|verify (?:that )?(?:you['’]re|you are) human|"
    r"verify (?:that )?(?:it['’]s you|your identity)|enter (?:a |the )?verification code|"
    r"too many (?:failed )?attempts|account (?:is |has been )?locked|"
    r"choose what .* can access|wants (?:to access|access to)|"
    r"this browser or app may not be secure",
    re.I,
)


class NmusdLoginError(RuntimeError):
    """An incomplete sign-in with a fixed, credential-free reason."""


async def _submit(
    document: ElementHandle,
    submitted: set[str],
    step: str,
    selector: str,
    *,
    value: str | None = None,
    next_button: str | None = None,
) -> bool:
    if step in submitted:
        return False
    control = await document.query_selector(selector + ":visible")
    if control is None:
        return False
    # Resolve both nodes against this exact document. A redirect cannot make
    # Playwright reacquire the input or Next button on another origin.
    button = await document.query_selector(next_button) if next_button else None
    if next_button and button is None:
        return False
    submitted.add(step)
    if value is None:
        await control.click()
    else:
        await control.fill(value)
        if button:
            await button.click()
        else:
            await control.press("Enter")
    return True


async def _advance(
    page: Page,
    submitted: set[str],
    username: str,
    password: str,
) -> bool:
    document = await page.query_selector("html")
    if not document:
        return False
    try:
        url = await document.evaluate("el => el.ownerDocument.URL")
        origin = https_origin(url)
        path = urlsplit(url).path.lower()
        portal = is_nmusd_url(url)
        if origin == "https://accounts.youtube.com" and path == "/accounts/setsid":
            return False  # Google's automatic cookie-setting redirect.
        if not portal and origin != _GOOGLE:
            raise NmusdLoginError("nmusd_untrusted_origin")
        if portal and path.endswith("/dashboard.aspx"):
            return bool(
                await document.query_selector(
                    ":is(#StudentNameDropDown, #NavMainGrades, #divClass):visible"
                )
            )

        text = await document.inner_text()
        if (
            _INTERACTION.search(text)
            or path.endswith("/changepassword.aspx")
            or await document.query_selector('iframe[title*="recaptcha" i]:visible')
            or (
                origin == _GOOGLE
                and "/challenge/" in path
                and not path.endswith("/challenge/pwd")
            )
        ):
            raise NmusdLoginError("nmusd_interaction_required")
        if portal and path.endswith("/loginparent.aspx"):
            if (
                "email" in submitted
                and "the username or password entered are incorrect" in text.lower()
            ):
                raise LoginError("nmusd_credentials_rejected")
            if "continue" in submitted or "google-email" in submitted:
                return False
            if await _submit(
                document, submitted, "email", "#portalAccountUsername", value=username
            ):
                return False
            if "email" in submitted:
                if await _submit(
                    document,
                    submitted,
                    "native-password",
                    "#portalAccountPassword",
                    value=password,
                ):
                    return False
                if "native-password" not in submitted:
                    await _submit(
                        document,
                        submitted,
                        "continue",
                        '#LoginButton:is([value="Continue" i], :text-is("Continue"))',
                    )
        elif (
            origin == _GOOGLE
            and "email" in submitted
            and "native-password" not in submitted
        ):
            if (
                "google-password" in submitted
                and "wrong password" in text.lower()
                or "google-email" in submitted
                and re.search(r"couldn['’]t find your google account", text, re.I)
            ):
                raise LoginError("nmusd_credentials_rejected")
            if path.endswith("/identifier"):
                await _submit(
                    document,
                    submitted,
                    "google-email",
                    "#identifierId",
                    value=username,
                    next_button="#identifierNext:visible",
                )
            elif path.endswith("/challenge/pwd") and "google-email" in submitted:
                await _submit(
                    document,
                    submitted,
                    "google-password",
                    'input[name="Passwd"]',
                    value=password,
                    next_button="#passwordNext:visible",
                )
            elif path.startswith("/signin/oauth/") and await document.query_selector(
                'button:visible:text-is("Continue"), button:visible:text-is("Allow")'
            ):
                raise NmusdLoginError("nmusd_interaction_required")
        return False
    finally:
        await document.dispose()


async def complete_nmusd_login(
    page: Page, *, login_url: str, username: str, password: str
) -> None:
    if not is_nmusd_url(login_url):
        raise NmusdLoginError("nmusd_untrusted_origin")
    submitted: set[str] = set()
    try:
        async with asyncio.timeout(LOGIN_TIMEOUT_SECONDS):
            await page.goto(login_url, wait_until="domcontentloaded")
            while True:
                try:
                    if await _advance(page, submitted, username, password):
                        return
                except PlaywrightError as exc:
                    if "Execution context was destroyed" not in str(exc):
                        raise
                await asyncio.sleep(0.1)
    except (TimeoutError, PlaywrightTimeout):
        if (
            https_origin(page.url) == _GOOGLE
            and urlsplit(page.url).path == "/signin/oauth/id"
        ):
            raise NmusdLoginError("nmusd_google_authorization_incomplete") from None
        raise NmusdLoginError("nmusd_login_timeout") from None
    except PlaywrightError:
        raise NmusdLoginError("nmusd_login_page_failed") from None
