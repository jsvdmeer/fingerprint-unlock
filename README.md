# fingerprint-unlock

[![CI](https://github.com/jsvdmeer/fingerprint-unlock/actions/workflows/ci.yml/badge.svg)](https://github.com/jsvdmeer/fingerprint-unlock/actions/workflows/ci.yml)
[![License: GPL v2+](https://img.shields.io/badge/license-GPL--2.0%2B-blue)](LICENSE)

Fingerprint login for Linux Mint and Ubuntu.

## Features

- Unlock the lock screen with your finger
- Finger or password for sudo and password dialogs
- App to enroll, test and manage fingers
- Animated fingerprint on the Cinnamon lock screen
- Diagnostics: test series and a shareable report
- English and Dutch

## Install

Ubuntu 24.04 / Linux Mint 22:

```bash
sudo add-apt-repository ppa:jsvdmeer/fingerprint
sudo apt install fingerprint-unlock
```

Log out and back in. Open **Fingerprint** to enroll a finger.

Goodix 53xd (`27c6:538d`):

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

- [Details](docs/details.md)
- [Contributing](CONTRIBUTING.md)

## License

[GPL-2.0-or-later](LICENSE)
