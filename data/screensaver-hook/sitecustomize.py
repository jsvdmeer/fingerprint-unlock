"""fingerprint-unlock: load the fingerprint indicator into cinnamon-screensaver.

This directory is only put on PYTHONPATH by the cinnamon-screensaver wrapper
(/usr/libexec/fingerprint-unlock/cinnamon-screensaver). The system's own
sitecustomize is run as well, and nothing here may break the lock screen.
"""
import os
import sys


def _run_system_sitecustomize():
    import sysconfig
    path = os.path.join(sysconfig.get_paths()["stdlib"], "sitecustomize.py")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            exec(compile(f.read(), path, "exec"), {"__name__": "sitecustomize"})


def _load_indicator():
    hook_dir = os.path.dirname(os.path.abspath(__file__))
    # Child processes should not inherit the hook.
    parts = [p for p in os.environ.get("PYTHONPATH", "").split(":") if p and p != hook_dir]
    if parts:
        os.environ["PYTHONPATH"] = ":".join(parts)
    else:
        os.environ.pop("PYTHONPATH", None)
    if os.environ.pop("FINGERPRINT_UNLOCK_SCREENSAVER", None) != "1":
        return
    if not sys.argv or not sys.argv[0].endswith("cinnamon-screensaver-main.py"):
        return
    sys.path.append(os.path.dirname(hook_dir))
    from fingerprint_unlock import screensaver_ext
    screensaver_ext.install()


try:
    _run_system_sitecustomize()
except Exception as e:  # noqa: BLE001
    print("sitecustomize:", e, file=sys.stderr)
try:
    _load_indicator()
except Exception as e:  # noqa: BLE001
    print("fingerprint-unlock: indicator not loaded:", e, file=sys.stderr)
