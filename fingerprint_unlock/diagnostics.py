"""System information and a shareable diagnostics report.

The report is meant to be attached to a bug report or a request to support a
new sensor. Host and user names are replaced before it is written.
"""

import ctypes.util
import getpass
import glob
import os
import platform
import subprocess
import time

from . import __version__, settings
from .i18n import N_, _

# USB vendors that (almost) only make fingerprint sensors.
FP_VENDORS = {
    "27c6": "Goodix", "138a": "Validity/Synaptics", "10a5": "FPC", "1c7a": "LighTuning/EgisTec",
    "2808": "Focaltech", "147e": "Upek", "08ff": "AuthenTec", "298d": "Next Biometrics",
    "05ba": "DigitalPersona", "1491": "Futronic",
}


def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def _run(cmd, timeout=10):
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (res.stdout or res.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return "(%s)" % e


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
    out = _run(["dpkg-query", "-S", path])
    if ":" not in out or "no path found" in out:
        return None
    pkg = out.split(":")[0]
    ver = _run(["dpkg-query", "-W", "-f=${Version}", pkg])
    return "%s %s" % (pkg, ver)


def libfprint_info():
    name = ctypes.util.find_library("fprint-2")
    if not name:
        return _("not found")
    for d in ("/usr/lib/x86_64-linux-gnu", "/usr/lib/aarch64-linux-gnu", "/usr/lib", "/usr/local/lib"):
        path = os.path.join(d, name)
        if os.path.exists(path):
            real = os.path.realpath(path)
            return _package_of(real) or "%s (%s)" % (os.path.basename(real), _("not from a package"))
    return name


def fprintd_info():
    return _package_of("/usr/lib/fprintd") or _package_of("/usr/libexec/fprintd") or \
        _("not from a package")


def os_name():
    for line in _read("/etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip('"')
    return platform.system()


def daemon_state():
    return _run(["systemctl", "--user", "is-active", "fingerprint-unlock-daemon.service"])


def system_info(fp):
    """List of (label, value); labels are already translated."""
    rows = [
        (_("Program"), "fingerprint-unlock %s" % __version__),
        (_("System"), "%s, kernel %s" % (os_name(), platform.release())),
        (_("Desktop"), os.environ.get("XDG_CURRENT_DESKTOP", "?")),
    ]
    try:
        rows.append((_("Sensor"), "%s (%s, %d %s)" % (
            fp.prop("name"), fp.prop("scan-type"), fp.prop("num-enroll-stages"),
            _("touches per enrollment"))))
    except Exception as e:  # noqa: BLE001 - shown to the user as text
        rows.append((_("Sensor"), _("not reachable: %s") % getattr(e, "message", e)))
    usb = usb_sensors()
    rows.append((_("USB sensors"), ", ".join("%s %s" % u for u in usb) if usb else _("none found")))
    rows.append(("libfprint", libfprint_info()))
    rows.append(("fprintd", fprintd_info()))
    rows.append((_("Lock screen helper"), daemon_state()))
    return rows


def _redact(text):
    for secret, placeholder in ((platform.node(), "<host>"), (getpass.getuser(), "<user>")):
        if secret and len(secret) > 1:
            text = text.replace(secret, placeholder)
    return text


def report(fp, stats):
    """Markdown report. @stats: dict mode -> (accepted, total)."""
    lines = ["# fingerprint-unlock diagnostics report", "",
             "Created: %s" % time.strftime("%Y-%m-%d %H:%M"), "", "## System", ""]
    lines += ["- **%s**: %s" % row for row in system_info(fp)]
    lines += ["", "## Test series", ""]
    for mode, (ok, total) in stats.items():
        if total:
            lines.append("- %s: %d/%d accepted (%.0f%%)" % (mode, ok, total, 100.0 * ok / total))
    if not any(total for _ok, total in stats.values()):
        lines.append("- (none run)")
    lines += ["", "## Recent attempts", "", "```"]
    lines += ["\t".join(r) for r in settings.read_attempts(100)] or ["(none)"]
    lines += ["```", "", "## Lock screen helper log", "", "```",
              _run(["journalctl", "--user", "-u", "fingerprint-unlock-daemon", "-n", "150",
                    "--no-pager", "-o", "short-iso"]),
              "```", "", "## fprintd log", "", "```",
              _run(["journalctl", "-u", "fprintd", "-n", "150", "--no-pager", "-o", "short-iso"]),
              "```", ""]
    return _redact("\n".join(lines))


# Strings used by the report modes in the UI.
MODE_GENUINE = N_("Enrolled finger")
MODE_IMPOSTOR = N_("Other finger")
