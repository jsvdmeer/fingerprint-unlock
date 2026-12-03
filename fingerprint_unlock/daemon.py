"""
fingerprint-unlock-daemon: unlock the screen locker with a fingerprint.

Runs as a systemd user service for every user. While (and only while) this
user's graphical session is active *and* its screen locker reports that it is
locked, it keeps fprintd verifying. On a match it asks logind to unlock the
session, which cinnamon-screensaver, mate-screensaver and xfce4-screensaver
honour.

GNOME and KDE are left alone: their lock screens use the fingerprint
themselves, and claiming the sensor here would get in their way.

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

# Screen lockers announcing their state with ActiveChanged(b): bus name and
# object path. Only signals from the current owner of the name count.
SCREENSAVERS = {
    "org.cinnamon.ScreenSaver": "/org/cinnamon/ScreenSaver",
    "org.mate.ScreenSaver": "/org/mate/ScreenSaver",
    "org.xfce.ScreenSaver": "/org/xfce/ScreenSaver",
}

# Session bus interface for the lock screen indicator.
BUS_NAME = "io.github.FingerprintUnlock"
BUS_PATH = "/io/github/FingerprintUnlock"
INTROSPECTION = """
<node>
  <interface name="io.github.FingerprintUnlock">
    <method name="GetState"><arg type="s" name="state" direction="out"/></method>
    <signal name="StateChanged"><arg type="s" name="state"/></signal>
  </interface>
