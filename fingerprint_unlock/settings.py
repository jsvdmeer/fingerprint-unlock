"""Per-user settings and the attempt log, both under the XDG base directories."""

import configparser
import os
import time

APP = "fingerprint-unlock"
MAX_LOG_LINES = 2000

DEFAULTS = {
    "general": {"language": "system"},
    "lockscreen": {"enabled": "true"},
    "diagnostics": {"enabled": "false", "log_attempts": "true", "debug": "false"},
}


def _xdg(var, fallback):
    return os.environ.get(var) or os.path.expanduser(fallback)


def config_path():
    return os.path.join(_xdg("XDG_CONFIG_HOME", "~/.config"), APP, "settings.ini")


def log_path():
    return os.path.join(_xdg("XDG_STATE_HOME", "~/.local/state"), APP, "attempts.log")


class Settings:
    def __init__(self):
        self.path = config_path()
        self.load()

    def load(self):
        self.parser = configparser.ConfigParser()
        self.parser.read_dict(DEFAULTS)
        self.parser.read(self.path)

    def get(self, section, key):
        return self.parser.get(section, key)

    def get_bool(self, section, key):
        return self.parser.getboolean(section, key, fallback=False)

    def set(self, section, key, value):
        if isinstance(value, bool):
            value = "true" if value else "false"
        self.parser.set(section, key, str(value))
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            self.parser.write(f)
        os.replace(tmp, self.path)


def log_attempt(source, result, detail=""):
    """Append one line: ISO time, source (lockscreen/test/enroll), result, detail."""
    if not Settings().get_bool("diagnostics", "log_attempts"):
        return
    path = log_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    line = "%s\t%s\t%s\t%s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), source, result, detail)
    with open(path, "a") as f:
        f.write(line)
    _trim(path)


def _trim(path):
    try:
        with open(path) as f:
            lines = f.readlines()
    except OSError:
        return
    if len(lines) > MAX_LOG_LINES * 1.2:
        with open(path, "w") as f:
            f.writelines(lines[-MAX_LOG_LINES:])


def read_attempts(limit=200):
    try:
        with open(log_path()) as f:
            lines = f.readlines()[-limit:]
    except OSError:
        return []
    rows = []
    for line in lines:
        parts = line.rstrip("\n").split("\t")
        if len(parts) >= 3:
            rows.append((parts + [""])[:4])
    return rows
