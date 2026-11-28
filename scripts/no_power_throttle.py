"""Turn off Windows power throttling (EcoQoS) for given processes, keeping their priority.

    python scripts/no_power_throttle.py <pid> [<pid> ...]

Windows 11 runs background below-normal processes as EcoQoS, which on hybrid CPUs keeps
them on the efficiency cores. Replays run at below-normal priority so they yield to
interactive work, but they should still be allowed on the performance cores when those
are idle. This sets PROCESS_POWER_THROTTLING_EXECUTION_SPEED off for each pid (per process,
nothing system-wide; it ends with the process).
"""
import sys

from darius.bench.winproc import unthrottle

if __name__ == "__main__":
    for p in sys.argv[1:]:
        print(p, "ok" if unthrottle(int(p)) else "failed")