</node>
"""
# States: off, listening, scanning (finger on the sensor), match, no-match, retry,
# locked-out (too many failed attempts: password only until the next lock).

RETRY_MIN_MS = 2000
RETRY_MAX_MS = 30000
RESTART_MS = 300
IN_USE_RETRY_MS = 1000
AFTER_UNLOCK_MS = 2000
MAX_FAILED = 5              # non-matching touches per lock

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
        self.fp = fprint.Fprint(on_owner_changed=self.on_fprintd_restarted)
        self.fp.on("VerifyStatus", self.on_verify_status)
        self.fp.on("FingerPresent", self.on_finger_present)
        self.settings = settings.Settings()
        self.state = "off"
        self.unlocking = False
        node = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION)
        self.session_bus.register_object(BUS_PATH, node.interfaces[0], self.on_method_call,
                                         None, None)
        Gio.bus_own_name_on_connection(self.session_bus, BUS_NAME,
                                       Gio.BusNameOwnerFlags.NONE, None, None)

        self.saver_owner = {}       # screensaver name -> unique bus name
        self.saver_locked = {}      # screensaver name -> bool
        self.active = False         # our session is in the foreground
        self.sleeping = False
        self.session = None         # logind session object path
        self.claimed = False
        self.verifying = False
        self.retry_id = 0
        self.retry_ms = RETRY_MIN_MS
        self.last_error = None
        self.locked_hint = None     # last LockedHint sent to logind
        self.stale_status = False   # VerifyStatus may still be another client's
        self.failed = 0             # non-matching touches since the screen locked

        for name, path in SCREENSAVERS.items():
            self.session_bus.signal_subscribe(None, name, "ActiveChanged", path, None,
                                              Gio.DBusSignalFlags.NONE, self.on_saver_changed)
            Gio.bus_watch_name_on_connection(
                self.session_bus, name, Gio.BusNameWatcherFlags.NONE,
                self.on_saver_appeared, self.on_saver_vanished)
        self.system.signal_subscribe(LOGIN, PROPS, "PropertiesChanged", None,
                                     LOGIN + ".Session", Gio.DBusSignalFlags.NONE,
                                     self.on_session_props)
        self.system.signal_subscribe(LOGIN, PROPS, "PropertiesChanged", None,
                                     LOGIN + ".User", Gio.DBusSignalFlags.NONE,
                                     lambda *a: self.find_session())
        self.system.signal_subscribe(LOGIN, LOGIN + ".Manager", "PrepareForSleep", LOGIN_PATH,
                                     None, Gio.DBusSignalFlags.NONE, self.on_prepare_for_sleep)

        # The app writes the settings file; follow its changes.
        config_dir = os.path.dirname(settings.config_path())
        os.makedirs(config_dir, mode=0o700, exist_ok=True)
        self.monitor = Gio.File.new_for_path(config_dir).monitor_directory(
            Gio.FileMonitorFlags.NONE, None)
        self.monitor.connect("changed", self.on_settings_changed)

        self.on_settings_changed()
        self.find_session()

    # -- indicator --------------------------------------------------------

    def on_method_call(self, _conn, _sender, _path, _iface, method, _params, invocation):
        if method == "GetState":
            invocation.return_value(GLib.Variant("(s)", (self.state,)))
        else:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)

    def set_state(self, state):
        if state == self.state:
            return
        dbg("state:", state)
        self.state = state
        self.session_bus.emit_signal(None, BUS_PATH, BUS_NAME, "StateChanged",
                                     GLib.Variant("(s)", (state,)))

    def wake_locker(self):
        """Show the unlock dialog, so the indicator can be seen."""
        for name, owner in self.saver_owner.items():
            if self.saver_locked.get(name):
                self.session_bus.call(owner, SCREENSAVERS[name], name, "SimulateUserActivity",
                                      None, None, Gio.DBusCallFlags.NONE, 2000, None, None)

    def on_finger_present(self, present):
        if not self.verifying:
            return
        if present:
            self.wake_locker()
            self.set_state("scanning")
        elif self.state == "scanning":
            self.set_state("listening")

    # -- state ------------------------------------------------------------

    def locked(self):
        return any(self.saver_locked.get(name) for name in self.saver_owner)

    def wanted(self):
        return (self.settings.get_bool("lockscreen", "enabled") and self.active
                and not self.sleeping and self.locked() and self.failed < MAX_FAILED)

    def sync_locked_hint(self):
        """Publish the lock state as logind's LockedHint (cinnamon-screensaver
        does not); the PAM module releases the sensor while it is set."""
        locked = self.locked()
        if not self.session or locked == self.locked_hint:
            return
        try:
            self.system.call_sync(LOGIN, self.session, LOGIN + ".Session", "SetLockedHint",
                                  GLib.Variant("(b)", (locked,)), None,
                                  Gio.DBusCallFlags.NONE, 5000, None)
            self.locked_hint = locked
            dbg("LockedHint:", locked)
        except GLib.Error as e:
            dbg("SetLockedHint failed:", e.message)

    def update(self):
        if not self.locked():
            self.failed = 0
        # Set LockedHint before claiming, clear it after releasing.
        if self.locked():
            self.sync_locked_hint()
        self.update_listening()
        if not self.locked():
            self.sync_locked_hint()

    def update_listening(self):
        if self.unlocking:
            return
        want = self.wanted()
        dbg("update: enabled=%s active=%s sleeping=%s locked=%s -> listen=%s" % (
            self.settings.get_bool("lockscreen", "enabled"), self.active, self.sleeping,
            self.locked(), want))
        if want:
            if not self.verifying and not self.retry_id:
                self.start()
        else:
            self.stop()

    def on_settings_changed(self, *_args):
        global _settings_debug
        self.settings.load()
        _settings_debug = self.settings.get_bool("diagnostics", "debug")
        self.update()

    # -- logind -----------------------------------------------------------

    def get_prop(self, path, iface, name):
        res = self.system.call_sync(LOGIN, path, PROPS, "Get", GLib.Variant("(ss)", (iface, name)),
                                    GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 5000, None)
        return res.unpack()[0]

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
            dbg("session:", path)
            self.session = path
            self.locked_hint = None
        try:
            self.active = bool(path) and bool(self.get_prop(path, LOGIN + ".Session", "Active"))
        except GLib.Error as e:
            dbg("session state:", e.message)
            self.active = False
        self.update()
        return False

    def on_session_props(self, _conn, _sender, path, _iface, _signal, params):
        if path != self.session or params.get_type_string() != "(sa{sv}as)":
            return
        _iface_name, changed, _invalidated = params.unpack()
        if "Active" in changed:
            self.active = bool(changed["Active"])
            self.update()

    def on_prepare_for_sleep(self, _conn, _sender, _path, _iface, _signal, params):
        if params.get_type_string() != "(b)":
            return
        self.sleeping = params.unpack()[0]
        log("suspending" if self.sleeping else "resumed")
        if self.sleeping:
            self.stop()
        else:
            # The sensor is re-enumerated after resume; give it a moment.
            self.retry_ms = RETRY_MIN_MS
            self.schedule(RETRY_MIN_MS)

    def unlock(self):
        self.unlocking = False
        try:
            self.system.call_sync(LOGIN, self.session, LOGIN + ".Session", "Unlock", None, None,
                                  Gio.DBusCallFlags.NONE, 5000, None)
            log("unlocked with fingerprint")
            settings.log_attempt("lockscreen", "unlock")
        except GLib.Error as e:
            log("unlock failed:", e.message)
        # If the locker ignored the request, keep listening.
        self.schedule(AFTER_UNLOCK_MS)
        return False

    # -- screen lockers ---------------------------------------------------

    def on_saver_appeared(self, _conn, name, owner):
        self.saver_owner[name] = owner
        try:
            res = self.session_bus.call_sync(name, SCREENSAVERS[name], name, "GetActive", None,
                                             GLib.VariantType("(b)"),
                                             Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
            self.saver_locked[name] = bool(res.unpack()[0])
        except GLib.Error:
            self.saver_locked[name] = False
        dbg("%s present, locked=%s" % (name, self.saver_locked[name]))
        self.update()

    def on_saver_vanished(self, _conn, name):
        if name in self.saver_owner:
            dbg("%s gone" % name)
        self.saver_owner.pop(name, None)
        self.saver_locked.pop(name, None)
        self.update()

    def on_saver_changed(self, _conn, sender, _path, iface, _signal, params):
        if self.saver_owner.get(iface) != sender or params.get_type_string() != "(b)":
            return
        self.saver_locked[iface] = params.unpack()[0]
        log("screen %s (%s)" % ("locked" if self.saver_locked[iface] else "unlocked", iface))
        self.update()

    # -- fprintd ----------------------------------------------------------

    def schedule(self, ms):
        self.cancel_retry()
        self.retry_id = GLib.timeout_add(ms, self.on_retry)

    def on_retry(self):
        self.retry_id = 0
        self.start()
        return False

    def cancel_retry(self):
        if self.retry_id:
            GLib.source_remove(self.retry_id)
            self.retry_id = 0

    def start(self):
        self.cancel_retry()
        if self.verifying or not self.wanted():
            return
        try:
            if not self.fp.enrolled_fingers():
                dbg("no enrolled fingers; not listening")
                return
            if not self.claimed:
                self.fp.call_sync("Claim", GLib.Variant("(s)", ("",)))
                self.claimed = True
                # fprintd broadcasts VerifyStatus: ignore results of the previous
                # owner's verify, already queued before our Claim reply.
                self.stale_status = True
                GLib.idle_add(self.clear_stale_status, priority=GLib.PRIORITY_LOW)
            self.fp.call_sync("VerifyStart", GLib.Variant("(s)", ("any",)))
            self.verifying = True
            self.set_state("listening")
            log("sensor listening")
        except GLib.Error as e:
            if e.message != self.last_error:
                log("sensor not available:", e.message)
                self.last_error = e.message
            self.release()
            if Gio.DBusError.get_remote_error(e) == "net.reactivated.Fprint.Error.AlreadyInUse":
                # A password prompt holds the sensor; it lets go on LockedHint.
                self.schedule(IN_USE_RETRY_MS)
                return
            self.schedule(self.retry_ms)
            self.retry_ms = min(self.retry_ms * 2, RETRY_MAX_MS)

    def clear_stale_status(self):
        self.stale_status = False
        return False

    def stop(self):
        self.cancel_retry()
        self.release()
        self.retry_ms = RETRY_MIN_MS
        self.last_error = None
        if self.unlocking:
            return
        self.set_state("locked-out" if self.locked() and self.failed >= MAX_FAILED else "off")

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

    def on_fprintd_restarted(self):
        """fprintd went away or restarted: our claim is gone."""
        if self.claimed or self.verifying:
            log("fprintd restarted")
        self.claimed = False
        self.verifying = False
        if self.wanted():
            self.schedule(RETRY_MIN_MS)

    def on_verify_status(self, result, done):
        if not self.verifying or self.stale_status:
            return
        dbg("verify:", result, "done" if done else "")
        if result == "verify-match":
            # Show "recognized" for a moment (if wanted), then unlock.
            self.unlocking = True
            self.stop()
            self.wake_locker()
            self.set_state("match")
            # The pause is a setting (Settings > Lock screen in the app).
            delay = settings.result_delay_ms(self.settings)
            if delay:
                GLib.timeout_add(delay, self.unlock)
            else:
                self.unlock()
            return
        if result == "verify-no-match":
            self.set_state("no-match")
            self.failed += 1
            if self.failed >= MAX_FAILED:
                log("%d failed attempts: password only until the next lock" % self.failed)
                settings.log_attempt("lockscreen", result)
                self.stop()
                return
        elif not done:
            self.set_state("retry")
        if not done:
            return
        self.verifying = False
        try:
            self.fp.call_sync("VerifyStop", timeout=5000)
        except GLib.Error:
            pass
        if result in ("verify-disconnected", "verify-unknown-error"):
            # Back off while the device keeps failing.
            if result != self.last_error:
                log("sensor error:", result)
                self.last_error = result
            self.release()
            self.schedule(self.retry_ms)
            self.retry_ms = min(self.retry_ms * 2, RETRY_MAX_MS)
        else:
            self.retry_ms = RETRY_MIN_MS
            self.last_error = None
            self.schedule(RESTART_MS)
        settings.log_attempt("lockscreen", result)


def main(argv=None):
    global debug
    parser = argparse.ArgumentParser(description="Unlock the screen locker with a fingerprint.")
    parser.add_argument("--debug", action="store_true", help="verbose logging")
    args = parser.parse_args(argv)
    debug = args.debug or os.environ.get("FINGERPRINT_UNLOCK_DEBUG") == "1"

    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    if "GNOME" in desktop.split(":") or "KDE" in desktop.split(":"):
        log("%s handles fingerprints on its own lock screen; not needed here" % desktop)

    daemon = Daemon()
    loop = GLib.MainLoop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, loop.quit)
    loop.run()
    daemon.stop()
