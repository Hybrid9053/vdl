#!/usr/bin/env bash
# Build a SIGNED release APK locally with Docker (same as the GitHub workflow).
#
#   ./build-apk.sh                       uses ~/vdl-keys/keystore.properties
#   VDL_KEYS=/path/to/keystore.properties ./build-apk.sh
#
# keystore.properties must contain: storeFile, keyAlias, storePassword, keyPassword
# Output: dist/VDL-v<version>.apk
set -euo pipefail
cd "$(dirname "$0")"

PROPS="${VDL_KEYS:-$HOME/vdl-keys/keystore.properties}"
[ -f "$PROPS" ] || { echo "Signing config not found: $PROPS" >&2; exit 1; }
prop() { grep -E "^$1=" "$PROPS" | head -1 | cut -d= -f2-; }

STORE_FILE="$(prop storeFile)"
export P4A_RELEASE_KEYSTORE="/keys/$(basename "$STORE_FILE")"
export P4A_RELEASE_KEYALIAS="$(prop keyAlias)"
export P4A_RELEASE_KEYSTORE_PASSWD="$(prop storePassword)"
export P4A_RELEASE_KEYALIAS_PASSWD="$(prop keyPassword)"
VERSION="$(sed -nE 's/^__version__ = "(.*)"/\1/p' vdl_core.py)"

mkdir -p "$HOME/.buildozer" dist
tools/patch_p4a.sh
docker run --rm \
  -v "$HOME/.buildozer":/home/user/.buildozer \
  -v "$PWD":/home/user/hostcwd \
  -v "$(dirname "$STORE_FILE")":/keys:ro \
  -e P4A_RELEASE_KEYSTORE -e P4A_RELEASE_KEYALIAS \
  -e P4A_RELEASE_KEYSTORE_PASSWD -e P4A_RELEASE_KEYALIAS_PASSWD \
  kivy/buildozer android release

APK="$(ls -t bin/*-release.apk | head -1)"
cp "$APK" "dist/VDL-v$VERSION.apk"
echo "Signed APK: dist/VDL-v$VERSION.apk"
