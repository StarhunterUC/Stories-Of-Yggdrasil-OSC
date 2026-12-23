from __future__ import annotations

import ctypes
import os
import sys
from typing import Any
from pathlib import Path

# The private artifact ships this marker next to its EXE. Even direct launch
# uses its own local profile, never the installed stable client's files.
if getattr(sys, 'frozen', False) and (Path(sys.executable).parent / 'NPC_MODE_DEV_ONLY.marker').is_file():
    os.environ['SOY_NPC_DEV_TEST'] = '1'
    os.environ['APPDATA'] = str(Path(os.environ.get('LOCALAPPDATA') or (Path.home() / 'AppData' / 'Local')) / 'StoriesOSC-TB19-NPC-DevProfile')

from stories_yggdrasil_osc.tls_runtime import configure_tls_runtime

# Initialize verified HTTPS trust before importing Sam.py/update clients.
# Updater fallback TLS is initialized here; Sam.py uses WinHTTP/Schannel directly on Windows.
configure_tls_runtime()

from stories_yggdrasil_osc.app_v0814 import run
from stories_yggdrasil_osc.crash_reporting import watchdog_main, record_exception, save_report, make_report

_MUTEX_NAME = r"Local\StoriesOfYggdrasilOSCDesktop"
_ERROR_ALREADY_EXISTS = 183


def _acquire_single_instance() -> Any | None:
    """Prevent duplicate Desktop OSC processes from binding the same UDP port.

    The Windows application previously allowed a second launch, which created a
    second Sam.py poller and then failed to bind the local OSC port with WinError
    10048. A named mutex is process-wide, requires no extra dependency, and is
    released automatically if the process crashes.
    """
    if os.name != "nt":
        return object()

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel32.CloseHandle.restype = ctypes.c_bool

    handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())

    if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        try:
            ctypes.windll.user32.MessageBoxW(
                None,
                "Stories Of Yggdrasil OSC is already running.",
                "Stories Of Yggdrasil OSC",
                0x40,
            )
        except Exception:
            pass
        return None

    return (kernel32, handle)


def _release_single_instance(instance: Any | None) -> None:
    if os.name != "nt" or not instance:
        return
    try:
        kernel32, handle = instance
        kernel32.CloseHandle(handle)
    except Exception:
        pass


def _capture_previous_install_error() -> None:
    # Import only a short allowlisted outcome. Never include installer log text.
    import json
    from stories_yggdrasil_osc.config import get_app_data_dir
    path = get_app_data_dir() / "update_result.json"
    if not path.exists():
        return
    try:
        result = json.loads(path.read_text(encoding="utf-8-sig"))
        if result.get("ok") is False:
            from stories_yggdrasil_osc import __version__
            save_report(make_report("installer_error", __version__, phase=result.get("phase", "unknown")))
        path.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError):
        pass


def main() -> int:
    if len(sys.argv) == 5 and sys.argv[1] == "--soy-watchdog":
        return watchdog_main(int(sys.argv[2]), sys.argv[3], sys.argv[4])
    _capture_previous_install_error()
    instance = _acquire_single_instance()
    if instance is None:
        return 0
    try:
        try:
            run()
            return 0
        except Exception as exc:
            from stories_yggdrasil_osc import __version__
            record_exception(exc, __version__)
            raise
    finally:
        _release_single_instance(instance)


if __name__ == "__main__":
    sys.exit(main())
