"""
Fingerprint indicator for cinnamon-screensaver's unlock dialog.

Loaded inside cinnamon-screensaver (see data/screensaver-hook). It adds an
animated fingerprint and "Fingerprint or password" above the password field,
driven by the state the lock screen helper publishes on the session bus
(io.github.FingerprintUnlock): listening, scanning, match, no-match, retry.

Everything here is best effort: if cinnamon-screensaver changes and the
dialog cannot be extended, the lock screen works as before.
"""

import importlib.abc
import importlib.util
import math
import sys
import time

BUS_NAME = "io.github.FingerprintUnlock"
BUS_PATH = "/io/github/FingerprintUnlock"
TARGET_MODULE = "unlock"


def _log(*args):
    print("fingerprint-unlock indicator:", *args, file=sys.stderr, flush=True)


def _make_indicator_class():
    from gi.repository import Gio, GLib, Gtk  # noqa: E402 (imported in the screensaver)

    from . import i18n, settings
    i18n.init(settings.Settings().get("general", "language"))
    _ = i18n._

    texts = {
        "listening": _("Fingerprint or password"),
        "scanning": _("Reading your fingerprint…"),
        "match": _("Recognized"),
        "no-match": _("Not recognized, try again"),
        "retry": _("Could not read that, please try again"),
        "locked-out": _("Too many attempts, use your password"),
    }

    class Indicator(Gtk.Box):
        SIZE = 76
        RINGS = 7

        def __init__(self):
            super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                             halign=Gtk.Align.CENTER)
            self.state = "off"
            self.shown_state = "off"
            self.state_since = time.monotonic()
            self.hold_until = 0.0
            self.tick_id = 0
            self.match_time = 0.45   # seconds for the "recognized" animation

            self.area = Gtk.DrawingArea()
            self.area.set_size_request(self.SIZE, self.SIZE)
            self.area.set_halign(Gtk.Align.CENTER)
            self.area.connect("draw", self.on_draw)
            self.label = Gtk.Label(label="")
            self.label.get_style_context().add_class("fingerprint-unlock-label")
            self.pack_start(self.area, False, False, 0)
            self.pack_start(self.label, False, False, 0)
            self.set_no_show_all(True)
            self.area.show()
            self.label.show()

            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
            self.bus.signal_subscribe(None, BUS_NAME, "StateChanged", BUS_PATH, None,
                                      Gio.DBusSignalFlags.NONE, self.on_state_signal)
            self.watch = Gio.bus_watch_name_on_connection(
                self.bus, BUS_NAME, Gio.BusNameWatcherFlags.NONE,
                self.on_appeared, self.on_vanished)
            self.owner = None

        # -- state from the helper -----------------------------------------

        def on_appeared(self, _conn, _name, owner):
            self.owner = owner

            def got(bus, res):
                try:
                    self.set_state(bus.call_finish(res).unpack()[0])
                except GLib.Error:
                    pass

            self.bus.call(BUS_NAME, BUS_PATH, BUS_NAME, "GetState", None,
                          GLib.VariantType("(s)"), Gio.DBusCallFlags.NONE, 2000, None, got)

        def on_vanished(self, _conn, _name):
            self.owner = None
            self.set_state("off")

        def on_state_signal(self, _conn, sender, _path, _iface, _signal, params):
            if sender == self.owner and params.get_type_string() == "(s)":
                self.set_state(params.unpack()[0])

        def set_state(self, state):
            self.state = state
            now = time.monotonic()
            # Keep short-lived results on screen long enough to be seen.
            if now < self.hold_until and state in ("listening", "scanning"):
                GLib.timeout_add(int((self.hold_until - now) * 1000) + 10, self.apply_pending)
                return
            self.apply(state)

        def apply_pending(self):
            if time.monotonic() >= self.hold_until:
                self.apply(self.state)
            return False

        def apply(self, state):
            if state != self.shown_state:
                if state == "match":
                    # Finish the animation within the pause before unlocking.
                    delay = settings.result_delay_ms() / 1000.0
                    self.match_time = max(0.2, min(0.45, delay or 0.2))
                self.shown_state = state
                self.state_since = time.monotonic()
                if state in ("no-match", "retry"):
                    self.hold_until = self.state_since + 1.3
            self.set_visible(state != "off")
            self.label.set_text(texts.get(state, ""))
            self.start_ticking()

        # -- drawing ----------------------------------------------------------

        def start_ticking(self):
            if not self.tick_id and self.get_visible():
                self.tick_id = self.area.add_tick_callback(self.on_tick)

        def on_tick(self, _widget, _clock):
            self.area.queue_draw()
            if not self.get_visible():
                self.tick_id = 0
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        def on_draw(self, widget, cr):
            w, h = widget.get_allocated_width(), widget.get_allocated_height()
            t = time.monotonic() - self.state_since
            state = self.shown_state
            fg = widget.get_style_context().get_color(widget.get_state_flags())
            base = (fg.red, fg.green, fg.blue)
            blue, green, red = (0.45, 0.72, 1.0), (0.30, 0.85, 0.45), (0.98, 0.38, 0.32)

            dx = 0.0
            if state in ("no-match", "retry") and t < 0.45:
                dx = 7 * math.sin(t * 45) * math.exp(-t * 7)
            cx, cy = w / 2 + dx, h / 2
            step = (min(w, h) / 2 - 4) / self.RINGS
            cr.set_line_cap(1)
            cr.set_line_width(max(2.0, step * 0.42))
            for i in range(self.RINGS):
                pos = (i + 0.5) / self.RINGS
                if state == "scanning":
                    wave = (t / 0.9) % 1.0
                    glow = max(0.0, 1.0 - abs(pos - wave) * 4)
                    color, alpha = blue, 0.35 + 0.65 * glow
                elif state == "match":
                    filled = pos <= min(1.0, t / (self.match_time * 0.6))
                    color, alpha = (green, 1.0) if filled else (base, 0.3)
                elif state in ("no-match", "retry"):
                    color, alpha = red, 0.9
                elif state == "locked-out":
                    color, alpha = base, 0.2
                else:   # listening: slow breathing
                    color = base
                    alpha = 0.35 + 0.2 * (0.5 + 0.5 * math.sin(t * 2 * math.pi / 2.6))
                cr.set_source_rgba(color[0], color[1], color[2], alpha)
                r = step * (i + 1)
                start = (0.35 if i % 2 else 0.9) * math.pi
                cr.new_path()
                cr.save()
                cr.translate(cx, cy)
                cr.scale(0.8, 1.0)
                cr.arc(0, 0, r, start + 0.3, start + 2 * math.pi - 0.3)
                cr.restore()
                cr.stroke()
            check_start = self.match_time * 0.5
            if state == "match" and t > check_start:
                # Draw the check mark in over the rest of the animation.
                p = min(1.0, (t - check_start) / (self.match_time - check_start))
                s = min(w, h) / 76.0
                pts = [(cx - 16 * s, cy + 1 * s), (cx - 4 * s, cy + 13 * s), (cx + 18 * s, cy - 12 * s)]
                cr.set_source_rgba(1, 1, 1, 1)
                cr.set_line_width(6 * s)
                cr.new_path()
                cr.move_to(*pts[0])
                first = min(1.0, p * 2)
                cr.line_to(pts[0][0] + (pts[1][0] - pts[0][0]) * first,
                           pts[0][1] + (pts[1][1] - pts[0][1]) * first)
                if p > 0.5:
                    second = (p - 0.5) * 2
                    cr.line_to(pts[1][0] + (pts[2][0] - pts[1][0]) * second,
                               pts[1][1] + (pts[2][1] - pts[1][1]) * second)
                cr.stroke()
            return False

    return Indicator


