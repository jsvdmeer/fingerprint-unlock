"""Thin wrapper around the fprintd D-Bus API (net.reactivated.Fprint)."""

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

NAME = "net.reactivated.Fprint"
MANAGER_PATH = "/net/reactivated/Fprint/Manager"
DEVICE = NAME + ".Device"

FINGERS = [
    "right-index-finger", "right-thumb", "right-middle-finger", "right-ring-finger",
    "right-little-finger", "left-index-finger", "left-thumb", "left-middle-finger",
    "left-ring-finger", "left-little-finger",
]


class Fprint:
    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        self.path = None
        self.handlers = {}
        self.bus.signal_subscribe(NAME, DEVICE, None, None, None,
                                  Gio.DBusSignalFlags.NONE, self._on_signal)

    def device(self):
        if self.path is None:
            res = self.bus.call_sync(NAME, MANAGER_PATH, NAME + ".Manager",
                                     "GetDefaultDevice", None, GLib.VariantType("(o)"),
                                     Gio.DBusCallFlags.NONE, 5000, None)
            self.path = res.unpack()[0]
        return self.path

    def forget_device(self):
        """fprintd may restart; look the device up again next time."""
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
        """Asynchronous call; done(value, error) runs in the main loop."""
        def finish(bus, result):
            try:
                value = bus.call_finish(result)
                if done:
                    done(value.unpack() if value is not None else None, None)
            except GLib.Error as e:
                if done:
                    done(None, e)

        self.bus.call(NAME, self.device(), DEVICE, method, args, None,
                      Gio.DBusCallFlags.NONE, timeout, None, finish)

    def on(self, signal, handler):
        """handler(*args) for VerifyStatus / EnrollStatus of our device."""
        self.handlers[signal] = handler

    def _on_signal(self, _conn, _sender, path, _iface, signal, params):
        if path == self.path and signal in self.handlers:
            self.handlers[signal](*params.unpack())
