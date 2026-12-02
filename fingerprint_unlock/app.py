"""fingerprint-unlock: GTK app to enroll, test and manage fingerprints."""

import argparse
import math
import os
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import __version__, diagnostics, i18n, settings  # noqa: E402
from .fprint import Fprint  # noqa: E402
from .i18n import N_, _  # noqa: E402

APP_ID = "io.github.fingerprint_unlock"
DAEMON = "fingerprint-unlock-daemon.service"

FINGER_NAMES = {
    "right-index-finger": N_("Right index finger"),
    "right-thumb": N_("Right thumb"),
    "right-middle-finger": N_("Right middle finger"),
    "right-ring-finger": N_("Right ring finger"),
    "right-little-finger": N_("Right little finger"),
    "left-index-finger": N_("Left index finger"),
    "left-thumb": N_("Left thumb"),
    "left-middle-finger": N_("Left middle finger"),
    "left-ring-finger": N_("Left ring finger"),
    "left-little-finger": N_("Left little finger"),
}

# Where to put the finger at each enroll stage, so the whole finger is covered.
PLACES = [
    N_("Place your finger in the middle"), N_("Place your finger a bit higher"),
    N_("Place your finger a bit lower"), N_("Place the left side of your finger"),
    N_("Place the right side of your finger"), N_("Place the tip of your finger"),
    N_("Place your finger turned a bit to the left"),
    N_("Place your finger turned a bit to the right"),
    N_("Place your finger flat and firmly"), N_("Place the upper part of your fingertip"),
]

ENROLL_MSG = {
    "enroll-stage-passed": N_("Got it. Lift your finger"),
    "enroll-retry-scan": N_("Could not read that, please try again"),
    "enroll-swipe-too-short": N_("Too short, please try again"),
    "enroll-finger-not-centered": N_("Place your finger more in the middle"),
    "enroll-remove-and-retry": N_("Lift your finger and try again"),
    "enroll-duplicate": N_("This finger is already enrolled (as another finger)"),
    "enroll-data-full": N_("No room for more fingerprints"),
    "enroll-disconnected": N_("The sensor was disconnected"),
    "enroll-failed": N_("Enrolling failed"),
    "enroll-unknown-error": N_("Unknown error"),
}
VERIFY_MSG = {
    "verify-retry-scan": N_("Could not read that, please try again"),
    "verify-swipe-too-short": N_("Too short, please try again"),
    "verify-finger-not-centered": N_("Place your finger more in the middle"),
    "verify-remove-and-retry": N_("Lift your finger and try again"),
    "verify-disconnected": N_("The sensor was disconnected"),
    "verify-unknown-error": N_("Unknown error"),
}

CSS = b"""
.fu-title { font-size: 18px; font-weight: bold; }
.fu-big { font-size: 26px; font-weight: bold; }
.fu-good { color: #2e9d57; }
.fu-bad { color: #d0453a; }
.fu-dim { color: alpha(currentColor, 0.6); }
"""


def short_error(e):
    msg = getattr(e, "message", str(e))
    if "AlreadyInUse" in msg or "already claimed" in msg.lower():
        return _("The sensor is in use (for example by sudo or the lock screen)")
    if "PermissionDenied" in msg or "Not Authorized" in msg:
        return _("Not allowed")
    if "NoEnrolledPrints" in msg:
        return _("No finger has been enrolled yet")
    if "NoSuchDevice" in msg:
        return _("No fingerprint sensor found")
    return msg.split(": ", 1)[-1]


