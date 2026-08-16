# Kindle Monitor — macOS extra-display helper + Python client

SWIFTC ?= swiftc
CLANG ?= clang
BIN_DIR := bin
VDISPLAY := $(BIN_DIR)/kindle-vdisplay

.PHONY: all vdisplay clean

all: vdisplay

$(BIN_DIR):
	mkdir -p $(BIN_DIR)

vdisplay: $(VDISPLAY)

$(VDISPLAY): vdisplay.m | $(BIN_DIR)
	$(CLANG) -fobjc-arc -O2 \
		-framework Foundation \
		-framework CoreGraphics \
		-framework AppKit \
		-o $@ $<

clean:
	rm -f $(VDISPLAY)
