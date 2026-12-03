# fingerprint-unlock

[![CI](https://github.com/jsvdmeer/fingerprint-unlock/actions/workflows/ci.yml/badge.svg)](https://github.com/jsvdmeer/fingerprint-unlock/actions/workflows/ci.yml)
[![License: GPL v2+](https://img.shields.io/badge/license-GPL--2.0%2B-blue)](LICENSE)

Fingerprint login that just works on Linux Mint and Ubuntu.

## Features

- **Lock screen**: unlock with your finger right after locking, no need to move the mouse first.
- **sudo and password dialogs**: use your finger or type your password, whichever you like. No time limit.
- **App**: enroll with step-by-step guidance, test recognition, manage fingers.
- **Lock screen indicator** (Cinnamon): an animated fingerprint shows when your finger is read and recognized.
- **Diagnostics**: test series and a shareable report, to help support more sensors.
- English and Dutch, following the system language.

## Install

Ubuntu 24.04 / Linux Mint 22:

```bash
sudo add-apt-repository ppa:jsvdmeer/fingerprint
sudo apt install fingerprint-unlock
```

Log out and back in, then open **Fingerprint** from the menu to enroll a finger.

Goodix 53xd sensor (`27c6:538d`)? Also install the patched libfprint from the same PPA:

```bash
sudo apt install libfprint-2-2
```

## Build from source

```bash
sudo apt install build-essential debhelper gettext python3-gi gir1.2-gtk-3.0 \
    libpam0g-dev libsystemd-dev fprintd
make && make check
dpkg-buildpackage -us -uc -b
sudo apt install ../fingerprint-unlock_*.deb
```

## More

- [How it works](docs/details.md): PAM, lock screens, TOD drivers, privacy
- [Contributing](CONTRIBUTING.md): report your sensor, translations, development

## License

[GPL-2.0-or-later](LICENSE)
