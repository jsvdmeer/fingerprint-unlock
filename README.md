# fingerprint-unlock

Enroll, test and manage fingerprints on Linux, and unlock the lock screen with
your finger **as soon as the screen is locked**, without moving the mouse first.

*Nederlands: zie [onder](#nederlands).*

- **App** (*Fingerprint* in the menu): step-by-step enrollment that tells you
  where to place your finger each time, a test page with a running score, and
  management of enrolled fingers.
- **Password or fingerprint** (`pam_fingerprint_unlock.so`): `sudo` and
  authentication dialogs ask "Password or fingerprint", wait for your finger
  without a time limit, and let you type your password at any moment instead.
  Press Enter on an empty prompt to get the plain password prompt.
- **Lock screen helper** (`fingerprint-unlock-daemon`): a per-user service. While
  your session is active and locked, it keeps the sensor listening through
  fprintd and unlocks the session (via logind) when your finger matches. Your
  password keeps working in the lock screen itself.
- **Diagnostics mode** (switch it on under *Settings*): system and sensor
  information, test series for your enrolled finger and for another finger
  (recognition rate and false accepts), a log of attempts (only kept while
  diagnostics are on), and a report you can attach to an issue.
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

The lock screen helper starts the next time you log in.

The PPA also contains a libfprint with a driver for the Goodix 53xd sensor
(`sudo apt install libfprint-2-2` to get it). **Do not install that libfprint
if your sensor uses a proprietary "TOD" driver** (some Dell and Lenovo
laptops, packages named `libfprint-2-tod1-*`): it does not load TOD drivers.
fingerprint-unlock itself works with Ubuntu's own libfprint.

Or from source:

```bash
make
sudo make install
sudo pam-auth-update --package
systemctl --global enable fingerprint-unlock-daemon.service   # as root
```

### What it changes in PAM

The package ships a `pam-auth-update` profile that replaces fprintd's: the
fingerprint (or password) is used for `sudo`, polkit and other prompts through
`pam_fingerprint_unlock.so`, but **not** on the
login screens (LightDM, GDM, SDDM and the text console, so your keyring and
encrypted home are unlocked with your password) and not inside the supported
lock screens (the helper does that, so the password field is usable straight
away). Removing the package switches fprintd's own profile back on if it was
on before.

The PAM module steps aside (straight to the normal password prompt) for remote
sessions, when there is no sensor or no enrolled finger, or when the sensor is
in use. After resume from suspend fprintd is restarted
(`/usr/lib/systemd/system-sleep/fingerprint-unlock`), because USB sensors are
reset during suspend and fprintd can otherwise keep them marked as open.

## Lock screen indicator

On Cinnamon the unlock dialog shows an animated fingerprint with "Fingerprint
or password": it breathes while listening, lights up while your finger is
read, turns green with a check mark when recognized (the screen unlocks a
moment later) and red when not. Touching the sensor while the lock screen is
dark wakes the dialog.

This works by starting cinnamon-screensaver through a small wrapper
(`dpkg-divert` of `/usr/bin/cinnamon-screensaver`) that loads the indicator
into its unlock dialog. If the dialog cannot be extended (e.g. after a big
cinnamon-screensaver change), the lock screen simply works as before. If you
install Cinnamon after this package, reinstall fingerprint-unlock to get the
indicator.

## Supported lock screens

Cinnamon (cinnamon-screensaver), MATE (mate-screensaver) and Xfce
(xfce4-screensaver). GNOME and KDE support fingerprints in their own lock
screens and are left alone. light-locker is not supported: it switches to the
login screen, where the fingerprint is not used on purpose.

## Help support more sensors

See [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Nederlands

Vingerafdrukken inschrijven, testen en beheren, en het vergrendelscherm met je
vinger ontgrendelen **zodra het scherm vergrendeld is**, zonder eerst de muis
te bewegen.

- **Wachtwoord of vingerafdruk**: sudo en wachtwoordvensters vragen
  "Wachtwoord of vingerafdruk", wachten zonder tijdslimiet op je vinger en je
  kunt altijd je wachtwoord typen.
- **App** (*Vingerafdruk* in het menu): inschrijven met aanwijzingen waar je je
  vinger steeds neerlegt, een testpagina met teller, en je vingers beheren
  onder *Instellingen*.
- **Vergrendelhulp**: luistert per gebruiker naar de sensor zolang je sessie
  vergrendeld is en ontgrendelt bij je vinger. Je wachtwoord blijft werken.
- **Diagnose** (aan te zetten onder *Instellingen*): systeem- en
  sensorinformatie, testreeksen, een logboek en een rapport om te delen in een
  melding (issue).
- **Let op**: installeer de libfprint uit de PPA niet als je sensor een
  gesloten "TOD"-driver gebruikt (sommige Dell- en Lenovo-laptops).
- **Talen**: Engels en Nederlands, volgens de systeemtaal (aan te passen in de app).
