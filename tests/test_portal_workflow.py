from __future__ import annotations

import asyncio
import json
import os
import random
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from playwright.async_api import Browser

from scraper.agenda import AgendaFetchResult
from scraper.workflows import test_portal
from scraper.workflows.test_portal import load_students, select_students, stress_test


def _students(portal: str, count: int) -> list[dict[str, object]]:
    return [
        {"db_id": index, "portal": portal, "id": "secret", "password": "secret"}
        for index in range(count)
    ]


def _write_accounts(path: Path, accounts: list[dict[str, object]]) -> None:
    path.write_text(json.dumps(accounts), encoding="utf-8")
    path.chmod(0o600)


def test_account_manifest_loads_only_explicit_accounts(tmp_path: Path) -> None:
    path = tmp_path / "students.portal-test.json"
    _write_accounts(
        path,
        [
            {
                "test_id": 7,
                "portal": "canvas",
                "login_url": "https://portal.example/login",
                "id": "test-user",
                "password": "test-password",
            }
        ],
    )

    students = load_students(path)

    assert len(students) == 1
    assert students[0]["db_id"] == 7
    assert students[0]["portal"] == "canvas"


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions are not used on Windows")
def test_account_manifest_rejects_group_or_world_access(tmp_path: Path) -> None:
    path = tmp_path / "students.portal-test.json"
    _write_accounts(path, [])
    path.chmod(0o644)

    with pytest.raises(RuntimeError, match="chmod 600"):
        load_students(path)


def test_stress_selection_uses_five_random_students_when_available() -> None:
    students = _students("canvas", 8)

    selected = select_students(
        students, "canvas", limit=5, rng=random.Random(19)
    )

    assert len(selected) == 5
    assert len({student["db_id"] for student in selected}) == 5


def test_stress_selection_uses_every_student_when_fewer_than_five() -> None:
    students = _students("canvas", 3)

    selected = select_students(
        students, "canvas", limit=5, rng=random.Random(19)
    )

    assert {student["db_id"] for student in selected} == {0, 1, 2}


def test_empty_portal_is_reported_as_skipped() -> None:
    results = asyncio.run(
        stress_test(
            cast(Browser, object()),
            [],
            "canvas",
            sample_size=5,
            rng=random.Random(19),
        )
    )

    assert len(results) == 1
    assert results[0].status == "skipped"
    assert results[0].student_record_id is None


def test_targeted_agenda_debug_runs_only_the_manifest_account(tmp_path, monkeypatch) -> None:
    path = tmp_path / "students.portal-test.json"
    _write_accounts(
        path,
        [
            {
                "test_id": test_id,
                "portal": portal,
                "login_url": f"https://{portal}.example/login",
                "id": "test-user",
                "password": "test-password",
            }
            for test_id, portal in [(7, "canvas"), (8, "canvas"), (9, "parentvue")]
        ],
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["test_portal", "--students-file", str(path), "--test-id", "8", "--agenda", "--debug"],
    )
    observed = []

    async def close():
        pass

    browser = SimpleNamespace(close=close)

    async def launch(**kwargs):
        assert kwargs["headless"] is False
        assert kwargs["devtools"] is True
        return browser

    @asynccontextmanager
    async def fake_playwright():
        yield SimpleNamespace(chromium=SimpleNamespace(launch=launch))

    async def fake_fetch_agenda(active_browser, student, *, diagnostic=False):
        assert active_browser is browser
        observed.append((student["db_id"], student["portal"], diagnostic))
        return SimpleNamespace(failures={}), student

    monkeypatch.setattr(test_portal, "async_playwright", fake_playwright)
    monkeypatch.setattr(test_portal, "fetch_student_agenda", fake_fetch_agenda)

    assert asyncio.run(test_portal.main(test_portal._parse_args())) == 0
    assert observed == [(8, "canvas", True)]


@pytest.mark.parametrize(
    ("test_id", "portal", "message"),
    [
        (42, None, "test_id 42 was not found"),
        (7, "parentvue", "test_id 7 is configured for canvas, not parentvue"),
    ],
)
def test_invalid_target_does_not_launch_a_browser(
    test_id, portal, message, monkeypatch
) -> None:
    def unexpected_launch():
        pytest.fail("Browser should only launch after target validation")

    monkeypatch.setattr(test_portal, "async_playwright", unexpected_launch)
    monkeypatch.setattr(test_portal, "load_students", lambda _path: [{"db_id": 7, "portal": "canvas"}])
    args = test_portal.PortalTestArgs(
        students_file=Path("unused.json"),
        portal=portal,
        sample_size=5,
        seed=None,
        headless=False,
        grades=False,
        agenda=True,
        debug=True,
        test_id=test_id,
    )

    with pytest.raises(ValueError, match=message):
        asyncio.run(test_portal.main(args))


def test_portal_defaults_to_login_only(monkeypatch) -> None:
    observed: list[tuple[bool, bool]] = []

    async def fake_scrape_one(
        _browser, _student, *, login_only=False, diagnostic=False
    ):
        observed.append((login_only, diagnostic))
        return {"parsed_grades": None}

    monkeypatch.setattr(test_portal, "scrape_one", fake_scrape_one)
    result = asyncio.run(
        test_portal.test_portal(
            cast(Browser, object()), "canvas", _students("canvas", 1)[0]
        )
    )

    assert result.status == "passed"
    assert observed == [(True, False)]


def test_portal_full_flow_is_explicit(monkeypatch) -> None:
    observed: list[tuple[bool, bool]] = []

    async def fake_scrape_one(
        _browser, _student, *, login_only=False, diagnostic=False
    ):
        observed.append((login_only, diagnostic))
        return {"parsed_grades": {}}

    monkeypatch.setattr(test_portal, "scrape_one", fake_scrape_one)
    result = asyncio.run(
        test_portal.test_portal(
            cast(Browser, object()),
            "canvas",
            _students("canvas", 1)[0],
            grades=True,
        )
    )

    assert result.status == "passed"
    assert observed == [(False, False)]


def test_portal_agenda_flow_is_explicit(monkeypatch) -> None:
    observed: list[tuple[object, dict[str, object]]] = []

    async def fake_scrape_one(*_args, **_kwargs):
        raise AssertionError("agenda-only tests should not fetch grades")

    async def fake_fetch_agenda(browser, student, *, diagnostic=False):
        assert diagnostic is False
        observed.append((browser, student))
        return AgendaFetchResult(
            bundle={
                "agenda1": {"portal": "canvas", "weeks": {}},
                "agenda2": {"portal": None, "weeks": {}},
            },
            attempted_slots=("agenda1",),
            failures={},
        ), student

    monkeypatch.setattr(test_portal, "scrape_one", fake_scrape_one)
    monkeypatch.setattr(test_portal, "fetch_student_agenda", fake_fetch_agenda)
    student = _students("canvas", 1)[0]

    result = asyncio.run(
        test_portal.test_portal(
            cast(Browser, object()),
            "canvas",
            student,
            agenda=True,
        )
    )

    assert result.status == "passed"
    assert len(observed) == 1
    assert observed[0][1] == student


def test_portal_debug_preserves_diagnostic_mode(monkeypatch) -> None:
    async def fake_scrape_one(
        _browser, _student, *, login_only=False, diagnostic=False
    ):
        assert diagnostic is True
        raise ValueError("local diagnostic detail")

    monkeypatch.setattr(test_portal, "scrape_one", fake_scrape_one)
    result = asyncio.run(
        test_portal.test_portal(
            cast(Browser, object()),
            "canvas",
            _students("canvas", 1)[0],
            debug=True,
        )
    )

    assert result.status == "failed"
