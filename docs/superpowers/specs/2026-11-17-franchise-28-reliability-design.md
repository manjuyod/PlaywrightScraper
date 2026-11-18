# Franchise 28 grade and agenda recovery

Recover the four Newport-Mesa students whose grades synced before the November 17 update and failed afterward. Collect assignments for the four students who already have working ClassLink grade access. Treat assignment availability, credential rejection, and collector errors as separate outcomes. Verify WakeID separately in Franchise 92.

[Implementation plan](../plans/2026-11-17-franchise-28-reliability.md) · [November 18 handoff](../../operations/2026-11-18-franchise-28-handoff.md)

## Evidence from November 17, 2026

The comparison uses completed jobs on the same 24-student Franchise 28 roster. All times are Pacific. Grade jobs started at 7:44:47 p.m. and 9:00:33 p.m. Agenda jobs started at 7:46:27 p.m. and 9:01:42 p.m. The later logs contain the district-specific login events introduced in `bd20fc2`.

| Collection | Earlier job | Later job | What changed |
| --- | ---: | ---: | --- |
| Aeries grades | 14/20 | 12/20 | Ten stayed synced, two recovered, four regressed. |
| ClassLink grades | 0/4 | 4/4 | All four reached Schoology and returned grades. |
| Aeries primary agenda | 0/20 | 0/20 | Thirteen reported `unsupported_portal`, three `bad_login`, four `scrape_failed`. |
| ClassLink primary agenda | 0 attempted | 1/4 | One saved 44 items. Three returned `scrape_failed`. |

Overall grade success rose from 14/24 to 16/24. Agenda success rose from 0/20 attempted to 1/24. All 20 Aeries-primary students had an empty CRM Portal 2. The two evening runs supply a comparison point, and portal content and roster membership may change tomorrow.

## Required behavior and acceptance

**Schoology assignments.** A headed replay of one failed account reached the correct Schoology tenant. The collector failed at `await response.json()`; a diagnostic read of the feed body returned `Network.getResponseBody: No resource with given identifier found`. The collector watches for feed responses while reloading a dashboard that can already have requests in flight. A response belonging to the previous document is a hypothesis to test. The other two failures still need attribution.

The collector must read both authenticated district feeds and the grade report in one collection. An explicitly valid empty feed is a successful input. An unreadable body, a login page, a wrong tenant, or a malformed payload must preserve the previous snapshot and mark that slot failed. Keep assignment identity, due dates, status and deduplication consistent with the existing parser. **All four ClassLink students should sync both grades and primary agendas**, including the previous success. Compare the saved items with what the portal currently shows. The historical count of 44 is evidence from one account and one date.

**Aeries grades.** Three of the four regressions logged `nmusd_login_page_failed`. The fourth signed in and returned `no_grades`. Among the other four failures, three had explicit credential rejections and one remained on Google's authorization page. Identify the failing sign-in step for the three page errors. For the empty report, distinguish unpublished marks from a missed course row or a report that had not finished loading.

**Retain the 12 successful Aeries grade syncs and recover each of the four regressions with accessible, published grades.** All four recoveries would yield 16/20 Aeries and 20/24 overall. Record the portal evidence for any genuine content or account limitation. Scope changes to the verified Newport-Mesa Aeries origins. Preserve other districts' sign-in, student selection and grade parsing. Keep password submission single-attempt and leave interactive Google verification or consent to the account holder.

**Aeries assignments and CRM ownership.** The 13 report-card-only accounts should retain `unsupported_portal` on the primary slot and their previous snapshot. The four generic agenda errors need a stage-specific explanation before assigning them to that group. For families with published Schoology work, the operator can configure the district ClassLink URL and independently verified ClassLink credentials in CRM Portal 2. Grade Checker should then populate the secondary slot even when the primary slot is unsupported. Verify one configured secondary slot before recommending wider setup. The user owns SQL and CRM adjustments. [Portal 2 setup](../../../README.md#newport-mesa-franchise-28)

**WakeID.** Three runnable Franchise 92 records referenced WakeID at follow-up. No job covering them had run since `642b8c7`; the earlier franchise grade job attempted two students and its agenda job attempted zero. Report grade and agenda coverage from the first comparable post-push job. Until then the operational verdict is **unverified**. Investigate WakeID code only if there is a reproducible WakeID failure.

## Evidence for closing the work

Use applied per-student, per-slot outcomes in a subsequent normal run. Report retained, recovered and newly failing students for each cohort, with the job time, attempted denominator and fixed failure reasons. Identify roster changes separately. Track a stored primary or secondary agenda success even when the other slot causes the student-level job counter to show an error. Use aggregate counts in shared artifacts. Keep intermediate browser checks labeled as local verification until the stored outcomes confirm them.
