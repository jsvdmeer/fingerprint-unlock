"""Per-user settings and the attempt log, both under the XDG base directories.

Both are best effort: a damaged settings file falls back to the defaults and
a failing log never breaks the caller.
"""

import configparser
import fcntl
import os
import sys
import tempfile
import time

APP = "fingerprint-unlock"
MAX_LOG_LINES = 2000
TRIM_AT_BYTES = 256 * 1024

DEFAULTS = {
    "general": {"language": "system"},
    # result_delay: how long "recognized" shows before the screen unlocks.
    "lockscreen": {"enabled": "true", "result_delay": "short"},
    # The attempt log is only kept while diagnostics are switched on.
    "diagnostics": {"enabled": "false", "log_attempts": "true", "debug": "false"},
}


def _xdg(var, fallback):
    return os.environ.get(var) or os.path.expanduser(fallback)


def config_path():
    return os.path.join(_xdg("XDG_CONFIG_HOME", "~/.config"), APP, "settings.ini")


def log_path():
    return os.path.join(_xdg("XDG_STATE_HOME", "~/.local/state"), APP, "attempts.log")


def _warn(*args):
    print("fingerprint-unlock:", *args, file=sys.stderr)


class Settings:
    def __init__(self):
        self.path = config_path()
        self.load()

    def load(self):
        self.parser = configparser.ConfigParser()
        self.parser.read_dict(DEFAULTS)
        try:
            self.parser.read(self.path, encoding="utf-8")
        except (configparser.Error, UnicodeError, OSError) as e:
            _warn("ignoring damaged settings file %s: %s" % (self.path, e))
            self.parser = configparser.ConfigParser()
            self.parser.read_dict(DEFAULTS)

    def get(self, section, key):
        try:
            return self.parser.get(section, key)
        except configparser.Error:
            return DEFAULTS.get(section, {}).get(key, "")

    def get_bool(self, section, key):
        try:
            return self.parser.getboolean(section, key)
        except (configparser.Error, ValueError):
            return DEFAULTS.get(section, {}).get(key) == "true"

    def set(self, section, key, value):
        if isinstance(value, bool):
            value = "true" if value else "false"
        # Re-read first so a change made elsewhere meanwhile is not lost.
        self.load()
        if not self.parser.has_section(section):
            self.parser.add_section(section)
        self.parser.set(section, key, str(value))
        directory = os.path.dirname(self.path)
        os.makedirs(directory, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".settings-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                self.parser.write(f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


RESULT_DELAYS_MS = {"off": 0, "short": 350, "normal": 700}


def result_delay_ms(s=None):
    s = s or Settings()
    return RESULT_DELAYS_MS.get(s.get("lockscreen", "result_delay"), RESULT_DELAYS_MS["short"])


def logging_enabled():
    s = Settings()
    return s.get_bool("diagnostics", "enabled") and s.get_bool("diagnostics", "log_attempts")


def log_attempt(source, result, detail=""):
    """Append one line: ISO time, source, result, detail. Never raises."""
    try:
        if not logging_enabled():
            return
        path = log_path()
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        line = "%s\t%s\t%s\t%s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), source, result, detail)
        # Private: the log shows when the screen was unlocked.
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(line)
            f.flush()
            if f.tell() > TRIM_AT_BYTES:
                _trim(path)
    except Exception as e:  # noqa: BLE001 - logging must never break the caller
        _warn("could not write attempt log:", e)


def _trim(path):
    """Keep the last MAX_LOG_LINES lines (called with the log locked)."""
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()[-MAX_LOG_LINES:]
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".attempts-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.writelines(lines)
    os.replace(tmp, path)


def read_attempts(limit=200):
    try:
        with open(log_path(), encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-limit:]
    except OSError:
        return []
    rows = []
    for line in lines:
        parts = line.rstrip("\n").split("\t")
        if len(parts) >= 3:
            rows.append((parts + [""])[:4])
    return rows
