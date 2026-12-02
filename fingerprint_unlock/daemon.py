"""
fingerprint-unlock-daemon: unlock the screen locker with a fingerprint.

Runs as a systemd user service for every user. While (and only while) this
user's graphical session is active *and* locked, it keeps fprintd verifying.
On a match it asks logind to unlock the session, which the screen lockers of
Cinnamon, MATE, Xfce (light-locker / xfce4-screensaver) and others honour.

The sensor is never claimed for an inactive session, so with several users
(fast user switching) only the user in front of the screen uses it.
"""

import argparse
import os
import signal
import sys

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from . import fprint, settings  # noqa: E402

LOGIN = "org.freedesktop.login1"
LOGIN_PATH = "/org/freedesktop/login1"
PROPS = "org.freedesktop.DBus.Properties"

# Screen lockers announcing lock state with an ActiveChanged(b) signal.
SCREENSAVERS = [
    "org.cinnamon.ScreenSaver",
    "org.mate.ScreenSaver",
    "org.gnome.ScreenSaver",
    "org.freedesktop.ScreenSaver",
    "org.xfce.ScreenSaver",
]

RETRY_S = 3
RESTART_MS = 300

debug = False
_settings_debug = False


def log(*args):
    print(*args, file=sys.stderr, flush=True)


def dbg(*args):
    if debug or _settings_debug:
        log("debug:", *args)


