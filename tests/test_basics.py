import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fingerprint_unlock import i18n, settings  # noqa: E402


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["XDG_CONFIG_HOME"] = self.tmp.name
        os.environ["XDG_STATE_HOME"] = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_and_roundtrip(self):
        s = settings.Settings()
        self.assertTrue(s.get_bool("lockscreen", "enabled"))
        self.assertEqual(s.get("general", "language"), "system")
        s.set("lockscreen", "enabled", False)
        self.assertFalse(settings.Settings().get_bool("lockscreen", "enabled"))

    def test_result_delay(self):
        s = settings.Settings()
        self.assertEqual(settings.result_delay_ms(s), 350)
        s.set("lockscreen", "result_delay", "off")
        self.assertEqual(settings.result_delay_ms(), 0)
        s.set("lockscreen", "result_delay", "rubbish")
        self.assertEqual(settings.result_delay_ms(), 350)

    def test_attempt_log(self):
        settings.Settings().set("diagnostics", "enabled", True)
        settings.log_attempt("test", "verify-match", "x")
        rows = settings.read_attempts()
        self.assertEqual(rows[-1][1:], ["test", "verify-match", "x"])

    def test_attempt_log_off_by_default(self):
        settings.log_attempt("test", "verify-match")
        self.assertEqual(settings.read_attempts(), [])

    def test_attempt_log_off(self):
        settings.Settings().set("diagnostics", "enabled", True)
        settings.Settings().set("diagnostics", "log_attempts", False)
        settings.log_attempt("test", "verify-match")
        self.assertEqual(settings.read_attempts(), [])


class I18nTest(unittest.TestCase):
    def test_dutch(self):
        i18n.init("nl")
        self.assertEqual(i18n._("Fingerprint"), "Vingerafdruk")
        self.assertEqual(i18n.ngettext("Recognized %(ok)d of %(n)d time (%(pct)d%%)",
                                       "Recognized %(ok)d of %(n)d times (%(pct)d%%)", 3)
                         % {"ok": 2, "n": 3, "pct": 67}, "2 van 3 keer herkend (67%)")

    def test_catalog_complete(self):
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out = subprocess.run(["msgattrib", "--untranslated", "--only-fuzzy", os.path.join(
            root, "po", "nl.po")], capture_output=True, text=True).stdout
        self.assertNotIn("msgid", out)
        out = subprocess.run(["msgattrib", "--untranslated", os.path.join(root, "po", "nl.po")],
                             capture_output=True, text=True).stdout
        self.assertNotIn('msgid "', out.replace('msgid ""', ""))

    def test_english_fallback(self):
        i18n.init("en")
        self.assertEqual(i18n._("Fingerprint"), "Fingerprint")


class RobustnessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["XDG_CONFIG_HOME"] = self.tmp.name
        os.environ["XDG_STATE_HOME"] = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_damaged_settings(self):
        path = settings.config_path()
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as f:
            f.write("[lockscreen]\nenabled = ja\n[[broken\n")
        s = settings.Settings()
        self.assertTrue(s.get_bool("lockscreen", "enabled"))
        with open(path, "w") as f:
            f.write("[lockscreen]\nenabled = ja\n")
        self.assertTrue(settings.Settings().get_bool("lockscreen", "enabled"))

    def test_private_files(self):
        s = settings.Settings()
        s.set("diagnostics", "enabled", True)
        settings.log_attempt("test", "verify-match")
        self.assertEqual(os.stat(settings.log_path()).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(settings.config_path()).st_mode & 0o777, 0o600)

    def test_redaction(self):
        from fingerprint_unlock import diagnostics
        import platform
        import pwd
        user = pwd.getpwuid(os.getuid()).pw_name
        text = "user %s on %s; libfprint stays" % (user, platform.node())
        out = diagnostics._redact(text)
        self.assertNotIn(user + " ", out)
        self.assertIn("libfprint stays", out)


if __name__ == "__main__":
    unittest.main()
