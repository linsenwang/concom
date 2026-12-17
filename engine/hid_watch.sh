#!/bin/sh
# Both Hammerspoon and the engine can start simultaneously. Publish only a complete build.
set -eu
cd "$(dirname "$0")"
tool=__pycache__/hid_watch
if [ ! -x "$tool" ] || [ hid_watch.m -nt "$tool" ]; then
    mkdir -p __pycache__
    /usr/bin/xcode-select -p >/dev/null 2>&1 || exit 1
    tmp=$(mktemp "$tool.XXXXXX")
    trap 'rm -f "$tmp"' EXIT
    /usr/bin/clang -O2 -fobjc-arc -framework Foundation -framework IOKit hid_watch.m -o "$tmp"
    mv -f "$tmp" "$tool"
fi
exec "$tool" "$@"
