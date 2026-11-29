#!/usr/bin/env bash
# Prepare everything the Android build needs that is not stored in git:
#   1. python-for-android fixes          (tools/patch_p4a.sh)
#   2. aria2 for torrents                (official Android build, checksum verified)
#   3. yt_dlp.zip                        (newest yt-dlp, compiled with Python 3.14)
set -euo pipefail
cd "$(dirname "$0")/.."

tools/patch_p4a.sh

ARIA2_URL="https://github.com/aria2/aria2/releases/download/release-1.37.0/aria2-1.37.0-aarch64-linux-android-build1.zip"
ARIA2_SHA256="a22d18b621f06025926f581875b094e89899fda123a7d2286fe5841e1b4e13a1"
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
  kivy/buildozer tools/make_ytdlp_zip.py yt_dlp.zip
