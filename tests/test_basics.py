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

    def test_attempt_log(self):
        settings.log_attempt("test", "verify-match", "x")
        rows = settings.read_attempts()
        self.assertEqual(rows[-1][1:], ["test", "verify-match", "x"])

    def test_attempt_log_off(self):
        settings.Settings().set("diagnostics", "log_attempts", False)
        settings.log_attempt("test", "verify-match")
        self.assertEqual(settings.read_attempts(), [])


class I18nTest(unittest.TestCase):
    def test_dutch(self):
        i18n.init("nl")
        self.assertEqual(i18n._("Fingerprint"), "Vingerafdruk")
        self.assertEqual(i18n.ngettext("%(ok)d of %(n)d time recognised (%(pct)d%%)",
                                       "%(ok)d of %(n)d times recognised (%(pct)d%%)", 3)
                         % {"ok": 2, "n": 3, "pct": 67}, "2 van 3 keer herkend (67%)")

    def test_english_fallback(self):
        i18n.init("en")
        self.assertEqual(i18n._("Fingerprint"), "Fingerprint")


if __name__ == "__main__":
    unittest.main()
