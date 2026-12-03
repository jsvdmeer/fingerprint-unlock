"""fingerprint-unlock: GTK app to enroll, test and manage fingerprints."""

import argparse
import math
import os
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import __version__, diagnostics, i18n, settings  # noqa: E402
from .fprint import Fprint  # noqa: E402
from .i18n import N_, _  # noqa: E402

APP_ID = "io.github.fingerprint_unlock"
DAEMON = "fingerprint-unlock-daemon.service"
GENUINE, IMPOSTOR = "test-genuine", "test-impostor"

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

# Where to put the finger at each enroll stage: around the usual spot, since
# the small sensor matches best where the finger normally lands. Not higher:
# the sensor cannot read the fingertip.
PLACES = [
    N_("Place your finger as you normally would"), N_("Place your finger a little lower"),
    N_("Place your finger as you normally would"), N_("Place your finger a little to the left"),
    N_("Place your finger as you normally would"), N_("Place your finger a little to the right"),
    N_("Place your finger turned slightly to the left"),
    N_("Place your finger turned slightly to the right"),
]

ENROLL_MSG = {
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
HELPER_STATE = {
    "active": N_("running"), "inactive": N_("stopped"), "failed": N_("failed"),
    "activating": N_("starting"), "deactivating": N_("stopping"), "unknown": N_("unknown"),
}
SCAN_TYPE = {"press": N_("press"), "swipe": N_("swipe")}
LOG_SOURCE = {
    "lockscreen": N_("lock screen"), "test": N_("test"), "enroll": N_("enroll"),
    GENUINE: N_("series, enrolled finger"), IMPOSTOR: N_("series, other finger"),
}
LOG_RESULT = {
    "unlock": N_("unlocked"), "verify-match": N_("recognized"),
    "verify-no-match": N_("not recognized"), "enroll-completed": N_("completed"),
}

CSS = b"""
.fu-title { font-size: 18px; font-weight: bold; }
.fu-big { font-size: 24px; font-weight: bold; }
.fu-good { color: #2e9d57; }
.fu-bad { color: #d0453a; }
.fu-dim { color: alpha(currentColor, 0.65); }
"""


def short_error(e):
    msg = getattr(e, "message", str(e))
    if "AlreadyInUse" in msg or "already claimed" in msg.lower():
        return _("The sensor is in use (for example by sudo or the lock screen). "
                 "Try again in a moment.")
    if "PermissionDenied" in msg or "Not Authorized" in msg:
        return _("Not allowed. Your account may not be allowed to use the sensor.")
    if "NoEnrolledPrints" in msg:
        return _("No finger has been enrolled yet")
    if "NoSuchDevice" in msg:
        return _("No fingerprint sensor found")
    if "ServiceUnknown" in msg or "not provided by any .service" in msg:
        return _("The fingerprint service (fprintd) is not installed or does not start")
    if "Timeout" in msg or "timed out" in msg.lower():
        return _("The fingerprint service did not answer in time")
    return _("Something went wrong (%s)") % msg.split(": ", 1)[-1]


def wrapping(label, center=False):
    label.set_line_wrap(True)
    label.set_max_width_chars(48)
    if center:
        label.set_justify(Gtk.Justification.CENTER)
        label.set_xalign(0.5)
    return label


def heading(text, top=0):
    label = Gtk.Label(label=text, xalign=0)
    label.get_style_context().add_class("fu-title")
    label.set_margin_top(top)
    return label


def dim(text="", center=False):
    label = wrapping(Gtk.Label(label=text, xalign=0), center)
    label.get_style_context().add_class("fu-dim")
    return label


def big(text=""):
    label = wrapping(Gtk.Label(label=text), center=True)
    label.get_style_context().add_class("fu-big")
    return label


def set_state_class(widget, state):
    ctx = widget.get_style_context()
    ctx.remove_class("fu-good")
    ctx.remove_class("fu-bad")
    if state:
        ctx.add_class("fu-" + state)


def accessible(widget, name):
    widget.get_accessible().set_name(name)
    return widget


class FingerprintArt(Gtk.DrawingArea):
    """Stylised fingerprint that fills up with progress."""

    def __init__(self, size=200):
        super().__init__()
        self.set_size_request(size, size + 20)
        self.progress = 0.0
        self.state = None  # None, "good", "bad"
        self.connect("draw", self.on_draw)

    def set_progress(self, progress, state=None):
        self.progress = max(0.0, min(1.0, progress))
        self.state = state
        self.queue_draw()

    def on_draw(self, widget, cr):
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        cx, cy = w / 2, h / 2
        fg = widget.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        accent = {"good": (0.18, 0.62, 0.34), "bad": (0.82, 0.27, 0.23)}.get(
            self.state, (0.21, 0.52, 0.89))
        rings = 10
        filled = round(self.progress * rings)
        cr.set_line_cap(1)
        for i in range(rings):
            r = 14 + i * 9.0
            if i < filled:
                cr.set_source_rgb(*accent)
            else:
                cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.18)
            cr.set_line_width(4.2)
            # Open arcs, the opening alternating sides like real ridges.
            start = (0.35 if i % 2 else 0.9) * math.pi
            cr.new_path()
            cr.save()
            cr.translate(cx, cy)
            cr.scale(0.8, 1.0)
            cr.arc(0, 0, r, start + 0.25, start + 2 * math.pi - 0.25)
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


