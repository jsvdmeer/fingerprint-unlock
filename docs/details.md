# Details

## PAM

The package ships a `pam-auth-update` profile that replaces fprintd's. It uses
`pam_fingerprint_unlock.so` for sudo, polkit and other prompts: the password
prompt ("Password or fingerprint") is shown straight away while fprintd waits
for the finger, without a time limit. A typed password goes to `pam_unix`;
an empty one gives the normal password prompt.

The fingerprint is not used on login screens (LightDM, GDM, SDDM, text
console), so the keyring and an encrypted home are unlocked with the password,
and not inside the supported lock screens, where the helper below does it.

The module steps aside for remote sessions, without a sensor or enrolled
finger, or when the sensor is in use. Removing the package switches fprintd's
own profile back on if it was on before.

## Lock screen

`fingerprint-unlock-daemon` (systemd user service) keeps the sensor listening
while your session is active and locked, and asks logind to unlock it when the
finger matches. Supported: cinnamon-screensaver, mate-screensaver,
xfce4-screensaver. GNOME and KDE have fingerprint support in their own lock
screens and are left alone; light-locker is not supported.

On Cinnamon the unlock dialog shows an animated fingerprint. This works by
starting cinnamon-screensaver through a small wrapper (`dpkg-divert` of
`/usr/bin/cinnamon-screensaver`); if the dialog cannot be extended the lock
screen works as before. If you install Cinnamon later, reinstall this package.

After resume from suspend fprintd is restarted
(`/usr/lib/systemd/system-sleep/fingerprint-unlock`): USB sensors are reset
during suspend and fprintd can otherwise keep them marked as open.

## Goodix 53xd and TOD drivers

The PPA also has a libfprint with a driver for the Goodix 53xd (27c6:538d),
see [jsvdmeer/libfprint](https://github.com/jsvdmeer/libfprint). It does not
load proprietary "TOD" drivers (`libfprint-2-tod1-*`, some Dell and Lenovo
laptops); apt asks before removing `libfprint-2-tod1`. fingerprint-unlock works
with Ubuntu's own libfprint as well.

## Settings and privacy

Settings are per user in `~/.config/fingerprint-unlock/settings.ini`. The
attempt log (`~/.local/state/fingerprint-unlock/attempts.log`) is only kept
while diagnostics are switched on. Both files are private (0600).