class FingerprintArt(Gtk.DrawingArea):
    """Stylised fingerprint that fills up with progress."""

    def __init__(self, size=220):
        super().__init__()
        self.set_size_request(size, size + 30)
        self.progress = 0.0
        self.state = None  # None, "good", "bad"
        self.connect("draw", self.on_draw)

    def set_progress(self, progress, state=None):
        self.progress = max(0.0, min(1.0, progress))
        self.state = state
        self.queue_draw()

    def on_draw(self, widget, cr):
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        cx, cy = w / 2, h / 2 + 10
        fg = widget.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        accent = {"good": (0.18, 0.62, 0.34), "bad": (0.82, 0.27, 0.23)}.get(
            self.state, (0.21, 0.52, 0.89))
        rings = 11
        filled = round(self.progress * rings)
        cr.set_line_cap(1)
        for i in range(rings):
            r = 16 + i * 9.5
            if i < filled:
                cr.set_source_rgb(*accent)
            else:
                cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.18)
            cr.set_line_width(4.5)
            gap = 0.30 - 0.012 * i
            cr.new_path()
            cr.save()
            cr.translate(cx, cy)
            cr.scale(0.82, 1.0)
            cr.arc(0, 0, r, math.pi / 2 + gap, math.pi / 2 - gap + 2 * math.pi)
            cr.restore()
            cr.stroke()
        if self.state in ("good", "bad"):
            cr.set_source_rgb(*accent)
            cr.set_line_width(10)
            cr.new_path()
            if self.state == "good":
                cr.move_to(cx - 34, cy + 2)
                cr.line_to(cx - 8, cy + 28)
                cr.line_to(cx + 40, cy - 26)
            else:
                cr.move_to(cx - 28, cy - 28)
                cr.line_to(cx + 28, cy + 28)
                cr.move_to(cx + 28, cy - 28)
                cr.line_to(cx - 28, cy + 28)
            cr.stroke()


def heading(text, top=0):
    label = Gtk.Label(label=text, xalign=0)
    label.get_style_context().add_class("fu-title")
    label.set_margin_top(top)
    return label


def dim(text, center=False):
    label = Gtk.Label(label=text, xalign=0.5 if center else 0)
    label.set_line_wrap(True)
    if center:
        label.set_justify(Gtk.Justification.CENTER)
    label.get_style_context().add_class("fu-dim")
    return label


