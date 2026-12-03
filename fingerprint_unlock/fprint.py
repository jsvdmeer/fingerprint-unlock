"""Thin wrapper around the fprintd D-Bus API (net.reactivated.Fprint)."""

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

NAME = "net.reactivated.Fprint"
MANAGER_PATH = "/net/reactivated/Fprint/Manager"
DEVICE = NAME + ".Device"


class Fprint:
    """fprintd client. Signals are only accepted from the current owner of
    the fprintd bus name and for the device in use."""

    def __init__(self, on_owner_changed=None):
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        self.path = None
        self.owner = None
        self.handlers = {}
        self.on_owner_changed = on_owner_changed
        self.bus.signal_subscribe(NAME, DEVICE, None, None, None,
                                  Gio.DBusSignalFlags.NONE, self._on_signal)
        self.bus.signal_subscribe(NAME, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                                  None, DEVICE, Gio.DBusSignalFlags.NONE, self._on_props)
        # fprintd is started on demand and exits when idle; follow its owner.
        self.watch = Gio.bus_watch_name_on_connection(
            self.bus, NAME, Gio.BusNameWatcherFlags.NONE,
            self._on_appeared, self._on_vanished)

    def _on_appeared(self, _conn, _name, owner):
        changed = self.owner is not None and self.owner != owner
        self.owner = owner
        if changed:
            self.path = None
            if self.on_owner_changed:
                self.on_owner_changed()

    def _on_vanished(self, _conn, _name):
        had_owner = self.owner is not None
        self.owner = None
        self.path = None
        if had_owner and self.on_owner_changed:
            self.on_owner_changed()

    def device(self):
        if self.path is None:
            res = self.bus.call_sync(NAME, MANAGER_PATH, NAME + ".Manager",
                                     "GetDefaultDevice", None, GLib.VariantType("(o)"),
                                     Gio.DBusCallFlags.NONE, 5000, None)
            self.path = res.unpack()[0]
        return self.path

    def forget_device(self):
        """Look the device up again next time (fprintd may have restarted)."""
        self.path = None

    def prop(self, name):
        res = self.bus.call_sync(NAME, self.device(), "org.freedesktop.DBus.Properties",
                                 "Get", GLib.Variant("(ss)", (DEVICE, name)),
                                 GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 5000, None)
        return res.unpack()[0]

    def enrolled_fingers(self, username=""):
        try:
            res = self.bus.call_sync(NAME, self.device(), DEVICE, "ListEnrolledFingers",
                                     GLib.Variant("(s)", (username,)),
                                     GLib.VariantType("(as)"), Gio.DBusCallFlags.NONE,
                                     5000, None)
            return list(res.unpack()[0])
        except GLib.Error as e:
            if "NoEnrolledPrints" in e.message:
                return []
            raise

    def call_sync(self, method, args=None, timeout=30000):
        res = self.bus.call_sync(NAME, self.device(), DEVICE, method, args, None,
                                 Gio.DBusCallFlags.NONE, timeout, None)
        return res.unpack() if res is not None else None

    def call(self, method, args=None, done=None, timeout=60000):
        """Asynchronous call; done(value, error) always runs in the main loop,
        also when the device cannot be found."""
        def finish(bus, result):
            try:
                value = bus.call_finish(result)
                value = value.unpack() if value is not None else None
                error = None
            except GLib.Error as e:
                value, error = None, e
            if done:
                done(value, error)

        try:
            path = self.device()
        except GLib.Error as e:
            if done:
                GLib.idle_add(lambda: done(None, e) and False)
            return
        self.bus.call(NAME, path, DEVICE, method, args, None,
                      Gio.DBusCallFlags.NONE, timeout, None, finish)

    def on(self, signal, handler):
        """handler(*args) for VerifyStatus / EnrollStatus of our device."""
        self.handlers[signal] = handler

    def _on_props(self, _conn, sender, path, _iface, _signal, params):
        """Calls handler "FingerPresent"(bool) when the device reports it."""
        if sender != self.owner or path != self.path or "FingerPresent" not in self.handlers:
            return
        if params.get_type_string() != "(sa{sv}as)":
            return
        _name, changed, _invalidated = params.unpack()
        if "finger-present" in changed:
            self.handlers["FingerPresent"](bool(changed["finger-present"]))

    def _on_signal(self, _conn, sender, path, _iface, signal, params):
        if sender != self.owner or path != self.path or signal not in self.handlers:
            return
        if signal in ("VerifyStatus", "EnrollStatus") and params.get_type_string() != "(sb)":
            return
        self.handlers[signal](*params.unpack())
