# Contributing

## Report how well your sensor works

1. Open the app, go to **Settings** and switch on **Diagnostics**.
2. On the **Diagnostics** page run a test series with your **enrolled finger**
   and one with **another finger** (place the finger a bit differently each time).
   Results are kept in the log of attempts, so you can save the report later.
3. Click **Save report…**, check the file, and attach it to an issue together
   with the name of your laptop.

The report contains system information (distribution, kernel, desktop), the USB
IDs of fingerprint sensors, the libfprint and fprintd versions, your test
results, recent attempts and the last lines of the helper and fprintd logs.
Your user and host name are replaced by `<user>` and `<host>`.

## Sensor not supported by libfprint?

Check the [libfprint supported devices](https://fprint.freedesktop.org/supported-devices.html)
and the unsupported list. A new driver goes into libfprint, not into this
project. Useful information for driver work:

- `lsusb -v -d <vendor>:<product>` (descriptors and endpoints),
- whether Windows works with the sensor (then a USB capture of the Windows
  driver is the starting point),
- for the Goodix 53xd driver in the libfprint fork: raw frames can be dumped
  with `GOODIX53XD_DUMP_DIR=<private dir>` and the matcher tuned with
  `GOODIX53XD_MATCH_THRESHOLD`, see that repository.

## Translations

Strings are in (American) English in the code. Add a language with
`msginit -i po/fingerprint-unlock.pot -l <lang> -o po/<lang>.po`, translate it,
and add the code to `po/LINGUAS` and to `LANGUAGES` in
`fingerprint_unlock/i18n.py`.
After changing strings in the code run `make pot`.

## Development

```bash
make            # build translations and the desktop file
make check      # unit tests
bin/fingerprint-unlock --diagnostics
bin/fingerprint-unlock-daemon --debug
```
