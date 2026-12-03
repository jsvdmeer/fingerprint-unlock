# Contributing

## Report your sensor

1. **Fingerprint** → **Settings** → switch on **Diagnostics**.
2. **Diagnostics** → run a test series with the enrolled finger and with another finger.
3. **Save report…**, check it, attach it to an issue with your laptop model.

User and host names are removed from the report.

## Unsupported sensor

New drivers go into [libfprint](https://fprint.freedesktop.org/supported-devices.html). Include:

- `lsusb -v -d <vendor>:<product>`
- whether the sensor works on Windows

Goodix 53xd: `GOODIX53XD_DUMP_DIR=<dir>` dumps raw frames, `GOODIX53XD_MATCH_THRESHOLD` sets the threshold.

## Translations

```bash
msginit -i po/fingerprint-unlock.pot -l <lang> -o po/<lang>.po
```

Add the code to `po/LINGUAS` and `LANGUAGES` in `fingerprint_unlock/i18n.py`.
Run `make pot` after changing strings.

## Development

```bash
make
make check
bin/fingerprint-unlock --diagnostics
bin/fingerprint-unlock-daemon --debug
```
