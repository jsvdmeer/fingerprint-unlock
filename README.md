# fingerprint-unlock

Enroll, test and manage fingerprints on Linux, and unlock the lock screen with
your finger **as soon as the screen is locked**, without moving the mouse first.

*Nederlands: zie [onder](#nederlands).*

- **App** (*Fingerprint* in the menu): step-by-step enrollment that tells you
  where to place your finger each time, a test page with a running score, and
  management of enrolled fingers.
- **Lock screen helper** (`fingerprint-unlock-daemon`): a per-user service. While
  your session is active and locked, it keeps the sensor listening through
  fprintd and unlocks the session (via logind) when your finger matches. Your
  password keeps working in the lock screen itself.
- **Diagnostics mode**: system and sensor information, test series for your
  enrolled finger and for another finger (recognition rate and false
  accepts), an attempt log, and a report you can attach to an issue.
- **Languages**: English and Dutch, following the system language (can be
  changed in the app). Translations are welcome, see `po/`.
- **Several users**: every user has their own fingers, settings and helper. The
  helper only uses the sensor while its own session is in the foreground.

Works with any sensor supported by [libfprint](https://fprint.freedesktop.org/)
and fprintd. For the Goodix 53xd (27c6:538d) see the
[libfprint fork](https://github.com/jsvdmeer/libfprint) with a correlation
matcher for that small sensor.

## Install

From the PPA (Ubuntu 24.04 / Linux Mint 22):

```bash
sudo add-apt-repository ppa:jsvdmeer/fingerprint
sudo apt install fingerprint-unlock
```

Or from source:

```bash
make
sudo make install
sudo pam-auth-update --package
systemctl --global enable fingerprint-unlock-daemon.service   # as root
```

### What it changes in PAM

The package ships a `pam-auth-update` profile that replaces fprintd's: the
fingerprint is used for `sudo`, polkit and other prompts, but **not** on the
login screen (so your keyring and encrypted home are unlocked with your
password) and not inside the lock screens (the helper does that, so the
password field is usable straight away).

## Supported lock screens

Cinnamon (cinnamon-screensaver), MATE, Xfce (xfce4-screensaver, light-locker)
and others that implement logind's `Unlock` and announce locking via a
`*.ScreenSaver.ActiveChanged` signal or logind's `LockedHint`. GNOME already
supports fingerprints in its own lock screen.

## Help support more sensors

See [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Nederlands

Vingerafdrukken inschrijven, testen en beheren, en het vergrendelscherm met je
vinger ontgrendelen **zodra het scherm vergrendeld is**, zonder eerst de muis
te bewegen.

- **App** (*Vingerafdruk* in het menu): inschrijven met aanwijzingen waar je je
  vinger steeds neerlegt, een testpagina met teller, en beheer van je vingers.
- **Vergrendelhulp**: luistert per gebruiker naar de sensor zolang je sessie
  vergrendeld is en ontgrendelt bij je vinger. Je wachtwoord blijft werken.
- **Diagnose**: systeem- en sensorinformatie, testreeksen, een logboek en een
  rapport om te delen in een issue.
- **Talen**: Engels en Nederlands, volgens de systeemtaal (aan te passen in de app).
