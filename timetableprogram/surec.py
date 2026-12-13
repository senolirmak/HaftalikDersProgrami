"""Arka plan süreçleri için arayüz.

- secenekler(): Popen'e verilecek seçenekler (kendi süreç grubu/oturumu).
- canli(pid): süreç hâlâ çalışıyor mu (Linux'ta zombi = bitmiş; bu süreç başlattıysa toplanır).
- durdur(pid, zorla): süreci ve alt süreçlerini (fet-cl denemeleri) durdurur.
"""

from __future__ import annotations

import os
import signal
from pathlib import Path


def secenekler() -> dict:
    return {"start_new_session": True}


def canli(pid: int | None) -> bool:
    if not pid:
        return False
    pid = int(pid)
    try:                                               # bu süreç başlattıysa biten çocuğu topla (zombi kalmasın)
        os.waitpid(pid, os.WNOHANG)
    except (ChildProcessError, OSError):
        pass
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


def durdur(pid: int | None, zorla: bool = False) -> None:
    """Süreç grubunu durdurur. SIGTERM (zorla: SIGKILL)."""
    if not pid:
        return
    try:
        os.killpg(int(pid), signal.SIGKILL if zorla else signal.SIGTERM)
    except OSError:
        pass