class Daemon:
    def __init__(self):
        self.system = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        self.session_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.fp = fprint.Fprint()
        self.fp.on("VerifyStatus", self.on_verify_status)
        self.settings = settings.Settings()

        self.locked_saver = False   # from a screensaver ActiveChanged signal
        self.locked_hint = False    # from logind LockedHint
        self.active = False         # our session is in the foreground
        self.session = None         # logind session object path
        self.claimed = False
        self.verifying = False
        self.retry_id = 0

        for name in SCREENSAVERS:
            self.session_bus.signal_subscribe(None, name, "ActiveChanged", None, None,
                                              Gio.DBusSignalFlags.NONE, self.on_saver_changed)
        self.system.signal_subscribe(LOGIN, PROPS, "PropertiesChanged", None,
                                     LOGIN + ".Session", Gio.DBusSignalFlags.NONE,
                                     self.on_session_props)
        self.system.signal_subscribe(LOGIN, PROPS, "PropertiesChanged", None,
                                     LOGIN + ".User", Gio.DBusSignalFlags.NONE,
                                     lambda *a: self.find_session())

        # The app writes the settings file; follow its changes (e.g. the switch
        # "unlock the lock screen with your finger").
        config_dir = os.path.dirname(settings.config_path())
        os.makedirs(config_dir, exist_ok=True)
        self.monitor = Gio.File.new_for_path(config_dir).monitor_directory(
            Gio.FileMonitorFlags.NONE, None)
        self.monitor.connect("changed", self.on_settings_changed)

        self.on_settings_changed()
        self.find_session()
        GLib.idle_add(self.query_savers)

    # -- state ------------------------------------------------------------

    def wanted(self):
        return (self.settings.get_bool("lockscreen", "enabled") and self.active
                and (self.locked_saver or self.locked_hint))

    def update(self):
        want = self.wanted()
        dbg("update: enabled=%s active=%s saver=%s hint=%s -> listen=%s" % (
            self.settings.get_bool("lockscreen", "enabled"), self.active,
            self.locked_saver, self.locked_hint, want))
        if want:
            self.start()
        else:
            self.stop()

    def on_settings_changed(self, *_args):
        global _settings_debug
        self.settings.load()
        _settings_debug = self.settings.get_bool("diagnostics", "debug")
        self.update()

    # -- logind -----------------------------------------------------------

    def find_session(self):
        """Our graphical session: the user's 'Display' session in logind."""
        try:
            user = self.system.call_sync(LOGIN, LOGIN_PATH, LOGIN + ".Manager", "GetUser",
                                         GLib.Variant("(u)", (os.getuid(),)),
                                         GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE,
                                         5000, None).unpack()[0]
            display = self.get_prop(user, LOGIN + ".User", "Display")
            path = display[1] if display and display[1] != "/" else None
        except GLib.Error as e:
            dbg("no logind session:", e.message)
            path = None
        if path != self.session:
            self.session = path
            dbg("session:", path)
        self.read_session_state()
        return False

    def get_prop(self, path, iface, name):
        res = self.system.call_sync(LOGIN, path, PROPS, "Get", GLib.Variant("(ss)", (iface, name)),
                                    GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 5000, None)
        return res.unpack()[0]

    def read_session_state(self):
        if not self.session:
            self.active = False
            self.locked_hint = False
        else:
            try:
                self.active = bool(self.get_prop(self.session, LOGIN + ".Session", "Active"))
                self.locked_hint = bool(self.get_prop(self.session, LOGIN + ".Session", "LockedHint"))
            except GLib.Error as e:
                dbg("session state:", e.message)
                self.active = False
        self.update()

    def on_session_props(self, _conn, _sender, path, _iface, _signal, params):
        if path != self.session:
            return
        _iface_name, changed, _invalidated = params.unpack()
        if "Active" in changed or "LockedHint" in changed:
            self.active = bool(changed.get("Active", self.active))
            self.locked_hint = bool(changed.get("LockedHint", self.locked_hint))
            self.update()

    def unlock(self):
        try:
            self.system.call_sync(LOGIN, self.session, LOGIN + ".Session", "Unlock", None, None,
                                  Gio.DBusCallFlags.NONE, 5000, None)
            log("unlocked with fingerprint")
            settings.log_attempt("lockscreen", "unlock")
        except GLib.Error as e:
            log("unlock failed:", e.message)
            self.schedule(RETRY_S * 1000)

    # -- screen lockers ---------------------------------------------------

    def query_savers(self):
        for name in SCREENSAVERS:
            path = "/" + name.replace(".", "/")
            try:
                res = self.session_bus.call_sync(name, path, name, "GetActive", None,
                                                 GLib.VariantType("(b)"),
                                                 Gio.DBusCallFlags.NO_AUTO_START, 1000, None)
                self.locked_saver = res.unpack()[0]
                dbg("%s active=%s" % (name, self.locked_saver))
                break
            except GLib.Error:
                continue
        self.update()
        return False

    def on_saver_changed(self, _conn, _sender, _path, iface, _signal, params):
        self.locked_saver = bool(params.unpack()[0])
        log("screen %s (%s)" % ("locked" if self.locked_saver else "unlocked", iface))
        self.update()

    # -- fprintd ----------------------------------------------------------

    def schedule(self, ms):
        self.cancel_retry()
        self.retry_id = GLib.timeout_add(ms, self.start)

    def cancel_retry(self):
        if self.retry_id:
            GLib.source_remove(self.retry_id)
            self.retry_id = 0

    def start(self):
        self.retry_id = 0
        if self.verifying or not self.wanted():
            return False
        try:
            if not self.fp.enrolled_fingers():
                dbg("no enrolled fingers; not listening")
                return False
            if not self.claimed:
                self.fp.call_sync("Claim", GLib.Variant("(s)", ("",)))
                self.claimed = True
            self.fp.call_sync("VerifyStart", GLib.Variant("(s)", ("any",)))
            self.verifying = True
            log("sensor listening")
        except GLib.Error as e:
            log("sensor not available:", e.message)
            self.release()
            self.schedule(RETRY_S * 1000)
        return False

    def stop(self):
        self.cancel_retry()
        self.release()

    def release(self):
        if self.verifying:
            self.verifying = False
            try:
                self.fp.call_sync("VerifyStop", timeout=5000)
            except GLib.Error:
                pass
        if self.claimed:
            self.claimed = False
            try:
                self.fp.call_sync("Release", timeout=5000)
            except GLib.Error:
                pass
            dbg("sensor released")
        self.fp.forget_device()

    def on_verify_status(self, result, done):
        if not self.verifying:
            return
        dbg("verify:", result, "done" if done else "")
        if result == "verify-match":
            self.stop()
            self.unlock()
            return
        if not done:
            return
        settings.log_attempt("lockscreen", result)
        self.verifying = False
        try:
            self.fp.call_sync("VerifyStop", timeout=5000)
        except GLib.Error:
            pass
        if result in ("verify-disconnected", "verify-unknown-error"):
            self.release()
            self.schedule(RETRY_S * 1000)
        else:
            self.schedule(RESTART_MS)


def main(argv=None):
    global debug
    parser = argparse.ArgumentParser(description="Unlock the screen locker with a fingerprint.")
    parser.add_argument("--debug", action="store_true", help="verbose logging")
    args = parser.parse_args(argv)
    debug = args.debug or os.environ.get("FINGERPRINT_UNLOCK_DEBUG") == "1"

    daemon = Daemon()
    loop = GLib.MainLoop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, loop.quit)
    loop.run()
    daemon.stop()
