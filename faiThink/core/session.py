"""Only one process can issue actions through a given local controller port."""
import os
from contextlib import contextmanager

from faiThink.config import ROOT


@contextmanager
def control_lease(ctl, directory=ROOT / "run"):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / f"ctl-{int(ctl)}.lock").open("a+b") as fd:
        if not fd.tell():
            fd.write(b"1")
            fd.flush()
        fd.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(f"控制端口 {ctl} 已由另一个 faiThink 进程占用") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                fd.seek(0)
                msvcrt.locking(fd.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
