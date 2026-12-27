"""Decide whether one prepared public bundle may be published now.

Runs after every safety gate and before anything is pushed. A preview never publishes.
A publish needs an explicit approval of this bundle, and the operator commands also need
a confirmation of the changes that were shown (:mod:`.publish_changes`).
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from .capability_result import CapabilityResult
from .escalation import EscalationType, Question, raise_question
from .publish_changes import CHANGES_KEY, PublishChangesError, build_publish_changes
from .run_manifest import RunManifest

_CAPABILITY = "pages_publish"


def decide_publication(
    *,
    work_dir: str,
    run_id: str,
    export_dir: str,
    bundle_dir: str,
    bundle_result: CapabilityResult,
    bundle_fingerprint: str,
    target_fingerprint: str,
    repo_dir: str,
    branch: str,
    remote: str,
    push: bool,
    diff: Mapping[str, list[str]],
    urls: tuple[str, str] | None,
    dry_run: bool,
    confirm_public: bool,
    confirm_changes: str | None,
    season_content: bool,
    is_approved_answer: Callable[[str], bool],
    preview_evidence: Callable[[], list[str]],
    trace: Callable[..., None],
) -> tuple[CapabilityResult | None, dict[str, Any]]:
    """Return ``(result that stops here, details)``; the result is ``None`` when publishing may continue.

    ``confirm_changes`` is the code of the changes that the operator confirmed. Every
    command passes a string, which is empty until something was confirmed. ``None`` is for
    code that calls the action directly and has no operator to ask.
    """

    changes: dict[str, Any] | None = None
    problem = ""
    if season_content:
        try:
            changes = build_publish_changes(
                bundle_dir=bundle_dir, export_dir=export_dir, repo_dir=repo_dir, branch=branch,
                remote=remote, push=push, bundle_fingerprint=bundle_fingerprint,
            )
        except PublishChangesError as exc:
            problem = f"Endringene mot publisert versjon kunne ikke vises: {exc}."
    if problem:
        # Nothing may be approved, asked about or published while the changes are unknown.
        trace(status="blocked", detail="changes from the live publication could not be read")
        return CapabilityResult.blocked(
            f"Ikke publisert. {problem}",
            capability=_CAPABILITY,
            suggested_actions=["Rett feilen og kjør kommandoen på nytt"],
            evidence=[f"bundle_fingerprint={bundle_fingerprint}", f"target_fingerprint={target_fingerprint}"],
            artifacts=list(bundle_result.artifacts),
        ), {}
    code = str(changes["code"]) if changes else ""
    details: dict[str, Any] = {CHANGES_KEY: changes} if changes else {}
    evidence = [f"bundle_fingerprint={bundle_fingerprint}", f"target_fingerprint={target_fingerprint}"]
    if code:
        evidence.append(f"change_code={code}")
    artifacts = list(bundle_result.artifacts)
    counts = f"+{len(diff['add'])} ~{len(diff['update'])} -{len(diff['remove'])}"

    question = Question(
        type=EscalationType.EXTERNAL_PUBLICATION.value,
        capability=_CAPABILITY,
        # The question id follows the summary, so an answer covers only the changes it was asked about.
        summary=(
            f"Godkjenn offentlig publisering av kjøring {run_id} til '{branch}' "
            f"(bunt {bundle_fingerprint[:12]}, mål {target_fingerprint[:12]}"
            f"{f', endringer {code}' if code else ''})?"
        ),
    )

    def ask() -> None:
        confirm = f" --confirm {code}" if code else ""
        question.context = f"{bundle_result.summary} Endringer under /latest/: {counts}."
        question.alternatives = [
            f"Kjør 'rvv-miniputt operator publish --confirm-public{confirm}' for å publisere denne bunten med en gang",
            f"Svar 'godkjenn' på spørsmål {question.id} for en varig godkjenning",
        ]
        question.recommendation = "Se over endringstabellen og personvernrapporten før godkjenning."
        if urls:
            question.impact = f"Publiserer offentlig til {urls[0]} og {urls[1]}."
        raise_question(work_dir, question)

    if dry_run:
        ask()
        trace(status="dry_run", question_id=question.id, detail="preview only; nothing published")
        return CapabilityResult.ok(
            f"Forhåndsvisning av publisering til '{branch}' — ingen publisering utført ({counts} under /latest/).",
            capability=_CAPABILITY,
            evidence=[*evidence, f"question_id={question.id}", *preview_evidence()],
            details=details,
            artifacts=artifacts,
        ), details

    if confirm_public:
        if confirm_changes is None or not season_content or (changes and changes["already_public"]):
            return None, details
        if changes and confirm_changes == code:
            return None, details
        trace(status="blocked", question_id=question.id, detail="confirmation of the shown changes required")
        summary = (
            f"Ikke publisert. Koden {confirm_changes} gjelder ikke lenger, fordi endringene ikke er de samme "
            "som ble vist da."
            if confirm_changes
            else "Ikke publisert ennå. Se over endringene og bekreft dem."
        )
        actions = [
            "Når endringene er bekreftet: kjør 'rvv-miniputt operator publish' med de samme valgene "
            f"og --confirm-public --confirm {code}"
        ]
        return CapabilityResult.blocked(
            summary, capability=_CAPABILITY, suggested_actions=actions,
            evidence=evidence, details=details, artifacts=artifacts,
        ), details

    existing = next((q for q in RunManifest(work_dir).all_questions() if q.get("id") == question.id), None)
    if existing is not None and existing.get("answered"):
        answer = existing.get("answer") or ""
        if is_approved_answer(answer):
            return None, details
        trace(status="rejected", question_id=question.id, detail=f"prior answer rejected: {existing.get('answer')!r}")
        return CapabilityResult.blocked(
            f"Publisering av denne bunten ble avvist tidligere (svar: {existing.get('answer')!r}).",
            capability=_CAPABILITY,
            problems=["Godkjenning avvist for denne bunt-/mål-kombinasjonen."],
            evidence=evidence, details=details,
            artifacts=artifacts,
        ), details

    ask()
    trace(status="blocked", question_id=question.id, detail="explicit publication approval required")
    return CapabilityResult.blocked(
        f"Publisering krever eksplisitt godkjenning for denne bunten (bunt {bundle_fingerprint[:12]}, "
        f"mål {target_fingerprint[:12]}).",
        capability=_CAPABILITY,
        suggested_actions=list(question.alternatives),
        evidence=[
            *evidence,
            f"question_id={question.id}",
            *(f"diff_{kind}={len(diff[kind])}" for kind in ("add", "update", "remove")),
        ],
        details=details,
        artifacts=artifacts,
    ), details


__all__ = ["decide_publication"]
