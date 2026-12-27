# RVV Miniputt: publish

Publish the most recent successful Stage 4 export already on disk. This procedure does **not** run or rerun the planning pipeline.

Read `audit-publication.md` and the publication and semantic-audit sections in `.agents/skills/rvv/SKILL.md` first. They are the canonical policy; this file only describes the shared command procedure.

## Preconditions

- `.pipeline/stage4_export.json` must reference a usable export in its `data.output_files` map;
- `data.errors` must be empty;
- the current export must satisfy the repository's publication gate: deterministic hard verification, artifact parity/freshness, and a fresh semantic audit. A full-season semantic `FAIL`/`REVIEW_REQUIRED` is planning debt retained as diagnostic; publication eligibility for the exact delta is decided by the deterministic tournament-scoped result: `ELIGIBLE` publishes both accepted **booked** placements and clearly labelled **proposed/awaiting-confirmation** placements (a missing accepted booking is not by itself a blocker), `HELD` names a placement whose own evidence explicitly rejects/contradicts it or a published entry removed without a canonical cancellation, `BLOCKED` names a global safety defect, and `NOT_CHECKABLE` falls back to the full semantic-audit gate where `PASS` or an explicitly operator-approved `REVIEW_REQUIRED` is required;
- publishing a proposed placement must never assert the ice is booked. The publish preflight reads the exported HTML/XLSX bytes back and fails closed when a proposed tournament is rendered as booked or with no booking presentation at all; regenerate the export rather than editing the artifact. Never fabricate a booking-set event, downgrade/forge an audit verdict, hand-edit audit artifacts, or add an unscoped bypass flag to make a proposal publishable;
- the public HTML/XLSX/club projection must show each proposed interval as awaiting confirmation; do not silently present it as confirmed;
- the current export must satisfy the XLSX/HTML artifact-parity + canonical freshness preflight (`export_parity.json` status `PASS`). A `FAIL` or `NOT_CHECKABLE` pair is refused; regenerate the projection from current canonical state instead of publishing it. Inspect an existing pair read-only with `scripts/rvv-miniputt export-parity --export-dir <dir> [--json]`;
- hard verification and public-bundle sanitization remain mandatory;
- the season must agree with the club calendars: publishing stops on a mismatch that the operator has not named with `--accept-calendar-mismatch <id>`, and lists what the calendars could not confirm. See [`republish.md`](republish.md#4-verify-before-publication);
- when a promoted canonical season exists, the export being audited/published must represent the intended current canonical season revision/decision state. If `season move`, `season apply`, `season approve`, `season unapprove` or another canonical mutation happened after the current export, regenerate with `scripts/rvv-miniputt season export --season <season>` and audit that fresh projection before publishing.

Do not treat outer checkpoint staleness by itself as proof that the referenced Stage 4 export is unusable; the publication command resolves and validates the persisted export through repository code. Conversely, do not knowingly publish an older derived projection after canonical season/decision state changed merely because an old Stage 4 checkpoint still exists.

If no usable current Stage 4 export exists, stop and tell the user to generate it through the canonical `run` or `season export` workflow. Do not silently generate a new plan as part of publish.

## Publish

When the user has explicitly requested public publication, invoke:

```bash
scripts/rvv-miniputt operator publish --confirm-public
```

This does not publish yet. After every gate has passed it prints a table of what changes from the version that is live now, and a confirmation code, and stops:

1. Show the operator the whole table: every tournament row with its published and new value, booking changes, and public files that are added, changed or removed. Do not summarize rows away. Say plainly if it reads `KAN IKKE BEKREFTES`, if a file is removed, or if something changed that the operator did not ask for.
2. Ask the operator to confirm these changes, and wait for the answer. A request to publish that came before the table is not that confirmation.
3. After the operator confirms, run the same command with the code from that table:

```bash
scripts/rvv-miniputt operator publish --confirm-public --confirm <code>
```

The code covers only the changes that were shown. If the export or the live season changed since then, the command publishes nothing and prints a new table: show it and ask again. Never pass a code for a table the operator has not seen, and never answer for them. A person at a terminal gets the question directly and types `publiser`; no code is needed there.

To look at the changes earlier, for example before the semantic audit is done, compare the exports without publishing:

```bash
git fetch origin gh-pages:refs/remotes/origin/gh-pages
scripts/rvv-miniputt season export-diff --season <season> --from published --to current [--all-differences]
```

`--confirm-public` confirms the public-publication action only. It must not bypass hard verification, audit requirements, sanitization, or reachability checks.

If publication fails because the semantic audit is missing/stale or the tournament-scoped scope is `HELD`/`BLOCKED`, use the canonical audit flow from the shared RVV skill (`operator audit-context` for the bounded overview, `operator audit-evidence --item/--tournament/--club/--category` to pull exact supporting detail, then harness judgment + `operator audit-submit`, or the documented headless `operator audit-run` path when appropriate) and resolve the named affected tournament. A `HELD` placement is one whose own booking evidence explicitly rejects or conflicts with it, or a published entry removed without a canonical cancellation: replan/correct that placement (or record the real rejection) rather than forcing it public. A placement that is merely **proposed** (no accepted booking yet) is not a failure: it publishes as awaiting confirmation, which is exactly how RVV sends the plan to host clubs to request a reservation. Unrelated full-season planning debt does not require a fake audit verdict; never reclassify a retained `FAIL` or hand-edit the audit artifact to make publication possible.

On failure, report the repository error and any pending operator questions. Do not improvise around a blocking gate.

On success, report:

- which export/run was published;
- the canonical season/revision represented by that export when applicable;
- the published URL/result returned by the repository;
- relevant warnings that remain non-blocking.

## Record the publication on `main`

A successful publish only changes the public site. The checkpoint that records it (publication evidence, operations history, `season.json` hashes, regenerated change-log) lands on `main` through a bookkeeping PR. Until that PR merges, `main` still treats the previous publication as the last recorded one.

- Open the checkpoint PR immediately after publishing and merge it **before** the next publish or any other season change. Do not leave it open.
- Before publishing, check the whole checkpoint history, not only the latest publication:
  - list checkpoint PRs in **every** state (`gh pr list --search "checkpoint publication" --state all --json number,state,mergedAt`). An open PR must be merged first. A PR that is **closed and not merged** is a skipped checkpoint and a gap, unless a **merged** PR names it as superseded (`Supersedes #<n>`) and retains that publication's `evidence/publications/` entry, as #902 did for #896. Such a reconciled gap does not block publishing;
  - take `pages_commit` from the newest `season/*/evidence/publications/*/publication_evidence.json` on `main` and confirm `git log <pages_commit>..gh-pages --grep "Publish season run"` is empty. Any commit listed is a publication `main` never recorded. Comparing only the live run id with the newest evidence entry is not enough: it passes when an earlier checkpoint was skipped; `operator publish` now enforces a stricter form (#907): it reads evidence from the refreshed `main`, requires **every** `Publish season run` commit on the refreshed `gh-pages` to have an evidence entry there (an older masked gap also refuses), and names the unrecorded commits; a publication whose evidence entry is retained on `main` (checkpoint or merged reconciliation) does not block;
  A gap means stop and report it. Do not publish on top of it.
- A skipped checkpoint cannot be repaired cleanly later: the generated, hash-chained files (`operations.json`, `season.json`, `change-log.md`) conflict with every later publication's bookkeeping. This happened with run-2026-10-31T09-20 (PR #896 left open; only its evidence could be retained, in #902).

## Rollback

Use the repository rollback/history commands documented in the shared RVV skill. Confirm the target published run with the user before performing a rollback because it is another public-facing change.
