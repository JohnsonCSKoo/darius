"""Windows process helpers for long benchmark runs."""
import ctypes
from ctypes import wintypes

PROCESS_SET_INFORMATION = 0x0200
ProcessPowerThrottling = 4
PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1


class PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]


def unthrottle(pid: int) -> bool:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not h:
        return False
    st = PROCESS_POWER_THROTTLING_STATE(PROCESS_POWER_THROTTLING_CURRENT_VERSION,
                                        PROCESS_POWER_THROTTLING_EXECUTION_SPEED, 0)
    ok = k32.SetProcessInformation(h, ProcessPowerThrottling, ctypes.byref(st), ctypes.sizeof(st))
    k32.CloseHandle(h)
    return bool(ok)




def unthrottle_self() -> None:
    """Replays run at below-normal priority; on Windows 11 that also makes them EcoQoS, which
    keeps them on the efficiency cores of a hybrid CPU (v0.8 found replays 4x slower). Called
    by each replay worker; a no-op elsewhere."""
    import os
    if os.name == "nt":
        try:
            unthrottle(os.getpid())
        except Exception:
            pass
