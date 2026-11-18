# Wednesday, November 18, 2026 · Grade Checker handoff

Copy the following prompt into a new Codex session in the `PlaywrightScraper` checkout.

```text
Implement the Franchise 28 grade and agenda recovery plan on dev. Read AGENTS.md and the spec and plan listed below.

docs/superpowers/specs/2026-11-17-franchise-28-reliability-design.md
docs/superpowers/plans/2026-11-17-franchise-28-reliability.md

Start with git status and the plan's read-only job query. The Nov 17, 9 p.m. Pacific run of the Newport-Mesa changes (bd20fc2) synced grades for 16/24 and agendas for 1/24. All four ClassLink gradebooks synced. One Schoology agenda saved 44 items. The other three failed, and a headed replay reached Schoology before the collector lost a feed response body. Fix and test that path first, including agenda immediately after login. Compare against the previously successful account.

Next investigate the three Aeries sign-in page failures and the one empty report after successful login. All four previously synced grades. Keep fixes specific to Newport-Mesa. Preserve the 12 Aeries successes, other districts' behavior, and prior snapshots on collection failures. Use headed Playwright CLI for representative non-writing checks. Leave consent, verification and credential corrections to the account holder.

The 13 report-card-only Aeries accounts need a verified ClassLink secondary slot for daily assignments. All 20 Aeries-primary accounts lacked Portal 2 at last check. Give me any required CRM or SQL adjustments and I will perform them. Leave the local runner and agenda worker-count edits out of your commits.

Check WakeID (Franchise 92) separately for a normal run after 642b8c7. It was still unverified at handoff. Finish with test results and a before/after table using applied results for the same students. Identify outstanding code, account and configuration issues. If a post-fix run is still pending, say so and report the local checks separately.
```

[Recovery spec](../superpowers/specs/2026-11-17-franchise-28-reliability-design.md) · [Implementation plan and baseline query](../superpowers/plans/2026-11-17-franchise-28-reliability.md)