class Window(Gtk.ApplicationWindow):
    def __init__(self, app, show_diagnostics):
        super().__init__(application=app, title=_("Fingerprint"))
        self.set_default_size(580, 680)
        self.set_icon_name("auth-fingerprint-symbolic")
        self.settings = settings.Settings()
        self.fp = Fprint()
        self.busy = None          # None, "enroll", "verify"
        self.claimed = False
        self.stage = 0
        self.stages = 0
        self.enrolled = []
        self.tally = [0, 0]       # quick test: recognised, total
        self.series = None        # running test series: [mode, remaining]
        self.series_stats = {diagnostics.MODE_GENUINE: [0, 0], diagnostics.MODE_IMPOSTOR: [0, 0]}

        header = Gtk.HeaderBar(show_close_button=True)
        self.set_titlebar(header)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        header.set_custom_title(Gtk.StackSwitcher(stack=self.stack))

        self.stack.add_titled(self.build_test(), "test", _("Test"))
        self.stack.add_titled(self.build_enroll(), "enroll", _("Enroll"))
        self.stack.add_titled(self.build_manage(), "manage", _("Settings"))
        self.diag_page = self.build_diagnostics()
        self.stack.add_titled(self.diag_page, "diagnostics", _("Diagnostics"))
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.add(self.stack)
        self.add(scroll)

        self.fp.on("EnrollStatus", self.on_enroll_status)
        self.fp.on("VerifyStatus", self.on_verify_status)
        self.connect("delete-event", self.on_close)
        self.show_all()
        self.diag_page.set_visible(show_diagnostics or
                                   self.settings.get_bool("diagnostics", "enabled"))
        page = os.environ.get("FINGERPRINT_UNLOCK_PAGE")
        if page:
            self.stack.set_visible_child_name(page)
        GLib.idle_add(self.refresh)

    # -- pages ------------------------------------------------------------

    @staticmethod
    def page():
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(24)
        return box

    def build_test(self):
        box = self.page()
        self.test_art = FingerprintArt()
        self.test_title = Gtk.Label(label=_("Test your fingerprint"))
        self.test_title.get_style_context().add_class("fu-big")
        self.test_msg = dim(_("Click Test and place your finger on the sensor"), center=True)
        self.test_score = Gtk.Label(label="")
        self.test_button = Gtk.Button(label=_("Test"))
        self.test_button.get_style_context().add_class("suggested-action")
        self.test_button.set_size_request(180, 42)
        self.test_button.set_halign(Gtk.Align.CENTER)
        self.test_button.connect("clicked", lambda b: self.start_verify("quick"))
        reset = Gtk.Button(label=_("Reset counter"), relief=Gtk.ReliefStyle.NONE,
                           halign=Gtk.Align.CENTER)
        reset.connect("clicked", self.on_reset_tally)
        for w in (self.test_art, self.test_title, self.test_msg, self.test_button,
                  self.test_score, reset):
            box.pack_start(w, False, False, 0)
        return box

    def build_enroll(self):
        box = self.page()
        row = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        row.pack_start(Gtk.Label(label=_("Finger:")), False, False, 0)
        self.finger_combo = Gtk.ComboBoxText()
        for key, name in FINGER_NAMES.items():
            self.finger_combo.append(key, _(name))
        self.finger_combo.set_active_id("right-index-finger")
        row.pack_start(self.finger_combo, False, False, 0)
        self.enroll_art = FingerprintArt()
        self.enroll_title = Gtk.Label(label=_("Enroll a finger"))
        self.enroll_title.get_style_context().add_class("fu-big")
        self.enroll_msg = dim(_("You will place your finger a number of times, each time on a "
                                "slightly different spot. The more of your finger the sensor "
                                "sees, the better it recognises you later."), center=True)
        self.enroll_count = Gtk.Label(label="")
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.enroll_button = Gtk.Button(label=_("Start enrolling"))
        self.enroll_button.get_style_context().add_class("suggested-action")
        self.enroll_button.set_size_request(180, 42)
        self.enroll_button.connect("clicked", self.on_enroll_clicked)
        self.enroll_stop = Gtk.Button(label=_("Stop"), sensitive=False)
        self.enroll_stop.connect("clicked", lambda b: self.stop_action(_("Stopped")))
        buttons.pack_start(self.enroll_button, False, False, 0)
        buttons.pack_start(self.enroll_stop, False, False, 0)
        for w in (row, self.enroll_art, self.enroll_title, self.enroll_msg,
                  self.enroll_count, buttons):
            box.pack_start(w, False, False, 0)
        return box

    def build_manage(self):
        box = self.page()
        box.pack_start(heading(_("Enrolled fingers")), False, False, 0)
        self.finger_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        frame = Gtk.Frame()
        frame.add(self.finger_list)
        box.pack_start(frame, False, False, 0)

        box.pack_start(heading(_("Lock screen"), top=18), False, False, 0)
        row = Gtk.Box(spacing=12)
        row.pack_start(dim(_("Unlock with your finger as soon as the screen is locked, without "
                             "moving the mouse first. Your password keeps working.")),
                       True, True, 0)
        self.unlock_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.unlock_switch.connect("notify::active", self.on_unlock_toggled)
        row.pack_start(self.unlock_switch, False, False, 0)
        box.pack_start(row, False, False, 0)
        self.daemon_label = dim("")
        box.pack_start(self.daemon_label, False, False, 0)

        box.pack_start(heading(_("Language"), top=18), False, False, 0)
        self.lang_combo = Gtk.ComboBoxText(halign=Gtk.Align.START)
        self.lang_combo.append("system", _("System language"))
        for code, name in i18n.LANGUAGES:
            self.lang_combo.append(code, name)
        self.lang_combo.set_active_id(self.settings.get("general", "language"))
        self.lang_combo.connect("changed", self.on_language_changed)
        box.pack_start(self.lang_combo, False, False, 0)
        self.lang_note = dim("")
        box.pack_start(self.lang_note, False, False, 0)

        box.pack_start(heading(_("Diagnostics"), top=18), False, False, 0)
        row = Gtk.Box(spacing=12)
        row.pack_start(dim(_("Show the Diagnostics page: system information, test series, "
                             "attempt log and a report to share when something does not work "
                             "or to help support another sensor.")), True, True, 0)
        self.diag_switch = Gtk.Switch(valign=Gtk.Align.CENTER,
                                      active=self.settings.get_bool("diagnostics", "enabled"))
        self.diag_switch.connect("notify::active", self.on_diag_toggled)
        row.pack_start(self.diag_switch, False, False, 0)
        box.pack_start(row, False, False, 0)

        box.pack_start(heading(_("Sensor"), top=18), False, False, 0)
        self.sensor_label = dim("")
        box.pack_start(self.sensor_label, False, False, 0)
        about = dim("fingerprint-unlock %s" % __version__)
        about.set_margin_top(12)
        box.pack_start(about, False, False, 0)
        return box

    def build_diagnostics(self):
        box = self.page()
        box.pack_start(heading(_("System")), False, False, 0)
        self.info_grid = Gtk.Grid(column_spacing=16, row_spacing=4)
        box.pack_start(self.info_grid, False, False, 0)

        box.pack_start(heading(_("Test series"), top=18), False, False, 0)
        box.pack_start(dim(_("Measure how well the sensor works: let it check your enrolled "
                             "finger a number of times (how often it is recognised), and another "
                             "finger (it should never be accepted). Place the finger a bit "
                             "differently each time.")), False, False, 0)
        row = Gtk.Box(spacing=8)
        row.pack_start(Gtk.Label(label=_("Attempts:")), False, False, 0)
        self.series_count = Gtk.SpinButton.new_with_range(3, 50, 1)
        self.series_count.set_value(10)
        row.pack_start(self.series_count, False, False, 0)
        self.series_genuine = Gtk.Button(label=_("Enrolled finger"))
        self.series_genuine.connect("clicked", self.on_series_clicked, diagnostics.MODE_GENUINE)
        self.series_impostor = Gtk.Button(label=_("Other finger"))
        self.series_impostor.connect("clicked", self.on_series_clicked, diagnostics.MODE_IMPOSTOR)
        row.pack_start(self.series_genuine, False, False, 0)
        row.pack_start(self.series_impostor, False, False, 0)
        box.pack_start(row, False, False, 0)
        self.series_label = Gtk.Label(label="", xalign=0)
        box.pack_start(self.series_label, False, False, 0)

        box.pack_start(heading(_("Recent attempts"), top=18), False, False, 0)
        self.attempts_view = Gtk.TextView(editable=False, monospace=True, cursor_visible=False)
        sw = Gtk.ScrolledWindow(min_content_height=140, max_content_height=140)
        sw.add(self.attempts_view)
        box.pack_start(sw, False, False, 0)
        row = Gtk.Box(spacing=8)
        self.log_switch = Gtk.CheckButton(label=_("Keep a log of attempts"),
                                          active=self.settings.get_bool("diagnostics", "log_attempts"))
        self.log_switch.connect("toggled", lambda b: self.settings.set(
            "diagnostics", "log_attempts", b.get_active()))
        row.pack_start(self.log_switch, False, False, 0)
        self.debug_switch = Gtk.CheckButton(label=_("Verbose lock screen helper log"),
                                            active=self.settings.get_bool("diagnostics", "debug"))
        self.debug_switch.connect("toggled", lambda b: self.settings.set(
            "diagnostics", "debug", b.get_active()))
        row.pack_start(self.debug_switch, False, False, 0)
        box.pack_start(row, False, False, 0)

        save = Gtk.Button(label=_("Save report…"), halign=Gtk.Align.START)
        save.connect("clicked", self.on_save_report)
        box.pack_start(save, False, False, 0)
        box.pack_start(dim(_("The report contains system information, test results and recent "
                             "logs, with your user and computer name removed. Check it before "
                             "you share it, for example in an issue on the project page.")),
                       False, False, 0)
        return box

    # -- data -------------------------------------------------------------

    def refresh(self):
        try:
            self.stages = self.fp.prop("num-enroll-stages")
            self.sensor_label.set_text("%s, %d %s" % (self.fp.prop("name"), self.stages,
                                                      _("touches per enrollment")))
            self.enrolled = self.fp.enrolled_fingers()
        except GLib.Error as e:
            self.enrolled = []
            self.stages = self.stages or 10
            self.sensor_label.set_text(short_error(e))

        for child in self.finger_list.get_children():
            self.finger_list.remove(child)
        if not self.enrolled:
            empty = dim(_("No fingers enrolled yet"), center=True)
            empty.set_margin_top(12)
            empty.set_margin_bottom(12)
            self.finger_list.add(empty)
        for finger in self.enrolled:
            row = Gtk.Box(spacing=12, border_width=10)
            row.pack_start(Gtk.Image.new_from_icon_name("auth-fingerprint-symbolic",
                                                        Gtk.IconSize.BUTTON), False, False, 0)
            row.pack_start(Gtk.Label(label=_(FINGER_NAMES.get(finger, finger)), xalign=0),
                           True, True, 0)
            delete = Gtk.Button.new_from_icon_name("user-trash-symbolic", Gtk.IconSize.BUTTON)
            delete.set_tooltip_text(_("Delete"))
            delete.set_relief(Gtk.ReliefStyle.NONE)
            delete.connect("clicked", self.on_delete_clicked, finger)
            row.pack_start(delete, False, False, 0)
            self.finger_list.add(row)
        self.finger_list.show_all()

        self.unlock_switch.handler_block_by_func(self.on_unlock_toggled)
        self.unlock_switch.set_active(self.settings.get_bool("lockscreen", "enabled"))
        self.unlock_switch.handler_unblock_by_func(self.on_unlock_toggled)
        state = diagnostics.daemon_state()
        if state != "active":
            self.daemon_label.set_text(_("The lock screen helper is not running (%s).") % state)
        else:
            self.daemon_label.set_text("")

        if self.diag_page.get_visible():
            self.refresh_diagnostics()
        return False

    def refresh_diagnostics(self):
        for child in self.info_grid.get_children():
            self.info_grid.remove(child)
        for i, (label, value) in enumerate(diagnostics.system_info(self.fp)):
            name = Gtk.Label(label=label, xalign=0, yalign=0)
            name.get_style_context().add_class("fu-dim")
            text = Gtk.Label(label=value, xalign=0, selectable=True, wrap=True)
            self.info_grid.attach(name, 0, i, 1, 1)
            self.info_grid.attach(text, 1, i, 1, 1)
        self.info_grid.show_all()
        rows = settings.read_attempts(60)
        self.attempts_view.get_buffer().set_text(
            "\n".join("%s  %-11s %s %s" % (t.replace("T", " "), src, res, det)
                      for t, src, res, det in reversed(rows)) or _("No attempts logged yet"))
        self.update_series_label()

    # -- claiming the sensor ----------------------------------------------

    def with_claim(self, then):
        if self.claimed:
            then()
            return

        def claimed(_value, error):
            if error:
                self.action_failed(short_error(error))
                return
            self.claimed = True
            then()

        self.fp.call("Claim", GLib.Variant("(s)", ("",)), claimed)

    def release(self):
        if self.claimed:
            self.claimed = False
            self.fp.call("Release", None, lambda v, e: None)

    def set_busy(self, busy):
        self.busy = busy
        idle = busy is None
        for w in (self.test_button, self.enroll_button, self.finger_combo,
                  self.series_genuine, self.series_impostor):
            w.set_sensitive(idle)
        self.enroll_stop.set_sensitive(busy == "enroll")

    def action_failed(self, message):
        if self.busy == "verify":
            self.test_title.set_text(_("That did not work"))
            self.test_msg.set_text(message)
            self.test_art.set_progress(0, "bad")
            if self.series:
                self.series_label.set_text(message)
                self.series = None
        else:
            self.enroll_title.set_text(_("That did not work"))
            self.enroll_msg.set_text(message)
        self.release()
        self.set_busy(None)

    def stop_action(self, message):
        method = {"enroll": "EnrollStop", "verify": "VerifyStop"}.get(self.busy)
        if method:
            self.fp.call(method, None, lambda v, e: self.release())
        if self.busy == "enroll":
            self.enroll_title.set_text(message)
            self.enroll_art.set_progress(0)
        self.series = None
        self.set_busy(None)

    def on_started(self, _value, error):
        if error:
            self.action_failed(short_error(error))

    # -- verifying (quick test and test series) ---------------------------

    def start_verify(self, kind):
        if kind == "quick":
            self.series = None
        self.set_busy("verify")
        self.test_art.set_progress(0)
        self.test_title.set_text(_("Place your finger on the sensor"))
        self.test_msg.set_text(_("Just place it the way you normally would"))
        if self.series:
            mode, left = self.series
            self.series_label.set_text(_("%(mode)s: place the finger (%(n)d to go)") % {
                "mode": _(mode), "n": left})
        self.with_claim(lambda: self.fp.call("VerifyStart", GLib.Variant("(s)", ("any",)),
                                             self.on_started))

    def on_verify_status(self, result, done):
        if self.busy != "verify":
            return
        matched = result == "verify-match"
        if result in ("verify-match", "verify-no-match"):
            title_ctx = self.test_title.get_style_context()
            title_ctx.remove_class("fu-good")
            title_ctx.remove_class("fu-bad")
            title_ctx.add_class("fu-good" if matched else "fu-bad")
            self.test_art.set_progress(1, "good" if matched else "bad")
            self.test_title.set_text(_("Recognised") if matched else _("Not recognised"))
            self.test_msg.set_text(_("This is an enrolled finger") if matched else
                                   _("Try again, or enroll your finger again"))
        else:
            self.test_msg.set_text(_(VERIFY_MSG.get(result, result)))
        if not done:
            return

        self.fp.call("VerifyStop", None, None)
        if self.series:
            mode, left = self.series
            if result in ("verify-match", "verify-no-match"):
                stats = self.series_stats[mode]
                stats[0] += matched
                stats[1] += 1
                left -= 1
                settings.log_attempt("test-impostor" if mode == diagnostics.MODE_IMPOSTOR
                                     else "test-genuine", result)
            self.update_series_label()
            if left > 0:
                self.series = [mode, left]
                GLib.timeout_add(900, self.continue_series)
                return
            self.series = None
            self.refresh_diagnostics()
        elif result in ("verify-match", "verify-no-match"):
            self.tally[0] += matched
            self.tally[1] += 1
            settings.log_attempt("test", result)
            self.update_tally()
        self.release()
        self.set_busy(None)

    def continue_series(self):
        if self.series:
            self.start_verify("series")
        return False

    def update_tally(self):
        ok, total = self.tally
        self.test_score.set_text(i18n.ngettext("%(ok)d of %(n)d time recognised (%(pct)d%%)",
                                               "%(ok)d of %(n)d times recognised (%(pct)d%%)",
                                               total) % {"ok": ok, "n": total,
                                                         "pct": round(100 * ok / total)}
                                 if total else "")

    def on_reset_tally(self, _button):
        self.tally = [0, 0]
        self.update_tally()

    def on_series_clicked(self, _button, mode):
        self.series_stats[mode] = [0, 0]
        self.series = [mode, int(self.series_count.get_value())]
        self.stack.set_visible_child_name("test")
        self.start_verify("series")

    def update_series_label(self):
        parts = []
        ok, n = self.series_stats[diagnostics.MODE_GENUINE]
        if n:
            parts.append(_("Enrolled finger recognised: %(ok)d of %(n)d (%(pct)d%%)") % {
                "ok": ok, "n": n, "pct": round(100 * ok / n)})
        ok, n = self.series_stats[diagnostics.MODE_IMPOSTOR]
        if n:
            parts.append(_("Other finger wrongly accepted: %(ok)d of %(n)d (%(pct)d%%)") % {
                "ok": ok, "n": n, "pct": round(100 * ok / n)})
        if parts:
            self.series_label.set_text("\n".join(parts))

    # -- enrolling --------------------------------------------------------

    def on_enroll_clicked(self, _button):
        finger = self.finger_combo.get_active_id()
        self.stage = 0
        self.set_busy("enroll")
        self.enroll_art.set_progress(0)
        self.enroll_title.set_text(_(PLACES[0]))
        self.enroll_msg.set_text(_("Then lift it again"))
        self.update_enroll_count()

        def start():
            if finger in self.enrolled:
                # Enrolling again: remove the old print of this finger first.
                self.fp.call("DeleteEnrolledFinger", GLib.Variant("(s)", (finger,)),
                             lambda v, e: self.fp.call("EnrollStart",
                                                       GLib.Variant("(s)", (finger,)),
                                                       self.on_started))
            else:
                self.fp.call("EnrollStart", GLib.Variant("(s)", (finger,)), self.on_started)

        self.with_claim(start)

    def update_enroll_count(self):
        self.enroll_count.set_text(_("%(done)d of %(total)d") % {"done": self.stage,
                                                                 "total": self.stages})

    def on_enroll_status(self, result, done):
        if self.busy != "enroll":
            return
        if result == "enroll-stage-passed":
            self.stage += 1
            self.enroll_art.set_progress(self.stage / max(1, self.stages))
            self.enroll_title.set_text(_(PLACES[self.stage % len(PLACES)]))
            self.enroll_msg.set_text(_("Got it. Lift your finger and place it again"))
            self.update_enroll_count()
        elif result == "enroll-completed":
            self.enroll_art.set_progress(1, "good")
            self.enroll_title.set_text(_("Done!"))
            self.enroll_msg.set_text(_("Your finger is enrolled. Try it on the Test page."))
            self.enroll_count.set_text("")
        else:
            self.enroll_msg.set_text(_(ENROLL_MSG.get(result, result)))
        if done:
            settings.log_attempt("enroll", result, "%d/%d" % (self.stage, self.stages))
            if result != "enroll-completed":
                self.enroll_art.set_progress(self.stage / max(1, self.stages), "bad")
                self.enroll_title.set_text(_("Enrolling failed"))
            self.fp.call("EnrollStop", None, lambda v, e: self.release())
            self.set_busy(None)
            self.refresh()

    # -- settings ---------------------------------------------------------

    def on_delete_clicked(self, _button, finger):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   message_type=Gtk.MessageType.QUESTION,
                                   buttons=Gtk.ButtonsType.NONE,
                                   text=_("Delete %s?") % _(FINGER_NAMES.get(finger, finger)))
        dialog.format_secondary_text(_("You cannot use it until you enroll it again."))
        dialog.add_button(_("Cancel"), Gtk.ResponseType.CANCEL)
        dialog.add_button(_("Delete"), Gtk.ResponseType.OK).get_style_context().add_class(
            "destructive-action")
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return

        def deleted(_value, error):
            self.release()
            if error:
                self.sensor_label.set_text(_("Deleting failed: %s") % short_error(error))
            self.refresh()

        self.with_claim(lambda: self.fp.call("DeleteEnrolledFinger",
                                             GLib.Variant("(s)", (finger,)), deleted))

    def on_unlock_toggled(self, switch, _pspec):
        self.settings.set("lockscreen", "enabled", switch.get_active())
        if switch.get_active() and diagnostics.daemon_state() != "active":
            subprocess.run(["systemctl", "--user", "start", DAEMON])
            GLib.timeout_add(800, self.refresh)

    def on_language_changed(self, combo):
        self.settings.set("general", "language", combo.get_active_id())
        self.lang_note.set_text(_("The new language is used the next time you open the app."))

    def on_diag_toggled(self, switch, _pspec):
        self.settings.set("diagnostics", "enabled", switch.get_active())
        self.diag_page.set_visible(switch.get_active())
        if switch.get_active():
            self.refresh_diagnostics()

    def on_save_report(self, _button):
        dialog = Gtk.FileChooserDialog(title=_("Save report"), transient_for=self,
                                       action=Gtk.FileChooserAction.SAVE)
        dialog.add_buttons(_("Cancel"), Gtk.ResponseType.CANCEL, _("Save"), Gtk.ResponseType.OK)
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_current_name("fingerprint-unlock-report.md")
        dialog.set_current_folder(os.path.expanduser("~"))
        if dialog.run() == Gtk.ResponseType.OK:
            path = dialog.get_filename()
            stats = {k: tuple(v) for k, v in self.series_stats.items()}
            with open(path, "w") as f:
                f.write(diagnostics.report(self.fp, stats))
        dialog.destroy()

    def on_close(self, *_args):
        if self.busy:
            self.stop_action("")
        self.release()
        return False


class App(Gtk.Application):
    def __init__(self, show_diagnostics):
        super().__init__(application_id=APP_ID)
        self.show_diagnostics = show_diagnostics

    def do_activate(self):
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        win = self.get_active_window() or Window(self, self.show_diagnostics)
        win.present()


def main(argv=None):
    i18n.init(settings.Settings().get("general", "language"))
    parser = argparse.ArgumentParser(description=_("Enroll, test and manage fingerprints."))
    parser.add_argument("--diagnostics", action="store_true",
                        help=_("show the Diagnostics page"))
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    return App(args.diagnostics).run([sys.argv[0]])
