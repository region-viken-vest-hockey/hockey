"""GitHub Pages destination adapter."""

from __future__ import annotations

import hashlib
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tournament_scheduler.application.ports.destinations import (
    DestinationAdapter,
    DestinationKind,
    WriteArtifact,
    WriteResult,
    GITHUB_PAGES_FEATURES,
    github_pages_capabilities,
)
from tournament_scheduler.application.ports.common import PortCapabilities, PortError, PortErrorCode
from tournament_scheduler.infrastructure.git import GitTransport, GitTransportError


@dataclass(frozen=True)
class GitHubPagesOptions:
    """Options for GitHub Pages destination writes."""
    dry_run: bool = False
    repo_path: str | Path | None = None
    branch: str = "gh-pages"
    commit_message: str | None = None
    stale_export_refusal: bool = True
    require_authorization: bool = True
    authorized_by: str | None = None
    authorization_ref: str | None = None


class GitHubPagesDestination:
    """Destination adapter for publishing to GitHub Pages."""

    def __init__(self, repo_path: str | Path) -> None:
        self._repo_path = Path(repo_path)
        self._git_transport = GitTransport(self._repo_path)
        self._adapter_id = "github-pages-destination"

    def capabilities(self) -> PortCapabilities:
        return github_pages_capabilities(self._adapter_id)

    def _verify_authorization(self, options: GitHubPagesOptions) -> None:
        """Verify that the publish operation is authorized."""
        if options.require_authorization:
            if not options.authorized_by or not options.authorization_ref:
                raise PortError(
                    PortErrorCode.AUTHORIZATION_REQUIRED,
                    "GitHub Pages publication requires explicit operator authorization (authorized_by and authorization_ref)"
                )

    def _check_stale_export(self, target_path: Path, expected_fingerprint: str | None) -> bool:
        """Check if the target export is stale compared to expected fingerprint."""
        if not expected_fingerprint:
            return False

        manifest_path = target_path / "export_manifest.json"
        if not manifest_path.exists():
            return True  # No manifest = stale

        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            return manifest.get("export_fingerprint") != expected_fingerprint
        except Exception:
            return True  # Can't read manifest = treat as stale

    def write(
        self,
        artifacts: tuple[WriteArtifact, ...],
        *,
        destination: DestinationKind,
        target: str,
        options: GitHubPagesOptions | None = None,
    ) -> WriteResult:
        """Write artifacts to GitHub Pages by committing to the gh-pages branch."""
        if destination != DestinationKind.GITHUB_PAGES:
            raise ValueError(f"GitHubPagesDestination only supports {DestinationKind.GITHUB_PAGES}")

        opts = options or GitHubPagesOptions()
        self._verify_authorization(opts)

        target_path = Path(target) if target else self._repo_path

        # For dry run, just check what would happen
        if opts.dry_run:
            written = [a.name for a in artifacts]
            if opts.stale_export_refusal and self._check_stale_export(target_path, None):
                return WriteResult(
                    destination=destination,
                    target=str(target_path),
                    artifacts_written=(),
                    failed_artifacts=tuple(written),
                )
            return WriteResult(
                destination=destination,
                target=str(target_path),
                artifacts_written=tuple(written),
                failed_artifacts=(),
            )

        # Ensure we're in a git repo
        if not self._git_transport.is_git_repo(target_path):
            raise PortError(
                PortErrorCode.NOT_FOUND,
                f"Not a git repository: {target_path}"
            )

        # Use worktree for gh-pages to avoid disrupting working tree
        with tempfile.TemporaryDirectory() as tmpdir:
            worktree_path = Path(tmpdir) / "gh-pages-worktree"

            try:
                # Create worktree for gh-pages branch
                self._git_transport.create_worktree(worktree_path, opts.branch, force_new_branch=True)

                # Check stale export
                if opts.stale_export_refusal:
                    expected_fp = None
                    for a in artifacts:
                        if a.name == "export_manifest.json":
                            try:
                                manifest = json.loads(a.content)
                                expected_fp = manifest.get("export_fingerprint")
                                break
                            except Exception:
                                pass
                    if self._check_stale_export(worktree_path, expected_fp):
                        raise PortError(
                            PortErrorCode.REVISION_CONFLICT,
                            "Stale export detected: published content does not match expected fingerprint"
                        )

                # Write all artifacts
                written = []
                failed = []
                for artifact in artifacts:
                    try:
                        dest_file = worktree_path / artifact.name
                        dest_file.parent.mkdir(parents=True, exist_ok=True)
                        content_bytes = artifact.content if isinstance(artifact.content, bytes) else artifact.content.encode("utf-8")
                        dest_file.write_bytes(content_bytes)

                        # Verify parity
                        actual_hash = hashlib.sha256(dest_file.read_bytes()).hexdigest()
                        if actual_hash != artifact.sha256:
                            raise ValueError(f"Parity check failed for {artifact.name}")

                        written.append(artifact.name)
                    except Exception as e:
                        failed.append(artifact.name)
                        print(f"Failed to write {artifact.name}: {e}")

                if failed:
                    raise PortError(
                        PortErrorCode.UNAVAILABLE,
                        f"Failed to write artifacts: {', '.join(failed)}"
                    )

                # Stage, commit, and push
                commit_msg = opts.commit_message or f"Publish export: {len(written)} artifacts"
                self._git_transport.add_all(worktree_path)
                committed = self._git_transport.commit(worktree_path, commit_msg)

                # If nothing to commit, that's fine
                if not committed:
                    pass

                # Push to origin
                self._git_transport.push(worktree_path, opts.branch)

                return WriteResult(
                    destination=destination,
                    target=str(target_path),
                    artifacts_written=tuple(written),
                    failed_artifacts=tuple(failed),
                )

            except GitTransportError as e:
                raise PortError(PortErrorCode.UNAVAILABLE, str(e)) from e
            finally:
                # Clean up worktree
                self._git_transport.remove_worktree(worktree_path, force=True)

    def promote_export(
        self,
        export_dir: str | Path,
        *,
        expected_export_fingerprint: str,
        source_run_id: str | None,
        pages_run_id: str,
        pages_bundle_fingerprint: str | None,
        pages_commit: str | None,
        pages_branch: str | None,
        authorized_by: str,
        authorization_ref: str,
    ) -> WriteResult:
        """Promote a local export directory to GitHub Pages (full lifecycle)."""
        from tournament_scheduler.publication.export_lifecycle import promote_export_manifest

        export_path = Path(export_dir)

        # First verify the export manifest
        manifest = promote_export_manifest(
            export_path,
            expected_export_fingerprint=expected_export_fingerprint,
            source_run_id=source_run_id,
            pages_run_id=pages_run_id,
            pages_bundle_fingerprint=pages_bundle_fingerprint,
            pages_commit=pages_commit,
            pages_branch=pages_branch,
        )

        # Now write all artifacts from the export directory to GitHub Pages
        artifacts = []
        for file_path in export_path.rglob("*"):
            if file_path.is_file():
                rel_path = file_path.relative_to(export_path)
                content = file_path.read_bytes()
                sha256 = hashlib.sha256(content).hexdigest()
                ext = rel_path.suffix.lower()
                mime_map = {
                    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    ".csv": "text/csv",
                    ".ics": "text/calendar",
                    ".html": "text/html",
                    ".json": "application/json",
                }
                mime_type = mime_map.get(ext, "application/octet-stream")
                artifacts.append(WriteArtifact(
                    name=str(rel_path),
                    media_type=mime_type,
                    sha256=sha256,
                    size_bytes=len(content),
                    content=content,
                ))

        return self.write(
            tuple(artifacts),
            destination=DestinationKind.GITHUB_PAGES,
            target=str(self._repo_path),
            options=GitHubPagesOptions(
                authorized_by=authorized_by,
                authorization_ref=authorization_ref,
                repo_path=self._repo_path,
                branch=pages_branch or "gh-pages",
            ),
        )