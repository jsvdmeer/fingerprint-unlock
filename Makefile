# fingerprint-unlock
PREFIX ?= /usr
DESTDIR ?=
PKGDIR = $(PREFIX)/share/fingerprint-unlock
LOCALEDIR = $(PREFIX)/share/locale
LANGS = $(shell cat po/LINGUAS)
PYFILES = $(wildcard fingerprint_unlock/*.py)
MULTIARCH ?= $(shell dpkg-architecture -qDEB_HOST_MULTIARCH 2>/dev/null || $(CC) -print-multiarch)
SECURITYDIR = $(PREFIX)/lib/$(MULTIARCH)/security
CC ?= cc
CFLAGS ?= -O2 -g
PAM_CFLAGS = -std=gnu11 -Wall -Wextra -fPIC -fvisibility=default -DLOCALEDIR=\"$(LOCALEDIR)\"
PAM_LIBS = -lpam -lsystemd -pthread

all: mo desktop pam

pam: build/pam_fingerprint_unlock.so

build/pam_fingerprint_unlock.so: pam/pam_fingerprint_unlock.c
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(PAM_CFLAGS) $(LDFLAGS) -shared -o $@ $< $(PAM_LIBS)

mo: $(foreach l,$(LANGS),build/locale/$(l)/LC_MESSAGES/fingerprint-unlock.mo)

build/locale/%/LC_MESSAGES/fingerprint-unlock.mo: po/%.po
	mkdir -p $(dir $@)
	msgfmt --check -o $@ $<

# Translated desktop file (Name/Comment from the catalogs).
desktop: build/fingerprint-unlock.desktop
build/fingerprint-unlock.desktop: data/fingerprint-unlock.desktop.in $(wildcard po/*.po)
	mkdir -p build
	msgfmt --desktop -d po --template $< -o $@

pot:
	xgettext --language=Python --keyword=_ --keyword=N_ --keyword=ngettext:1,2 \
		--from-code=UTF-8 --package-name=fingerprint-unlock \
		-o po/fingerprint-unlock.pot $(PYFILES)
	xgettext --join-existing --language=C --keyword=_ --from-code=UTF-8 \
		-o po/fingerprint-unlock.pot pam/pam_fingerprint_unlock.c
	xgettext --join-existing -o po/fingerprint-unlock.pot data/fingerprint-unlock.desktop.in
	for l in $(LANGS); do msgmerge --update --backup=none po/$$l.po po/fingerprint-unlock.pot; done

check:
	python3 -m unittest discover -s tests -v

install: all
	install -d $(DESTDIR)$(PKGDIR)/fingerprint_unlock
	install -m 0644 $(PYFILES) $(DESTDIR)$(PKGDIR)/fingerprint_unlock/
	install -D -m 0755 bin/fingerprint-unlock $(DESTDIR)$(PREFIX)/bin/fingerprint-unlock
	install -D -m 0755 bin/fingerprint-unlock-daemon $(DESTDIR)$(PREFIX)/bin/fingerprint-unlock-daemon
	install -D -m 0644 build/fingerprint-unlock.desktop $(DESTDIR)$(PREFIX)/share/applications/io.github.fingerprint_unlock.desktop
	install -D -m 0644 data/fingerprint-unlock-daemon.service $(DESTDIR)$(PREFIX)/lib/systemd/user/fingerprint-unlock-daemon.service
	install -D -m 0644 data/fingerprint-unlock.pam-config $(DESTDIR)$(PREFIX)/share/pam-configs/fingerprint-unlock
	install -D -m 0644 data/screensaver-hook/sitecustomize.py $(DESTDIR)$(PKGDIR)/screensaver-hook/sitecustomize.py
	install -D -m 0755 data/cinnamon-screensaver-wrapper $(DESTDIR)$(PREFIX)/libexec/fingerprint-unlock/cinnamon-screensaver
	install -D -m 0755 data/fingerprint-unlock.sleep $(DESTDIR)$(PREFIX)/lib/systemd/system-sleep/fingerprint-unlock
	install -D -m 0644 build/pam_fingerprint_unlock.so $(DESTDIR)$(SECURITYDIR)/pam_fingerprint_unlock.so
	for l in $(LANGS); do install -D -m 0644 build/locale/$$l/LC_MESSAGES/fingerprint-unlock.mo \
		$(DESTDIR)$(LOCALEDIR)/$$l/LC_MESSAGES/fingerprint-unlock.mo; done

clean:
	rm -rf build fingerprint_unlock/__pycache__ tests/__pycache__

.PHONY: all mo desktop pam pot check install clean
