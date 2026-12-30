PREFIX  ?= /usr
DESTDIR ?=
ROOT    := $(DESTDIR)$(PREFIX)
LIBDIR  := $(ROOT)/lib/burn-control
APP     := org.burncontrol.BurnControl

.PHONY: install uninstall run test lint types icons

install:
	install -Dm644 -t $(LIBDIR)/burncontrol burncontrol/*.py burncontrol/style.css
	install -Dm644 -t $(LIBDIR)/burncontrol/i18n burncontrol/i18n/*.json
	install -Dm644 -t $(LIBDIR)/data/icons data/icons/*.svg
	install -Dm755 bin/burn-control $(ROOT)/bin/burn-control
	install -Dm644 data/$(APP).desktop $(ROOT)/share/applications/$(APP).desktop
	install -Dm644 data/$(APP).svg $(ROOT)/share/icons/hicolor/scalable/apps/$(APP).svg

uninstall:
	rm -rf $(LIBDIR)
	rm -f $(ROOT)/bin/burn-control $(ROOT)/share/applications/$(APP).desktop \
	      $(ROOT)/share/icons/hicolor/scalable/apps/$(APP).svg

run:
	./bin/burn-control

test:
	python3 -m unittest discover -s tests

lint:
	uvx ruff check .

types:
	uvx --with pygobject-stubs mypy

icons:
	python3 tools/make-icons.py
