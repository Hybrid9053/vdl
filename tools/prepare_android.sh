#!/usr/bin/env bash
# Prepare everything the Android build needs that is not stored in git:
#   1. python-for-android, pinned commit + fixes (tools/patch_p4a.sh)
#   2. aria2 for torrents                (official Android build, checksum verified)
#   3. yt_dlp.zip                        (pinned yt-dlp, checksum verified, compiled
#                                         with the build image's Python 3.14)
# Every version and checksum comes from tools/pins.env.
set -euo pipefail
cd "$(dirname "$0")/.."
. tools/pins.env                  # BUILDOZER_IMAGE, ARIA2_URL, ARIA2_SHA256, ...

tools/patch_p4a.sh

LIB="android_res/libs/arm64-v8a/libaria2c.so"
if [ ! -f "$LIB" ]; then
  tmp="$(mktemp -d)"
  curl -sSL -o "$tmp/aria2.zip" "$ARIA2_URL"
  echo "$ARIA2_SHA256  $tmp/aria2.zip" | sha256sum -c --quiet
  unzip -q "$tmp/aria2.zip" -d "$tmp"
  mkdir -p "$(dirname "$LIB")"
  cp "$tmp"/aria2-*/aria2c "$LIB"
  chmod 755 "$LIB"
  rm -rf "$tmp"
  echo "aria2 for Android: $LIB"
fi

# Compile yt-dlp with the build image's Python so the bytecode matches the app.
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$PWD":/w -w /w --entrypoint /home/user/.venv/bin/python3 \
  "$BUILDOZER_IMAGE" tools/make_ytdlp_zip.py yt_dlp.zip