def _extend_dialog(module):
    """Wrap UnlockDialog.__init__ to add the indicator above the password field."""
    dialog_cls = getattr(module, "UnlockDialog", None)
    if dialog_cls is None or getattr(dialog_cls, "_fingerprint_unlock", False):
        return
    original_init = dialog_cls.__init__

    def __init__(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        try:
            indicator = _make_indicator_class()()
            box, entry_box = self.box, self.entry_box
            box.pack_start(indicator, False, False, 4)
            box.reorder_child(indicator, box.get_children().index(entry_box))
            self.fingerprint_indicator = indicator
        except Exception as e:  # noqa: BLE001 - never break the lock screen
            _log("could not add the indicator:", e)

    dialog_cls.__init__ = __init__
    dialog_cls._fingerprint_unlock = True


class _Finder(importlib.abc.MetaPathFinder):
    """Extend the unlock module right after cinnamon-screensaver imports it."""

    def find_spec(self, fullname, path, target=None):
        if fullname != TARGET_MODULE:
            return None
        sys.meta_path.remove(self)
        spec = importlib.util.find_spec(fullname)
        if spec is None or spec.loader is None:
            return None
        loader = spec.loader
        original_exec = loader.exec_module

        def exec_module(module):
            original_exec(module)
            try:
                _extend_dialog(module)
            except Exception as e:  # noqa: BLE001
                _log("could not extend the unlock dialog:", e)

        loader.exec_module = exec_module
        return spec


def install():
    if TARGET_MODULE in sys.modules:
        _extend_dialog(sys.modules[TARGET_MODULE])
    else:
        sys.meta_path.insert(0, _Finder())
