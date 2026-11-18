# Franchise 28 grade and agenda recovery implementation plan

Use `superpowers:executing-plans` for implementation. Work through the checkboxes in order. The [spec](../specs/2026-11-17-franchise-28-reliability-design.md) defines the cohort targets. The [handoff](../../operations/2026-11-18-franchise-28-handoff.md) is the starting prompt.

**Goal.** Recover Schoology agendas first, then the distinct Aeries sign-in and grade-report regressions. Preserve the existing district-specific Python/Playwright entry points, agenda parser, Rust result contract and separate CRM credential slots.

**Working tree.** Start with `git status --short --branch`. Local worker-count edits in `scraper/runner.py` and `scraper/agenda.py` belong to the user. Keep those hunks out of implementation commits. Follow `AGENTS.md` for upstream impact before edits, HIGH/CRITICAL warnings, and graph change analysis before commits. SQL and CRM changes belong to the user. Use the existing read-only data paths and headed Playwright CLI for local diagnosis.

## 1. Rebuild the comparison

- [ ] Read job history with the dashboard's read-only Neon connection. This query reproduced the four November 17 Franchise 28 totals. Re-run it to find newer jobs.

```sql
SELECT franchise_id, id, kind, status,
       started_at AT TIME ZONE 'America/Los_Angeles' AS started_pacific,
       progress->>'total' AS selected, progress->>'attempted' AS attempted,
       progress->>'success' AS synced, progress->>'errors' AS errors
FROM grade_scrape_jobs
WHERE franchise_id IN (28, 92)
  AND started_at >= TIMESTAMPTZ '2026-11-18 03:40:00+00'
ORDER BY started_at
```

- [ ] For each selected job, join `grade_scrape_results.job_id` to `grade_scrape_jobs.id`, keep applied results, and compare the same `crmstudentid` and payload kind across runs. Split by configured primary portal and by primary/secondary agenda. A successful write of an unconfigured secondary slot does not establish assignment coverage. Use the CRM roster for eligibility and the local `scraper/logs/scraper.jsonl` run window for fixed error events. For student-only or unscoped jobs, match results to the cohort even if the job has no franchise ID.
- [ ] Retain an aggregate before/after table and separate new roster members. Identify the prior good ClassLink agenda, one failed ClassLink agenda, the three previously synced Aeries page failures, and the prior successful grade report that returned zero. Use the audit rows to select cases locally. Keep account identifiers, passwords, page bodies and student work out of commits.

## 2. Fix the Schoology response-body failure

**Files.** [Collector](../../../scraper/portals/nmusd_schoology.py) and [collector tests](../../../tests/test_nmusd_schoology.py). Preserve `collect_nmusd_schoology_agenda(page) -> list[AgendaRecord]` and `parse_nmusd_schoology_agenda` as the collection and parsing boundaries.

- [ ] Add a regression for entry directly from the ClassLink tile. Model an earlier dashboard feed still in flight during navigation and a response whose body becomes unavailable. The existing happy-path mock supplies already-resolved bodies, so it cannot reproduce this case. Prove the current collector fails before changing it.
- [ ] Give the collector ownership of its two feed reads. One concrete implementation is to open the trusted grade report, retain its HTML, then read the two existing district submission feeds from that stable, authenticated document. Use fixed same-origin URLs, a bounded timeout and same-origin credentials, and reject redirects. Consume and validate both JSON bodies before any further navigation. Pass the resulting HTML fragments to the existing parser. If the tenant requires dashboard-initiated requests, correlate those requests with one fresh dashboard document and consume the bodies there.
- [ ] Assert that both feeds and the report are required, a recognized empty feed works, and a missing body, expired session or malformed response fails the slot without replacing saved work. Exercise agenda collection immediately after login and again after a grade read. Preserve deduplication when an assignment appears in multiple sources.
- [ ] Run `uv run pytest -q tests/test_nmusd_schoology.py tests/test_nmusd_classlink.py tests/test_agenda_grade_db_boundary.py`. Confirm the repaired case and the prior good case in headed, non-writing checks. Use the next normal run to assess all four. Diagnose any remaining failure at its own stage.

