# Details

## PAM

- Profile: `/usr/share/pam-configs/fingerprint-unlock` (replaces fprintd's profile).
- Module: `pam_fingerprint_unlock.so`, prompt "Password or fingerprint", no time limit.
- Empty password: normal password prompt.
- Not used on login screens (LightDM, GDM, SDDM, console) and supported lock screens.
- Skipped for remote sessions, without a sensor or enrolled finger, or when the sensor is busy.
- Removing the package re-enables fprintd's profile if it was enabled.

## Lock screen

- Service: `fingerprint-unlock-daemon` (systemd user service).
- Supported: cinnamon-screensaver, mate-screensaver, xfce4-screensaver.
- Not used on GNOME and KDE. light-locker is not supported.
- Cinnamon indicator: `/usr/bin/cinnamon-screensaver` is diverted to a wrapper.
  Reinstall this package after installing Cinnamon.
- fprintd is restarted after resume (`/usr/lib/systemd/system-sleep/fingerprint-unlock`).

## Goodix 53xd

- Driver: [jsvdmeer/libfprint](https://github.com/jsvdmeer/libfprint).
- Not compatible with TOD drivers (`libfprint-2-tod1-*`).

## Files

- Settings: `~/.config/fingerprint-unlock/settings.ini`
- Attempt log (only with diagnostics on): `~/.local/state/fingerprint-unlock/attempts.log`
