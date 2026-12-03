#!/usr/bin/env bash
# Refuse an APK built with anything but the pinned build inputs.
#
#   tools/check_build_env.sh [BUILDOZER_HOME]      (default: ~/.buildozer)
#
# Run right after "buildozer android release" (build-apk.sh and the release
# workflow do), before the APK is split, signed again or published. Checks:
#   - python-for-android is the pinned commit          (tools/pins.env)
#   - the Android SDK build-tools p4a used are the pinned ones. buildozer always
#     installs the newest build-tools and p4a always uses the newest installed,
#     so a newer one appearing in the SDK must stop the release.
#   - the SDK platform and the NDK are the ones buildozer.spec names
set -euo pipefail
cd "$(dirname "$0")/.."
. tools/pins.env
BZ="${1:-$HOME/.buildozer}"
SDK="$BZ/android/platform/android-sdk"
FAIL=0
spec() { sed -nE "s/^$1 *= *([^ ]+) *$/\1/p" buildozer.spec | head -1; }
ok()  { echo "  OK   $*"; }
bad() { echo "  FAIL $*" >&2; FAIL=1; }

echo "== Build inputs (pins: tools/pins.env, buildozer.spec)"
P4A_DIR="${P4A_DIR:-.buildozer/android/platform/python-for-android}"
P4A_HEAD="$(git -C "$P4A_DIR" rev-parse HEAD 2>/dev/null || echo none)"
[ "$P4A_HEAD" = "$P4A_COMMIT" ] && ok "python-for-android $P4A_HEAD" || bad "python-for-android is $P4A_HEAD, pinned $P4A_COMMIT"

newest="$(ls "$SDK/build-tools" 2>/dev/null | sort -V | tail -1)"
[ "$newest" = "$ANDROID_BUILD_TOOLS" ] && ok "build-tools $newest (newest installed = the one p4a used)" \
  || bad "newest build-tools in $SDK is '$newest', pinned $ANDROID_BUILD_TOOLS"

api="$(spec android.api)"
[ -n "$api" ] && [ -d "$SDK/platforms/android-$api" ] && ok "SDK platform android-$api" || bad "SDK platform android-$api missing"

ndk="$(spec android.ndk)"
[ -n "$ndk" ] && [ -d "$BZ/android/platform/android-ndk-r$ndk" ] && ok "NDK r$ndk" || bad "NDK r$ndk missing"

[ $FAIL -eq 0 ] || { echo "Build inputs differ from the pins: refusing this APK." >&2; exit 1; }
