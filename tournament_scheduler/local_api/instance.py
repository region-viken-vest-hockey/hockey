"""Single-instance protection for one workspace, with clean shutdown.

An exclusive process lock on a file in the workspace's private state directory
is the whole mechanism: the kernel drops it when the process dies, so a crash
never leaves a stale lock that blocks the next start. The lock file records only
the port (never a token).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from tournament_scheduler.infrastructure.local_store_locking import acquire_fd, release_fd

STATE_DIR = ".operate"


class InstanceRunningError(RuntimeError):
    pass


class WorkspaceInstance:
    def __init__(self, workspace: Path) -> None:
        self.state_dir = Path(workspace) / STATE_DIR
        # Raw descriptor: no file wrapper to fail between acquire and release.
        self._lock_fd: int | None = None

    @property
    def bootstrap_file(self) -> Path:
        return self.state_dir / "bootstrap"

    @property
    def port_file(self) -> Path:
        return self.state_dir / "instance.port"

    def acquire(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = acquire_fd(self.state_dir / "instance.lock", timeout=0)
        if fd is None:
            raise InstanceRunningError(f"another operate instance already runs on {self.state_dir.parent}")
        self._lock_fd = fd

    def publish(self, port: int, bootstrap_token: str) -> None:
        """Record the port and a 0600 bootstrap file for the local launcher only.

        Port metadata is written to a dedicated :attr:`port_file`, never to the
        byte-range locked lease file (Windows locking is mandatory and would
        otherwise collide with readers of the metadata).
        """
        if self._lock_fd is None:
            raise RuntimeError("instance not acquired")
        port_path = self.port_file
        tmp = port_path.with_name(port_path.name + ".tmp")
        tmp.unlink(missing_ok=True)
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "w") as out:
                out.write(json.dumps({"pid": os.getpid(), "port": port}))
            os.replace(tmp, port_path)  # atomic: a reader never sees a partial metadata file
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        path = self.bootstrap_file
        if path.is_symlink():
            raise OSError(f"refusing to write the bootstrap token through a symlink: {path}")
        tmp = path.with_name(path.name + ".tmp")
        tmp.unlink(missing_ok=True)
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "w") as out:
                out.write(bootstrap_token)
            os.replace(tmp, path)  # atomic: a reader never sees a partial or wrong-mode token file
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def release(self) -> None:
        fd = self._lock_fd
        self._lock_fd = None
        # Bootstrap cleanup must never prevent the lease release: run it first
        # but guarantee the descriptor is released even if cleanup fails.
        try:
            self.bootstrap_file.unlink(missing_ok=True)
            self.bootstrap_file.with_name(self.bootstrap_file.name + ".tmp").unlink(missing_ok=True)
        finally:
            if fd is not None:
                release_fd(fd)
