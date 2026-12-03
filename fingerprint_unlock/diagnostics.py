"""System information and a shareable diagnostics report.

The report is in English (it is meant for developers, e.g. attached to an
issue). Host, user and real names are replaced before it is written.
"""

import ctypes.util
import glob
import os
import platform
import pwd
import re
import subprocess
import time

from . import __version__, settings
from .i18n import N_

# USB vendors that (almost) only make fingerprint sensors.
FP_VENDORS = {
    "27c6": "Goodix", "138a": "Validity/Synaptics", "10a5": "FPC", "1c7a": "LighTuning/EgisTec",
    "2808": "Focaltech", "147e": "Upek", "08ff": "AuthenTec", "298d": "Next Biometrics",
    "05ba": "DigitalPersona", "1491": "Futronic",
}

# Row keys and their (translatable) labels, in display order.
LABELS = {
    "program": N_("Program"),
    "system": N_("System"),
    "desktop": N_("Desktop environment"),
    "sensor": N_("Sensor"),
    "usb": N_("USB sensors"),
    "libfprint": "libfprint",
    "fprintd": "fprintd",
    "helper": N_("Lock screen helper"),
}


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _run(cmd, timeout=10):
    """(returncode, output); returncode None if the command could not run."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res.returncode, (res.stdout or res.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)


def usb_sensors():
    """Fingerprint-looking USB devices: (vendor:product, description)."""
    found = []
    for dev in glob.glob("/sys/bus/usb/devices/*"):
        vendor = _read(os.path.join(dev, "idVendor"))
        product = _read(os.path.join(dev, "idProduct"))
        if not vendor:
            continue
        desc = " ".join(filter(None, (_read(os.path.join(dev, "manufacturer")),
                                      _read(os.path.join(dev, "product")))))
        if vendor in FP_VENDORS or "finger" in desc.lower():
            found.append(("%s:%s" % (vendor, product), desc or FP_VENDORS.get(vendor, "")))
    return sorted(set(found))


def _package_of(path):
    code, out = _run(["dpkg-query", "-S", path])
    if code != 0 or ":" not in out:
        return None
    pkg = out.split(":")[0]
    code, ver = _run(["dpkg-query", "-W", "-f=${Version}", pkg])
    return "%s %s" % (pkg, ver) if code == 0 else pkg


def _fprintd_binary():
    for path in ("/usr/libexec/fprintd", "/usr/lib/fprintd"):
        if os.path.exists(path):
            return path
    return None


def libfprint_path():
    """The libfprint that fprintd loads (falls back to the linker's choice)."""
    binary = _fprintd_binary()
    if binary:
        code, out = _run(["ldd", binary])
        if code == 0:
            m = re.search(r"libfprint-2\.so\.\d+ => (\S+)", out)
            if m:
                return os.path.realpath(m.group(1))
    name = ctypes.util.find_library("fprint-2")
    return name or None


def libfprint_info():
    path = libfprint_path()
    if not path:
        return "not found"
    if not os.path.isabs(path):
        return path
    return _package_of(path) or "%s (not from a package)" % path


def fprintd_info():
    binary = _fprintd_binary()
    if not binary:
        return "not found"
    return _package_of(binary) or "%s (not from a package)" % binary


def os_name():
    for line in _read("/etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip('"')
    return platform.system()


def daemon_state():
    """systemd state of the helper: active, inactive, failed, activating, ..."""
    code, out = _run(["systemctl", "--user", "is-active", "fingerprint-unlock-daemon.service"])
    return out if code is not None and out and " " not in out else "unknown"


def system_info(fp):
    """List of (key, value). Values are untranslated; see LABELS for labels."""
    rows = [
        ("program", "fingerprint-unlock %s" % __version__),
        ("system", "%s, kernel %s" % (os_name(), platform.release())),
        ("desktop", os.environ.get("XDG_CURRENT_DESKTOP", "?")),
    ]
    try:
        rows.append(("sensor", "%s (%s, %d)" % (fp.prop("name"), fp.prop("scan-type"),
                                                 fp.prop("num-enroll-stages"))))
    except Exception as e:  # noqa: BLE001 - reported as text
        rows.append(("sensor", "error: %s" % getattr(e, "message", e)))
    usb = usb_sensors()
    rows.append(("usb", ", ".join("%s %s" % u for u in usb) if usb else "none"))
    rows.append(("libfprint", libfprint_info()))
    rows.append(("fprintd", fprintd_info()))
    rows.append(("helper", daemon_state()))
    return rows


def series_stats(rows=None):
    """Accepted/total per test mode from the attempt log."""
    stats = {"test-genuine": [0, 0], "test-impostor": [0, 0]}
    for _t, source, result, _d in rows if rows is not None else settings.read_attempts(2000):
        if source in stats and result in ("verify-match", "verify-no-match"):
            stats[source][0] += result == "verify-match"
            stats[source][1] += 1
    return stats


def _redact(text):
    try:
        entry = pwd.getpwuid(os.getuid())
        user, home, gecos = entry.pw_name, entry.pw_dir, entry.pw_gecos.split(",")[0]
    except KeyError:
        user, home, gecos = os.environ.get("USER", ""), os.path.expanduser("~"), ""
    host = platform.node()
    replacements = [(home, "/home/<user>"), (_read("/etc/machine-id"), "<machine-id>")]
    if gecos.strip():
        replacements.append((gecos.strip(), "<name>"))
    for secret in sorted({host, host.split(".")[0]}, key=len, reverse=True):
        if len(secret) > 1:
            replacements.append((secret, "<host>"))
    if len(user) > 1:
        replacements.append((user, "<user>"))
    for secret, placeholder in replacements:
        if secret:
            text = re.sub(r"(?<![\w.-])%s(?![\w-])" % re.escape(secret), placeholder, text)
    return text


def report(fp):
    """Markdown report in English."""
    labels = {"program": "Program", "system": "System", "desktop": "Desktop",
              "sensor": "Sensor (name, scan type, enroll stages)", "usb": "USB sensors",
              "libfprint": "libfprint", "fprintd": "fprintd", "helper": "Lock screen helper"}
    lines = ["# fingerprint-unlock diagnostics report", "",
             "Created: %s" % time.strftime("%Y-%m-%d %H:%M"), "", "## System", ""]
    lines += ["- **%s**: %s" % (labels[k], v) for k, v in system_info(fp)]
    lines += ["", "## Test series (from the attempt log)", ""]
    any_run = False
    for mode, title in (("test-genuine", "Enrolled finger recognized"),
                        ("test-impostor", "Other finger wrongly recognized")):
        ok, total = series_stats()[mode]
        if total:
            any_run = True
            lines.append("- %s: %d/%d (%.0f%%)" % (title, ok, total, 100.0 * ok / total))
    if not any_run:
        lines.append("- (none run)")
    lines += ["", "## Recent attempts", "", "```"]
    lines += ["\t".join(r) for r in settings.read_attempts(100)] or ["(none)"]
    _code, helper_log = _run(["journalctl", "--user", "-u", "fingerprint-unlock-daemon",
                              "-n", "150", "--no-pager", "-o", "short-iso"])
    _code, fprintd_log = _run(["journalctl", "-u", "fprintd", "-n", "150", "--no-pager",
                               "-o", "short-iso"])
    lines += ["```", "", "## Lock screen helper log", "", "```", helper_log, "```", "",
              "## fprintd log", "", "```",
              fprintd_log or "(not readable: add the user to the 'adm' group to include it)",
              "```", ""]
    return _redact("\n".join(lines))