## 3. Recover the Aeries grade regressions

**Files.** [District login](../../../scraper/portals/aeries_nmusd.py), [Aeries grade navigation](../../../scraper/portals/aeries.py), [district report parser](../../../scraper/portals/aeries_gradebook.py), and their [login](../../../tests/test_aeries_nmusd_login.py) and [data](../../../tests/test_aeries_nmusd_data.py) tests.

- [ ] **Sign-in.** Trace one previous success that now emits `nmusd_login_page_failed`. Identify the last completed step and whether the error happened before input, during navigation, or after submission. Record a fixed stage/reason code and exception type. A detached document is one possibility. The current evidence does not establish it as the cause.
- [ ] Reproduce the observed transition in a routed browser fixture. Assert that only the verified district or Google origin receives its intended input, each credential step is submitted at most once, automatic returns can finish, and human verification or consent ends with the existing controlled result. Make the smallest district-local change the failing test requires. Check whether it explains the other two recorded failures.
- [ ] **Grade report.** For the `synced → no_grades` case, check the authenticated student's published Grades link, final page, course rows and number of usable marks after labels are removed. If marks are published, reproduce the missed navigation/readiness/markup and fix it locally. If the portal has genuinely published none, preserve `no_grades`. An incomplete or unavailable report must not masquerade as a valid empty report. Use synthetic HTML in regression tests.
- [ ] Run `uv run pytest -q tests/test_aeries_nmusd_login.py tests/test_aeries_nmusd_data.py tests/test_aeries_okta.py tests/test_aeries_saddleback.py tests/test_aeries_tustin.py tests/test_aeries_dashboard_grades.py`. Check Newport-Mesa at both normal and narrow viewports. Other Aeries tenants must still use their established routes. Use a separate commit for Aeries so its recovery can be assessed independently of Schoology.

## 4. Resolve assignment coverage and verify WakeID

- [ ] Group the 20 Aeries-primary agenda outcomes. Preserve the saved snapshot for the 13 verified report-only cases. For the four generic errors, determine whether sign-in, tenant validation, navigation or collection failed before assigning a more specific reason. Leave credential correction with the account holder. [District configuration](../../../README.md#newport-mesa-franchise-28)
- [ ] Once the ClassLink collector is reliable, give the operator the Portal 2 setup for students who have ClassLink access. The operator supplies the verified username and password for `https://login.classlink.com/my/nmusd`. Verify an operator-configured secondary slot stores its own agenda while the primary retains its status and prior data. Track the pending setup explicitly if no paired account is available.
- [ ] For Franchise 92, find the first normal post-`642b8c7` grade and agenda jobs covering the WakeID roster. Compare eligible, attempted and synced counts by channel, including the case where zero were selected. If no new job exists, record **awaiting run**. Follow a reproducible failure into [the WakeID engine](../../../scraper/portals/wakeid.py) only if one appears. Run `uv run pytest -q tests/test_wakeid_portal.py tests/test_portal_registry.py` for the offline routing checks.

## 5. Verify the result

- [ ] Run `uv run pytest -q`, Ruff on changed Python files, and `git diff --check`. Inspect the staged paths and run GitNexus `detect_changes(scope="all")` before each implementation commit. Keep Schoology and Aeries changes independently reversible.
- [ ] After the updated code runs normally, repeat step 1. Report ClassLink grades and primary agendas out of four, Aeries grades out of 20, Aeries primary/secondary assignment coverage, and WakeID separately. Show which previously successful cases regressed, which recovered, and which need the account holder or operator. Record job times and distinguish local verification from stored outcomes. Leave deployment and production jobs that write results to the operator unless separately authorized.
