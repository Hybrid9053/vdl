#!/usr/bin/env bash
# Build SIGNED release APKs locally with Docker (same steps as the GitHub workflow).
#
#   ./build-apk.sh                       uses ~/vdl-keys/keystore.properties
#   VDL_KEYS=/path/to/keystore.properties ./build-apk.sh
#
# keystore.properties must contain: storeFile, keyAlias, storePassword, keyPassword
# Output in dist/:
#   VDL-v<version>-arm64-v8a.apk     most phones (64-bit ARM)
#   VDL-v<version>-armeabi-v7a.apk   older 32-bit phones
#   VDL-v<version>-x86_64.apk        Intel devices / emulators
#   VDL-v<version>-all-devices.apk   one APK for everything (bigger)
# Every build input is pinned in tools/pins.env (see docs/BUILD.md).
set -euo pipefail
cd "$(dirname "$0")"
. tools/pins.env                  # BUILDOZER_IMAGE, ANDROID_BUILD_TOOLS, ...

PROPS="${VDL_KEYS:-$HOME/vdl-keys/keystore.properties}"
[ -f "$PROPS" ] || { echo "Signing config not found: $PROPS" >&2; exit 1; }
prop() { grep -E "^$1=" "$PROPS" | head -1 | cut -d= -f2-; }

STORE_FILE="$(prop storeFile)"
export P4A_RELEASE_KEYSTORE="/keys/$(basename "$STORE_FILE")"
export P4A_RELEASE_KEYALIAS="$(prop keyAlias)"
export P4A_RELEASE_KEYSTORE_PASSWD="$(prop storePassword)"
export P4A_RELEASE_KEYALIAS_PASSWD="$(prop keyPassword)"
VERSION="$(sed -nE 's/^__version__ = "(.*)"/\1/p' vdl_core.py)"

mkdir -p "$HOME/.buildozer" "$HOME/.gradle-vdl" dist
tools/prepare_android.sh
docker run --rm \
  -v "$HOME/.buildozer":/home/user/.buildozer \
  -v "$HOME/.gradle-vdl":/home/user/.gradle \
  -v "$PWD":/home/user/hostcwd \
  -v "$(dirname "$STORE_FILE")":/keys:ro \
  -e P4A_RELEASE_KEYSTORE -e P4A_RELEASE_KEYALIAS \
  -e P4A_RELEASE_KEYSTORE_PASSWD -e P4A_RELEASE_KEYALIAS_PASSWD \
  -e GRADLE_USER_HOME=/home/user/.gradle \
  -e PIP_CONSTRAINT=/home/user/hostcwd/tools/android-constraints.txt \
  "$BUILDOZER_IMAGE" android release
tools/check_build_env.sh "$HOME/.buildozer"

APK="$(ls -t bin/*-release.apk | head -1)"
cp "$APK" "dist/VDL-v$VERSION-all-devices.apk"

# Small per-CPU APKs, re-signed with the same key
BUILD_TOOLS="$HOME/.buildozer/android/platform/android-sdk/build-tools/$ANDROID_BUILD_TOOLS"
KS_PASS="$P4A_RELEASE_KEYSTORE_PASSWD" KEY_PASS="$P4A_RELEASE_KEYALIAS_PASSWD" \
  python3 tools/split_apk.py "dist/VDL-v$VERSION-all-devices.apk" dist "VDL-v$VERSION" \
    --build-tools "$BUILD_TOOLS" --keystore "$STORE_FILE" \
    --ks-pass env:KS_PASS --key-alias "$P4A_RELEASE_KEYALIAS" --key-pass env:KEY_PASS
ls -lh dist/VDL-v"$VERSION"-*.apk
