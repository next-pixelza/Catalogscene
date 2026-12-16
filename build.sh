#!/bin/sh
# Builds MarketForge for macOS/Linux. Output in dist/ and release/
set -e
python3 -m pip install -r requirements-desktop.txt
python3 -m PyInstaller --noconfirm marketforge.spec
mkdir -p release
if [ "$(uname)" = Darwin ]; then ditto -c -k --keepParent dist/MarketForge.app release/MarketForge-mac.zip
else tar -czf release/MarketForge-linux.tar.gz -C dist MarketForge; fi
