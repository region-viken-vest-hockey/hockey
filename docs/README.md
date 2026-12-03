# Documentation map

The root [`README.md`](../README.md) is the starting point for understanding what RVV Miniputt does, its inputs and outputs, and the normal operator workflow.

This directory contains maintained documentation for the **current** system, accepted architecture decisions, and a small amount of external or prior-season reference material.

## Authority

When documents disagree, follow [`../AGENTS.md`](../AGENTS.md): current code/tests/controlled inputs first, then the shared RVV runbook, then maintained docs, then accepted ADRs. Historical implementation sequence is context only.

External federation policy is different: the NIHF Kampveileder is authoritative for rules it explicitly defines. The committed Markdown conversion is a generated, machine-readable view of the source PDF; when the conversion and PDF disagree, the PDF wins.

## Maintained current documentation

| Document | Purpose |
|---|---|
| [`system-architecture.md`](system-architecture.md) | Current system boundaries, sources of truth and workflows. |
| [`architecture/planning-model.md`](architecture/planning-model.md) | Maintained Mermaid diagrams for system/data flow, planning decisions and season authority; concept/owner routing. |
| [`architecture/README.md`](architecture/README.md) | Archify regeneration and semantic diagram maintenance instructions. |
| [`architecture/io-dependency-map.md`](architecture/io-dependency-map.md) | Inventory of Git/path/transport assumptions by I/O kind, with owners and target ports. |
| [`architecture/rule-catalog.md`](architecture/rule-catalog.md) | Generated canonical rule/objective/obligation identity, classification, ownership and precedence catalog. |
| [`rvv-miniputt-pipeline.md`](rvv-miniputt-pipeline.md) | Four-stage season-planning flow, review and publication workflow. |
| [`offline-html-bundle.md`](offline-html-bundle.md) | Offline local HTML bundle (folder and ZIP): gates, filenames, destinations, sharing vs publication. |
| [`rvv-miniputt-input-formats.md`](rvv-miniputt-input-formats.md) | Canonical planner workbook and registration interchange contract. |
| [`rvv-miniputt-rules-report.md`](rvv-miniputt-rules-report.md) | Maintained rules/report wording used by review output. |
| [`application-architecture.md`](application-architecture.md) | Application-layer dependency and adapter boundaries. |
| [`run-manifest-schema.md`](run-manifest-schema.md) | Durable run/decision state contract. |
| [`engineering-principles.md`](engineering-principles.md) | Repository-wide engineering and maintenance principles. |
| [`ci.md`](ci.md) | Verification and CI behavior. |
| [`windows-distribution.md`](windows-distribution.md) | Self-contained Windows packaging layout, per-user data separation and update implications. |
| [`macos-distribution.md`](macos-distribution.md) | Self-contained macOS universal2 (arm64 + x86_64) packaging layout, code signing, notarization and update implications. |
| [`security.md`](security.md) | Credential/session handling requirements. |
| [`ownership-and-handover.md`](ownership-and-handover.md) | Operational ownership, recovery and maintainer transfer. |
| [`power-automate-github-sync.md`](power-automate-github-sync.md) | Microsoft 365 registration/integration flow. |
| [`rvv-miniputt-deployment-architecture.md`](rvv-miniputt-deployment-architecture.md) | Current runtime and GitHub Pages publication architecture. |
| [`ai-operator-product-direction.md`](ai-operator-product-direction.md) | Short statement of the operator/product boundary. |

Shared agent operating policy lives in [`../.agents/skills/rvv/SKILL.md`](../.agents/skills/rvv/SKILL.md), not in harness-specific command files.

See [ADR 0005: reconciliation is not planning](adr/0005-reconciliation-is-not-planning.md) for the binding workflow, evidence, hard-check and effective-projection boundaries. Its implementation is tracked by #504; do not assume current code already conforms.

See [ADR 0009: planning I/O ports and backend-neutral readiness](adr/0009-planning-io-ports-and-backend-neutral-readiness.md) for the typed I/O contracts, ice-time source separation and phased decoupling from Git/RVV paths.

See [ADR 0008: season maintenance ownership split](adr/0008-season-maintenance-ownership-split.md) for who owns domain rules, CP-SAT search, deterministic repair and operator judgement during maintenance of a promoted season.

## Architecture decisions

[`adr/`](adr/) contains accepted ADRs. ADRs explain durable decisions and rationale; they are not a backlog or runbook.

## Reference material

- [`kampveileder-for-3-mot-3-spill-revidert-august-25.pdf`](kampveileder-for-3-mot-3-spill-revidert-august-25.pdf) is the external NIHF source reference material.
- [`kampveileder-for-3-mot-3-spill-revidert-august-25.md`](kampveileder-for-3-mot-3-spill-revidert-august-25.md) is generated from that PDF with Microsoft MarkItDown for search, agent review and rule reconciliation. Do not edit it manually.
- [`2025/`](2025/) is retained prior-season/reference material, not current operational documentation.
- `ai-operator-roadmap.md` is only a small compatibility pointer for older source comments; the roadmap itself is retired to Git history and GitHub issues.

Regenerate the machine-readable Kampveileder with `sh scripts/convert-kampveileder.sh` after installing `markitdown[pdf]==0.1.7`. CI performs the same conversion automatically when the source or converter changes.

## Maintenance rules

1. Keep one current home for each fact. Update that document instead of adding another review/design note.
2. GitHub issues are the live implementation backlog. Do not add project-local task lists, agent backlogs, or WIP plan files.
3. Git history is the archive. Remove completed roadmaps and superseded investigations once their durable outcome is represented by current code/docs/ADRs.
4. Harness adapters stay thin and may not own independent Stage 1–4 policy.
5. Generated runtime evidence belongs under `.pipeline/`, `export/`, tests, or CI artifacts, not in maintained docs. The generated Kampveileder Markdown is an explicit exception because it is a checked-in derivative of external policy reference material, not runtime evidence.
6. `rvv-miniputt-rules-report.md` is review wording, not a second business-policy engine; keep it synchronized with the actual workbook contract, planner and verifier.