class Window(Gtk.ApplicationWindow):
    def __init__(self, app, show_diagnostics, page):
        super().__init__(application=app, title=_("Fingerprint"))
        self.set_default_size(600, 720)
        self.set_icon_name("auth-fingerprint-symbolic")
        self.settings = settings.Settings()
        self.fp = Fprint(on_owner_changed=self.on_fprintd_restarted)
        self.busy = None          # None, "enroll", "verify", "delete", "releasing"
        self.token = 0            # bumped per action; stale callbacks are ignored
        self.claimed = False
        self.device_ok = False
        self.stage = 0
        self.stages = 0
        self.enrolled = []
        self.tally = [0, 0]       # quick test: recognized, total
        self.series = None        # [mode, done, total] while a test series runs

        header = Gtk.HeaderBar(show_close_button=True)
        self.set_titlebar(header)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT,
                               vhomogeneous=False)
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
        self.fp.on("FingerPresent", self.on_finger_present)
        self.connect("delete-event", self.on_close)
        self.connect("key-press-event", self.on_key)
        self.show_all()
        self.diag_page.set_visible(show_diagnostics or
                                   self.settings.get_bool("diagnostics", "enabled"))
        self.refresh()
        if page:
            self.stack.set_visible_child_name(page)
        elif self.device_ok and not self.enrolled:
            self.stack.set_visible_child_name("enroll")
        self.test_button.grab_focus()

    # -- pages ------------------------------------------------------------

    @staticmethod
    def page():
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(24)
        return box

    def build_test(self):
        box = self.page()
        self.test_art = FingerprintArt()
        self.test_title = big(_("Test your fingerprint"))
        self.test_msg = dim(_("Click Test and place your finger on the sensor"), center=True)
        self.test_progress = Gtk.Label(label="")
        self.test_button = Gtk.Button.new_with_mnemonic(_("_Test"))
        self.test_button.get_style_context().add_class("suggested-action")
        self.test_button.set_size_request(180, 42)
        self.test_button.set_halign(Gtk.Align.CENTER)
        self.test_button.connect("clicked", self.on_test_clicked)
        self.test_score = Gtk.Label(label="")
        self.reset_button = Gtk.Button.new_with_mnemonic(_("_Reset counter"))
        self.reset_button.set_relief(Gtk.ReliefStyle.NONE)
        self.reset_button.set_halign(Gtk.Align.CENTER)
        self.reset_button.set_no_show_all(True)
        self.reset_button.connect("clicked", self.on_reset_tally)
        for w in (self.test_art, self.test_title, self.test_msg, self.test_progress,
                  self.test_button, self.test_score, self.reset_button):
            box.pack_start(w, False, False, 0)
        return box

    def build_enroll(self):
        box = self.page()
        row = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        label = Gtk.Label.new_with_mnemonic(_("_Finger:"))
        self.finger_combo = Gtk.ComboBoxText()
        label.set_mnemonic_widget(self.finger_combo)
        row.pack_start(label, False, False, 0)
        row.pack_start(self.finger_combo, False, False, 0)
        self.enroll_art = FingerprintArt()
        self.enroll_title = big(_("Enroll a finger"))
        self.enroll_msg = dim("", center=True)
        self.enroll_count = Gtk.Label(label="")
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.enroll_button = Gtk.Button.new_with_mnemonic(_("_Start enrolling"))
        self.enroll_button.get_style_context().add_class("suggested-action")
        self.enroll_button.set_size_request(180, 42)
        self.enroll_button.connect("clicked", self.on_enroll_clicked)
        self.enroll_stop = Gtk.Button.new_with_mnemonic(_("Sto_p"))
        self.enroll_stop.set_sensitive(False)
        self.enroll_stop.connect("clicked", lambda b: self.stop_enroll())
        self.try_button = Gtk.Button.new_with_mnemonic(_("_Test it now"))
        self.try_button.set_no_show_all(True)
        self.try_button.connect("clicked", lambda b: self.stack.set_visible_child_name("test"))
        for b in (self.enroll_button, self.enroll_stop, self.try_button):
            buttons.pack_start(b, False, False, 0)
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
        text = _("Unlock the lock screen with your finger, as soon as the screen is locked. "
                 "When this is off, only your password unlocks it.")
        row.pack_start(dim(text), True, True, 0)
        self.unlock_switch = accessible(Gtk.Switch(valign=Gtk.Align.CENTER),
                                        _("Unlock the lock screen with your finger"))
        self.unlock_switch.connect("notify::active", self.on_unlock_toggled)
        row.pack_start(self.unlock_switch, False, False, 0)
        box.pack_start(row, False, False, 0)
        row = Gtk.Box(spacing=12)
        label = Gtk.Label.new_with_mnemonic(_("Show the _result before unlocking:"))
        label.set_xalign(0)
        self.delay_combo = Gtk.ComboBoxText()
        self.delay_combo.append("off", _("No pause"))
        self.delay_combo.append("short", _("Short (0.35 s)"))
        self.delay_combo.append("normal", _("Normal (0.7 s)"))
        if not self.delay_combo.set_active_id(self.settings.get("lockscreen", "result_delay")):
            self.delay_combo.set_active_id("short")
        self.delay_combo.connect("changed", lambda c: self.settings.set(
            "lockscreen", "result_delay", c.get_active_id()))
        label.set_mnemonic_widget(self.delay_combo)
        row.pack_start(label, False, False, 0)
        row.pack_start(self.delay_combo, False, False, 0)
        box.pack_start(row, False, False, 0)
        self.daemon_label = dim("")
        self.daemon_label.set_no_show_all(True)
        box.pack_start(self.daemon_label, False, False, 0)

        box.pack_start(heading(_("Language"), top=18), False, False, 0)
        self.lang_combo = accessible(Gtk.ComboBoxText(halign=Gtk.Align.START), _("Language"))
        self.lang_combo.append("system", _("System language"))
        for code, name in i18n.LANGUAGES:
            self.lang_combo.append(code, name)
        if not self.lang_combo.set_active_id(self.settings.get("general", "language")):
            self.lang_combo.set_active_id("system")
        self.lang_combo.connect("changed", self.on_language_changed)
        box.pack_start(self.lang_combo, False, False, 0)
        self.lang_note = dim("")
        box.pack_start(self.lang_note, False, False, 0)

        box.pack_start(heading(_("Diagnostics"), top=18), False, False, 0)
        row = Gtk.Box(spacing=12)
        row.pack_start(dim(_("Show the Diagnostics page: system information, test series, "
                             "a log of attempts and a report to share when something does not "
                             "work, or to help support another sensor.")), True, True, 0)
        self.diag_switch = accessible(
            Gtk.Switch(valign=Gtk.Align.CENTER,
                       active=self.settings.get_bool("diagnostics", "enabled")),
            _("Show the Diagnostics page"))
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
                             "finger a number of times (how often it is recognized), and a finger "
                             "that is not enrolled (it should never be recognized). Place the "
                             "finger a bit differently each time.")), False, False, 0)
        row = Gtk.Box(spacing=8)
        label = Gtk.Label.new_with_mnemonic(_("_Number of attempts:"))
        self.series_count = Gtk.SpinButton.new_with_range(3, 50, 1)
        self.series_count.set_value(10)
        label.set_mnemonic_widget(self.series_count)
        row.pack_start(label, False, False, 0)
        row.pack_start(self.series_count, False, False, 0)
        box.pack_start(row, False, False, 0)
        row = Gtk.Box(spacing=8)
        self.series_genuine = Gtk.Button.new_with_mnemonic(_("Test the _enrolled finger"))
        self.series_genuine.connect("clicked", self.on_series_clicked, GENUINE)
        self.series_impostor = Gtk.Button.new_with_mnemonic(_("Test an _other finger"))
        self.series_impostor.connect("clicked", self.on_series_clicked, IMPOSTOR)
        row.pack_start(self.series_genuine, False, False, 0)
        row.pack_start(self.series_impostor, False, False, 0)
        box.pack_start(row, False, False, 0)
        self.series_label = wrapping(Gtk.Label(label="", xalign=0))
        box.pack_start(self.series_label, False, False, 0)

        box.pack_start(heading(_("Recent attempts"), top=18), False, False, 0)
        self.attempts_view = Gtk.TextView(editable=False, monospace=True, cursor_visible=False)
        sw = Gtk.ScrolledWindow(min_content_height=140, max_content_height=140)
        sw.add(self.attempts_view)
        box.pack_start(sw, False, False, 0)
        self.log_switch = Gtk.CheckButton.new_with_mnemonic(_("_Keep a log of attempts"))
        self.log_switch.set_active(self.settings.get_bool("diagnostics", "log_attempts"))
        self.log_switch.connect("toggled", lambda b: self.settings.set(
            "diagnostics", "log_attempts", b.get_active()))
        box.pack_start(self.log_switch, False, False, 0)
        self.debug_switch = Gtk.CheckButton.new_with_mnemonic(
            _("_Verbose log of the lock screen helper"))
        self.debug_switch.set_active(self.settings.get_bool("diagnostics", "debug"))
        self.debug_switch.connect("toggled", lambda b: self.settings.set(
            "diagnostics", "debug", b.get_active()))
        box.pack_start(self.debug_switch, False, False, 0)

        save = Gtk.Button.new_with_mnemonic(_("_Save report…"))
        save.set_halign(Gtk.Align.START)
        save.set_margin_top(6)
        save.connect("clicked", self.on_save_report)
        box.pack_start(save, False, False, 0)
        box.pack_start(dim(_("The report (in English) contains system information, test "
                             "results and recent logs, with your user and computer name removed. "
                             "Check it before you share it, for example in an issue on the "
                             "project page.")), False, False, 0)
        return box

    # -- data -------------------------------------------------------------

    def refresh(self):
        try:
            self.stages = self.fp.prop("num-enroll-stages")
            name = self.fp.prop("name")
            self.enrolled = self.fp.enrolled_fingers()
            self.device_ok = True
            self.sensor_label.set_text(i18n.ngettext(
                "%(name)s, %(n)d touch per enrollment",
                "%(name)s, %(n)d touches per enrollment", self.stages) % {
                    "name": name, "n": self.stages})
        except Exception as e:  # noqa: BLE001 - GLib.Error and D-Bus type errors
            self.device_ok = False
            self.enrolled = []
            self.fp.forget_device()
            self.sensor_label.set_text(short_error(e))

        self.fill_finger_combo()
        self.fill_finger_list()
        self.unlock_switch.handler_block_by_func(self.on_unlock_toggled)
        self.unlock_switch.set_active(self.settings.get_bool("lockscreen", "enabled"))
        self.unlock_switch.handler_unblock_by_func(self.on_unlock_toggled)
        self.update_daemon_label()
        if self.busy is None:
            self.reset_test_view()
            self.reset_enroll_view()
        self.set_busy(self.busy)
        if self.diag_page.get_visible():
            self.refresh_diagnostics()
        return False

    def fill_finger_combo(self):
        current = self.finger_combo.get_active_id() or "right-index-finger"
        self.finger_combo.remove_all()
        for key, name in FINGER_NAMES.items():
            label = _(name)
            if key in self.enrolled:
                label = _("%s (enrolled)") % label
            self.finger_combo.append(key, label)
        self.finger_combo.set_active_id(current)

    def fill_finger_list(self):
        for child in self.finger_list.get_children():
            self.finger_list.remove(child)
        self.delete_buttons = []
        if not self.enrolled:
            empty = dim(_("No fingers enrolled yet") if self.device_ok else
                        self.sensor_label.get_text(), center=True)
            empty.set_margin_top(12)
            empty.set_margin_bottom(12)
            self.finger_list.add(empty)
        for finger in self.enrolled:
            name = _(FINGER_NAMES.get(finger, finger))
            row = Gtk.Box(spacing=12, border_width=10)
            row.pack_start(Gtk.Image.new_from_icon_name("auth-fingerprint-symbolic",
                                                        Gtk.IconSize.BUTTON), False, False, 0)
            row.pack_start(Gtk.Label(label=name, xalign=0), True, True, 0)
            delete = Gtk.Button.new_from_icon_name("user-trash-symbolic", Gtk.IconSize.BUTTON)
            delete.set_tooltip_text(_("Delete"))
            accessible(delete, _("Delete: %s") % name)
            delete.set_relief(Gtk.ReliefStyle.NONE)
            delete.connect("clicked", self.on_delete_clicked, finger)
            self.delete_buttons.append(delete)
            row.pack_start(delete, False, False, 0)
            self.finger_list.add(row)
        self.finger_list.show_all()

    def update_daemon_label(self, *_args):
        state = diagnostics.daemon_state()
        if self.unlock_switch.get_active() and state != "active":
            self.daemon_label.set_text(
                _("The lock screen helper is not running (%s).") %
                _(HELPER_STATE.get(state, HELPER_STATE["unknown"])))
            self.daemon_label.show()
        else:
            self.daemon_label.hide()
        return False

    def refresh_diagnostics(self):
        def collect():
            rows = diagnostics.system_info(self.fp)
            GLib.idle_add(show, rows)

        def show(rows):
            for child in self.info_grid.get_children():
                self.info_grid.remove(child)
            for i, (key, value) in enumerate(rows):
                if key == "helper":
                    value = _(HELPER_STATE.get(value, HELPER_STATE["unknown"]))
                elif key == "sensor" and "(" in value:
                    name, rest = value.rsplit(" (", 1)
                    kind, n = rest.rstrip(")").split(", ")
                    value = "%s (%s, %s)" % (name, _(SCAN_TYPE.get(kind, kind)), i18n.ngettext(
                        "%d touch per enrollment", "%d touches per enrollment", int(n)) % int(n))
                name = Gtk.Label(label=_(diagnostics.LABELS[key]), xalign=0, yalign=0)
                name.get_style_context().add_class("fu-dim")
                text = wrapping(Gtk.Label(label=value, xalign=0, selectable=True))
                text.set_can_focus(False)
                self.info_grid.attach(name, 0, i, 1, 1)
                self.info_grid.attach(text, 1, i, 1, 1)
            self.info_grid.show_all()
            return False

        threading.Thread(target=collect, daemon=True).start()
        rows = settings.read_attempts(60)
        if not settings.logging_enabled():
            text = _("The log of attempts is switched off")
        elif not rows:
            text = _("No attempts recorded yet")
        else:
            text = "\n".join("%s  %-22s %s" % (
                t.replace("T", " ")[5:], _(LOG_SOURCE.get(src, src)),
                _(LOG_RESULT.get(res, res))) for t, src, res, _d in reversed(rows))
        self.attempts_view.get_buffer().set_text(text)
        self.update_series_label()

    # -- actions and the sensor claim --------------------------------------

    def set_busy(self, busy):
        self.busy = busy
        idle = busy is None
        usable = idle and self.device_ok
        self.test_button.set_sensitive(usable or busy == "verify")
        self.test_button.set_label(_("Sto_p") if busy == "verify" else _("_Test"))
        self.test_button.set_use_underline(True)
        self.enroll_button.set_sensitive(usable)
        self.finger_combo.set_sensitive(usable)
        self.enroll_stop.set_sensitive(busy == "enroll")
        for w in (self.series_genuine, self.series_impostor, self.series_count,
                  self.unlock_switch, self.delay_combo):
            w.set_sensitive(idle)
        for b in getattr(self, "delete_buttons", []):
            b.set_sensitive(idle)

    def begin(self, kind):
        self.token += 1
        self.set_busy(kind)
        return self.token

    def with_claim(self, token, then):
        if self.claimed:
            then()
            return

        def claimed(_value, error):
            if token != self.token:
                if not error:   # the action was stopped meanwhile
                    self.fp.call("Release", None, None)
                return
            if error:
                self.action_failed(short_error(error))
                return
            self.claimed = True
            then()

        self.fp.call("Claim", GLib.Variant("(s)", ("",)), claimed)

    def finish(self, stop_method=None, after=None):
        """End the current action: stop it, release the sensor, then go idle."""
        self.token += 1
        was_claimed = self.claimed
        self.claimed = False
        self.set_busy("releasing")

        def idle(*_args):
            self.set_busy(None)
            if after:
                after()

        def release(*_args):
            if was_claimed:
                self.fp.call("Release", None, idle)
            else:
                idle()

        if stop_method and was_claimed:
            self.fp.call(stop_method, None, release)
        else:
            release()

    def action_failed(self, message):
        kind = self.busy
        if kind == "verify":
            self.test_title.set_text(_("That did not work"))
            set_state_class(self.test_title, None)
            self.test_msg.set_text(message)
            self.test_art.set_progress(0, "bad")
            self.series = None
            self.test_progress.set_text("")
        elif kind == "enroll":
            self.enroll_title.set_text(_("That did not work"))
            self.enroll_msg.set_text(message)
            self.enroll_count.set_text("")
        else:
            self.error_dialog(message)
        self.finish({"verify": "VerifyStop", "enroll": "EnrollStop"}.get(kind),
                    after=self.refresh)

    def error_dialog(self, message, title=None):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   message_type=Gtk.MessageType.ERROR,
                                   buttons=Gtk.ButtonsType.CLOSE,
                                   text=title or _("That did not work"))
        dialog.format_secondary_text(message)
        dialog.run()
        dialog.destroy()

    def on_fprintd_restarted(self):
        if self.busy in ("enroll", "verify"):
            self.claimed = False
            self.action_failed(_("The fingerprint service restarted"))

    # -- testing (quick test and test series) ------------------------------

    def reset_test_view(self):
        self.test_art.set_progress(0)
        set_state_class(self.test_title, None)
        self.test_progress.set_text("")
        if not self.device_ok:
            self.test_title.set_text(_("No sensor available"))
            self.test_msg.set_text(self.sensor_label.get_text())
        elif not self.enrolled:
            self.test_title.set_text(_("No finger enrolled yet"))
            self.test_msg.set_text(_("Enroll a finger first on the Enroll page."))
        else:
            self.test_title.set_text(_("Test your fingerprint"))
            self.test_msg.set_text(_("Click Test and place your finger on the sensor"))

    def on_test_clicked(self, _button):
        if self.busy == "verify":
            self.series = None
            self.test_progress.set_text("")
            self.test_title.set_text(_("Stopped"))
            set_state_class(self.test_title, None)
            self.test_msg.set_text("")
            self.finish("VerifyStop", after=self.update_series_label)
        else:
            self.series = None
            self.start_verify()

    def start_verify(self):
        token = self.begin("verify")
        self.test_art.set_progress(0)
        set_state_class(self.test_title, None)
        if self.series and self.series[0] == IMPOSTOR:
            self.test_title.set_text(_("Place a finger that is NOT enrolled"))
            self.test_msg.set_text(_("It should not be recognized"))
        else:
            self.test_title.set_text(_("Place your finger on the sensor"))
            self.test_msg.set_text(_("Just place it the way you normally would"))
        if self.series:
            mode, done, total = self.series
            self.test_progress.set_text(_("Attempt %(i)d of %(n)d") % {"i": done + 1, "n": total})
        self.with_claim(token, lambda: self.fp.call(
            "VerifyStart", GLib.Variant("(s)", ("any",)), lambda v, e: self.on_started(token, e)))

    def on_started(self, token, error):
        if error and token == self.token:
            self.action_failed(short_error(error))

    def on_finger_present(self, present):
        if self.busy == "verify" and present:
            self.test_msg.set_text(_("Reading your fingerprint…"))
            self.test_art.set_progress(0.5)

    def on_verify_status(self, result, done):
        if self.busy != "verify":
            return
        if result not in ("verify-match", "verify-no-match"):
            self.test_msg.set_text(_(VERIFY_MSG.get(result, N_("Unknown error"))))
            if done:   # an error ends the attempt (and a series)
                self.action_failed(_(VERIFY_MSG.get(result, N_("Unknown error"))))
            return

        matched = result == "verify-match"
        impostor = bool(self.series) and self.series[0] == IMPOSTOR
        good = matched != impostor
        state = "good" if good else "bad"
        self.test_art.set_progress(1, state)
        set_state_class(self.test_title, state)
        if impostor:
            self.test_title.set_text(_("Wrongly recognized") if matched else
                                     _("Correctly not recognized"))
            self.test_msg.set_text("")
        else:
            self.test_title.set_text(_("Recognized") if matched else _("Not recognized"))
            self.test_msg.set_text(_("This is an enrolled finger") if matched else
                                   _("Try again, or enroll your finger again"))
        if not done:
            return

        if self.series:
            mode, count, total = self.series
            settings.log_attempt(mode, result)
            count += 1
            if count < total:
                self.series = [mode, count, total]
                token = self.token
                self.fp.call("VerifyStop", None, lambda v, e: GLib.timeout_add(
                    900, lambda: self.continue_series(token)))
                return
            self.series = None
            self.test_progress.set_text(self.series_summary(mode))
            self.finish("VerifyStop", after=self.update_series_label)
            return

        self.tally[0] += matched
        self.tally[1] += 1
        settings.log_attempt("test", result)
        self.update_tally()
        self.finish("VerifyStop")

    def continue_series(self, token):
        if self.series and token == self.token and self.busy == "verify":
            self.start_verify()
        return False

    def update_tally(self):
        ok, total = self.tally
        if total:
            self.test_score.set_text(i18n.ngettext(
                "Recognized %(ok)d of %(n)d time (%(pct)d%%)",
                "Recognized %(ok)d of %(n)d times (%(pct)d%%)", total) % {
                    "ok": ok, "n": total, "pct": round(100 * ok / total)})
            self.reset_button.show()
        else:
            self.test_score.set_text("")
            self.reset_button.hide()

    def on_reset_tally(self, _button):
        self.tally = [0, 0]
        self.update_tally()

    def on_series_clicked(self, _button, mode):
        self.series = [mode, 0, int(self.series_count.get_value())]
        self.stack.set_visible_child_name("test")
        self.start_verify()

    def series_summary(self, mode):
        ok, n = diagnostics.series_stats()[mode]
        if not n:
            return ""
        values = {"ok": ok, "n": n, "pct": round(100 * ok / n)}
        if mode == GENUINE:
            return _("Enrolled finger recognized: %(ok)d of %(n)d (%(pct)d%%)") % values
        return _("Other finger wrongly recognized: %(ok)d of %(n)d (%(pct)d%%)") % values

    def update_series_label(self):
        parts = [s for s in (self.series_summary(GENUINE), self.series_summary(IMPOSTOR)) if s]
        self.series_label.set_text("\n".join(parts) if parts else
                                   _("No test series run yet"))
        if self.diag_page.get_visible() and not settings.logging_enabled():
            self.series_label.set_text(_("Switch on the log of attempts to keep test results."))

    # -- enrolling --------------------------------------------------------

    def reset_enroll_view(self):
        self.enroll_art.set_progress(0)
        self.enroll_title.set_text(_("Enroll a finger"))
        self.enroll_count.set_text("")
        self.try_button.hide()
        if not self.device_ok:
            self.enroll_msg.set_text(self.sensor_label.get_text())
            return
        self.enroll_msg.set_text(i18n.ngettext(
            "You will place your finger %(n)d time, the way you normally would.",
            "You will place your finger %(n)d times, the way you normally would, "
            "shifting it a little now and then.",
            self.stages) % {"n": self.stages})

    def on_enroll_clicked(self, _button):
        finger = self.finger_combo.get_active_id()
        if finger in self.enrolled:
            name = _(FINGER_NAMES.get(finger, finger))
            dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                       message_type=Gtk.MessageType.QUESTION,
                                       buttons=Gtk.ButtonsType.NONE,
                                       text=_("Enroll this finger again?"))
            dialog.format_secondary_text(
                _("The current fingerprint of %s is deleted first. If you stop halfway, "
                  "you have to enroll it again before you can use it.") % name)
            dialog.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
            dialog.add_button(_("_Enroll again"), Gtk.ResponseType.OK)
            response = dialog.run()
            dialog.destroy()
            if response != Gtk.ResponseType.OK:
                return

        token = self.begin("enroll")
        self.stage = 0
        self.try_button.hide()
        self.enroll_art.set_progress(0)
        self.enroll_title.set_text(_(PLACES[0]))
        self.enroll_msg.set_text(_("Then lift it again"))
        self.update_enroll_count()

        def enroll_start(*_args):
            self.fp.call("EnrollStart", GLib.Variant("(s)", (finger,)),
                         lambda v, e: self.on_started(token, e))

        def deleted(_value, error):
            if token != self.token:
                return
            if error:
                self.action_failed(short_error(error))
            else:
                enroll_start()

        def start():
            if finger in self.enrolled:
                # fprintd would reject the same finger as a duplicate otherwise.
                self.fp.call("DeleteEnrolledFinger", GLib.Variant("(s)", (finger,)), deleted)
            else:
                enroll_start()

        self.with_claim(token, start)

    def stop_enroll(self):
        self.reset_enroll_view()
        self.enroll_title.set_text(_("Stopped"))
        self.finish("EnrollStop", after=self.refresh)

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
            self.enroll_msg.set_text(_("Your finger is enrolled."))
            self.enroll_count.set_text("")
            self.try_button.show()
        else:
            self.enroll_msg.set_text(_(ENROLL_MSG.get(result, N_("Unknown error"))))
        if not done:
            return
        settings.log_attempt("enroll", result, "%d/%d" % (self.stage, self.stages))
        if result != "enroll-completed":
            self.enroll_art.set_progress(self.stage / max(1, self.stages), "bad")
            self.enroll_title.set_text(_("Enrolling failed"))
            self.enroll_count.set_text("")
        self.finish("EnrollStop", after=self.refresh)

    # -- settings ---------------------------------------------------------

    def on_delete_clicked(self, _button, finger):
        name = _(FINGER_NAMES.get(finger, finger))
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   message_type=Gtk.MessageType.QUESTION,
                                   buttons=Gtk.ButtonsType.NONE,
                                   text=_("Delete this fingerprint?"))
        dialog.format_secondary_text(
            _("%s can no longer be used until you enroll it again.") % name)
        dialog.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        dialog.add_button(_("_Delete"), Gtk.ResponseType.OK).get_style_context().add_class(
            "destructive-action")
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return

        token = self.begin("delete")

        def deleted(_value, error):
            if token != self.token:
                return
            self.finish(after=self.refresh)
            if error:
                self.error_dialog(short_error(error), _("Deleting failed"))

        self.with_claim(token, lambda: self.fp.call(
            "DeleteEnrolledFinger", GLib.Variant("(s)", (finger,)), deleted))

    def on_unlock_toggled(self, switch, _pspec):
        self.settings.set("lockscreen", "enabled", switch.get_active())
        if switch.get_active() and diagnostics.daemon_state() != "active":
            subprocess.run(["systemctl", "--user", "start", DAEMON], check=False)
        GLib.timeout_add(800, self.update_daemon_label)
        GLib.timeout_add(3000, self.update_daemon_label)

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
        dialog.add_buttons(_("_Cancel"), Gtk.ResponseType.CANCEL,
                           _("_Save"), Gtk.ResponseType.OK)
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_current_name("fingerprint-unlock-report.md")
        dialog.set_current_folder(os.path.expanduser("~"))
        path = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
        dialog.destroy()
        if not path:
            return
        try:
            text = diagnostics.report(self.fp)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            self.error_dialog(str(e), _("The report could not be saved"))
            return
        info = Gtk.MessageDialog(transient_for=self, modal=True,
                                 message_type=Gtk.MessageType.INFO,
                                 buttons=Gtk.ButtonsType.CLOSE,
                                 text=_("Report saved"))
        info.format_secondary_text(path)
        info.run()
        info.destroy()

    def on_key(self, _widget, event):
        ctrl = event.state & Gdk.ModifierType.CONTROL_MASK
        if ctrl and event.keyval in (Gdk.KEY_q, Gdk.KEY_w):
            self.close()
            return True
        return False

    def on_close(self, *_args):
        # fprintd also releases the sensor when we disconnect.
        if self.busy == "enroll":
            self.fp.call("EnrollStop", None, None)
        elif self.busy == "verify":
            self.fp.call("VerifyStop", None, None)
        if self.claimed:
            self.fp.call("Release", None, None)
        return False


class App(Gtk.Application):
    def __init__(self, show_diagnostics, page):
        super().__init__(application_id=APP_ID)
        self.show_diagnostics = show_diagnostics
        self.page = page

    def do_activate(self):
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        win = self.get_active_window() or Window(self, self.show_diagnostics, self.page)
        win.present()


def main(argv=None):
    i18n.init(settings.Settings().get("general", "language"))
    parser = argparse.ArgumentParser(description=_("Enroll, test and manage fingerprints."))
    parser.add_argument("--diagnostics", action="store_true",
                        help=_("show the Diagnostics page"))
    parser.add_argument("--page", choices=("test", "enroll", "manage", "diagnostics"),
                        help=_("open this page"))
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    page = args.page or os.environ.get("FINGERPRINT_UNLOCK_PAGE")
    show_diag = args.diagnostics or page == "diagnostics"
    return App(show_diag, page).run([sys.argv[0]])
