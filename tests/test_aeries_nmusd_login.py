import asyncio
from unittest.mock import AsyncMock

import pytest
from playwright.async_api import async_playwright

from scraper.portals.aeries import Aeries
from scraper.portals.base import LoginError, PortalEngine


LEGACY = "https://aeriesportal.nmusd.us/Parent/LoginParent.aspx"
CURRENT = "https://newportmesausd.aeries.net/student/LoginParent.aspx"
DASHBOARD = CURRENT.replace("LoginParent", "Dashboard")
GOOGLE = "https://accounts.google.com"
EMAIL = "fixture@example.test"
PASSWORD = "fixture-password"


async def sign_in(outcome, entry):
    submitted = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            page = await browser.new_page()
            page.set_default_timeout(1500)

            def record(kind, value=None):
                submitted.append((kind,) if value is None else (kind, value))

            await page.expose_function("record", record)

            async def fixture(route):
                url = route.request.url
                if url == LEGACY:
                    html = f"<script>location.replace('{CURRENT}')</script>"
                elif url == CURRENT:
                    html = """<input id="portalAccountUsername" onkeydown="if(event.key === 'Enter')
                        {record('email',this.value); this.hidden=true;
                        setTimeout(()=>document.querySelector('section').hidden=false,200)}"><section hidden>"""
                    if outcome.startswith("native"):
                        after = (
                            "location.href='" + DASHBOARD + "'"
                            if outcome == "native_ok"
                            else "document.querySelector('.alert').hidden=false"
                        )
                        html += f"""<input type=password id="portalAccountPassword" onkeydown="if(event.key === 'Enter')
                            {{record('native-password',this.value);{after}}}">
                            <div class="alert" hidden>The Username or Password entered are incorrect. Try again with Valid Credentials.</div>"""
                    else:
                        html += f"""<input id="LoginButton" type=button value="Continue"
                            onclick="record('continue');location.href='{GOOGLE}/v3/signin/identifier'">"""
                    html += "</section>"
                elif url.endswith("/identifier"):
                    host = (
                        "https://accounts.google.com.example.test"
                        if outcome == "foreign"
                        else GOOGLE
                    )
                    html = f"""<input id=identifierId type=email><button id=identifierNext
                        onclick="record('google-email',identifierId.value);location.href='{host}/v3/signin/challenge/pwd'">Next</button>"""
                elif url.endswith("/challenge/pwd"):
                    after = {
                        "rejected": "document.querySelector('[role=alert]').hidden=false",
                        "mfa": "location.href='/v3/signin/challenge/totp'",
                        "robot": "location.href='/v3/signin/challenge/recaptcha'",
                        "consent": "location.href='/signin/oauth/id'",
                        "oauth_incomplete": "location.href='/signin/oauth/id?state=fixture-token'",
                        "stalled": "void 0",
                        "returned_to_login": f"location.href='{CURRENT}?returned'",
                    }.get(outcome, "location.href='/signin/oauth/id'")
                    html = f"""<input type=password name=Passwd><button id=passwordNext
                        onclick="record('google-password',document.querySelector('input').value);{after}">Next</button>
                        <div role=alert hidden>Wrong password. Try again.</div>"""
                    if outcome == "inline_captcha":
                        html += "<div>I'm not a robot</div><iframe title='reCAPTCHA'></iframe>"
                elif url == CURRENT + "?returned":
                    html = """<input type=password id="portalAccountPassword"
                        onkeydown="if(event.key==='Enter') record('native-password',this.value)">"""
                elif url.endswith("/signin/oauth/id") and outcome == "google_ok":
                    html = "<script>setTimeout(()=>location.href='https://accounts.youtube.com/accounts/SetSID',200)</script>"
                elif url.endswith("/signin/oauth/id?state=fixture-token"):
                    html = "<main>Signing in…</main>"
                elif url.endswith("/accounts/SetSID"):
                    html = f"<script>location.href='{DASHBOARD}'</script>"
                elif url == DASHBOARD:
                    html = "<div id=NavMainGrades>Grades</div>"
                elif outcome in {"mfa", "robot", "consent"}:
                    heading = {
                        "mfa": "2-Step Verification",
                        "robot": "Verify you're not a robot",
                        "consent": "Choose what this app can access",
                    }[outcome]
                    html = f"<h1>{heading}</h1><button onclick=\"record('human-action')\">Continue</button>"
                else:
                    return await route.abort()
                await route.fulfill(body=html, content_type="text/html")

            await page.route("**/*", fixture)
            engine = Aeries(page, EMAIL, PASSWORD, entry)
            error = None
            try:
                await engine.login()
            except Exception as exc:
                error = exc
            return submitted, page.url, error
        finally:
            await browser.close()


@pytest.mark.parametrize(
    "outcome,entry", [("google_ok", LEGACY), ("native_ok", CURRENT)]
)
def test_nmusd_normal_entry_reaches_authenticated_dashboard(outcome, entry):
    submissions, url, error = asyncio.run(sign_in(outcome, entry))
    assert error is None
    assert url == DASHBOARD
    if outcome == "google_ok":
        assert submissions == [
            ("email", EMAIL),
            ("continue",),
            ("google-email", EMAIL),
            ("google-password", PASSWORD),
        ]
    else:
        assert submissions == [("email", EMAIL), ("native-password", PASSWORD)]


@pytest.mark.parametrize(
    "outcome,code",
    [
        ("native_rejected", "nmusd_credentials_rejected"),
        ("rejected", "nmusd_credentials_rejected"),
        ("mfa", "nmusd_interaction_required"),
        ("robot", "nmusd_interaction_required"),
        ("inline_captcha", "nmusd_interaction_required"),
        ("consent", "nmusd_interaction_required"),
        ("foreign", "nmusd_untrusted_origin"),
        ("stalled", "nmusd_login_timeout"),
        ("oauth_incomplete", "nmusd_google_authorization_incomplete"),
        ("returned_to_login", "nmusd_login_timeout"),
    ],
)
def test_nmusd_stops_without_repeating_or_approving(outcome, code, monkeypatch):
    from scraper.portals import aeries_nmusd

    monkeypatch.setattr(aeries_nmusd, "LOGIN_TIMEOUT_SECONDS", 3)
    submissions, _, error = asyncio.run(sign_in(outcome, LEGACY))
    assert str(error) == code
    assert isinstance(error, LoginError) is (code == "nmusd_credentials_rejected")
    actions = [kind for kind, *_ in submissions]
    assert len(actions) == len(set(actions))
    assert "human-action" not in actions
    if outcome in {"foreign", "inline_captcha"}:
        assert "google-password" not in actions
    if outcome == "returned_to_login":
        assert "native-password" not in actions


def test_other_district_keeps_original_login(monkeypatch):
    shared = AsyncMock()
    monkeypatch.setattr(PortalEngine, "login", shared)
    engine = Aeries(
        None, EMAIL, PASSWORD, "https://other.aeries.net/student/LoginParent.aspx"
    )
    asyncio.run(engine.login(first_name="Fixture"))
    shared.assert_awaited_once_with(first_name="Fixture")
