#!/usr/bin/env bash
# Verify a published GitHub release the way a user gets it: download every APK
# from the release page and check that it is complete, correctly signed,
# contains the right native code, and (with an emulator attached) installs and
# starts - both as a fresh install and as an update.
#
#   tools/verify_release.sh v2.4.0 [emulator-serial]     check a published release
#   tools/verify_release.sh --dir DIR 2.4.0 [serial]      check local APKs (used in CI
#                                                          before publishing)
#
# Needs: gh, Android SDK build-tools (apksigner, aapt2, zipalign), optional adb + emulator.
set -uo pipefail
LOCAL_DIR=""
if [ "${1:-}" = "--dir" ]; then
  LOCAL_DIR="${2:?usage: verify_release.sh --dir DIR VERSION}"
  TAG="v${3:?usage: verify_release.sh --dir DIR VERSION}"
  SERIAL="${4:-}"
else
  TAG="${1:?usage: verify_release.sh vX.Y.Z [emulator-serial]}"
  SERIAL="${2:-}"
fi
PIN_DIR="$(cd "$(dirname "$0")/.." && pwd)"
REPO="Hybrid9053/vdl"
PKG="org.vdlapp.vdl"
EXPECTED_CERT="ebb26f7a40b96203e240c9213bf31698fd47ec2c04ad94e6ad308761c4303941"
# The last PUBLISHED release and its versionCode (from its APKs). Android installs an
# update only over a lower versionCode, so every newer version must have a higher one.
# Update both values after publishing a release.
PREV_RELEASE="2.8.0"
PREV_VERSION_CODE=102420800
BT="${BUILD_TOOLS:-$(ls -d "$HOME"/Android/Sdk/build-tools/*/ 2>/dev/null | sort -V | tail -1)}"
VERSION="${TAG#v}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
FAIL=0
ok()   { printf '  \033[32mOK\033[0m   %s\n' "$*"; }
bad()  { printf '  \033[31mFAIL\033[0m %s\n' "$*"; FAIL=1; }

if [ -n "$LOCAL_DIR" ]; then
  echo "== Checking local APKs in $LOCAL_DIR"
  cp "$LOCAL_DIR"/*.apk "$WORK"/
  for f in "$WORK"/*.apk; do echo "$(basename "$f") $(stat -c %s "$f")"; done > "$WORK/sizes.txt"
  [ "$(ls "$WORK"/*.apk | wc -l)" -eq 4 ] || { echo "expected 4 APKs"; exit 1; }
else
  echo "== Downloading $TAG release assets from GitHub"
  for attempt in 1 2 3 4 5; do       # retry: slow or dropped connections are common
    gh release download "$TAG" -R "$REPO" -p '*.apk' -D "$WORK" --clobber && break
    echo "  download attempt $attempt failed, retrying..."; sleep 10
    [ "$attempt" = 5 ] && { echo "download failed"; exit 1; }
  done
  # name, size and GitHub's SHA-256 digest of every asset (digest "none" if GitHub has none)
  gh api "repos/$REPO/releases/tags/$TAG" --jq '.assets[]|.name+" "+(.size|tostring)+" "+(.digest//"none")' > "$WORK/sizes.txt" \
    || { echo "could not read the release's asset list"; exit 1; }
  [ "$(ls "$WORK"/*.apk | wc -l)" -eq 4 ] || { echo "expected 4 APKs in the release"; exit 1; }
fi

for apk in "$WORK"/*.apk; do
  name="$(basename "$apk")"
  echo "== $name"
  want_size="$(awk -v n="$name" '$1==n{print $2}' "$WORK/sizes.txt")"
  [ "$(stat -c %s "$apk")" = "$want_size" ] && ok "complete download ($want_size bytes)" || bad "size differs from GitHub ($want_size)"
  if [ -z "$LOCAL_DIR" ]; then
    # Published release: VDL's updater checks the APK against GitHub's digest, and skips
    # that check when an asset has none (v2.9.0 RC, case N7). So every published APK must
    # carry a valid digest that matches the file, or the release fails this audit.
    want_digest="$(awk -v n="$name" '$1==n{print $3}' "$WORK/sizes.txt")"
    have_digest="sha256:$(sha256sum "$apk" | cut -d' ' -f1)"
    if ! [[ "$want_digest" =~ ^sha256:[0-9a-f]{64}$ ]]; then
      bad "GitHub digest missing or malformed ('$want_digest')"
    elif [ "$want_digest" = "$have_digest" ]; then
      ok "GitHub SHA-256 digest present and matches the file"
    else
      bad "GitHub digest $want_digest does not match the file ($have_digest)"
    fi
  fi
  unzip -tq "$apk" >/dev/null 2>&1 && ok "valid zip archive" || bad "corrupt archive"
  "$BT/zipalign" -c -p 4 "$apk" >/dev/null 2>&1 && ok "zip-aligned" || bad "not zip-aligned"
  certs="$("$BT/apksigner" verify --print-certs "$apk" 2>/dev/null)"
  if [ $? -eq 0 ] && grep -q "$EXPECTED_CERT" <<<"$certs"; then ok "signature valid, release key"; else bad "signature invalid or wrong key"; fi
  badging="$("$BT/aapt2" dump badging "$apk" 2>/dev/null)"
  grep -q "package: name='$PKG'.*versionName='$VERSION'" <<<"$badging" && ok "package $PKG version $VERSION" || bad "package name/version wrong"
  grep -q "minSdkVersion:'24'" <<<"$badging" && ok "minimum Android 7.0 (API 24)" || bad "unexpected minSdk"
  # versionCode as the APK itself declares it (aapt2), never a value given to this script
  if [ "$VERSION" != "$PREV_RELEASE" ] && [ "$(printf '%s\n' "$PREV_RELEASE" "$VERSION" | sort -V | tail -1)" = "$VERSION" ]; then
    code="$(sed -nE "s/^package: .* versionCode='([0-9]+)'.*/\1/p" <<<"$badging")"
    if [[ "$code" =~ ^[0-9]+$ ]] && [ "$code" -gt "$PREV_VERSION_CODE" ]; then
      ok "versionCode $code is higher than v$PREV_RELEASE's $PREV_VERSION_CODE"
    else
      bad "versionCode '$code' is not higher than v$PREV_RELEASE's $PREV_VERSION_CODE (Android would refuse the update)"
    fi
  fi
  abis="$(grep native-code <<<"$badging" | sed "s/native-code: //; s/'//g")"
  case "$name" in
    *-all-devices.apk) expect="arm64-v8a armeabi-v7a x86_64" ;;
    *-arm64-v8a.apk)   expect="arm64-v8a" ;;
    *-armeabi-v7a.apk) expect="armeabi-v7a" ;;
    *-x86_64.apk)      expect="x86_64" ;;
    *)                 expect="?" ;;
  esac
  [ "$abis" = "$expect" ] && ok "native code: $abis" || bad "native code is '$abis', expected '$expect'"
  for abi in $abis; do
    for lib in libpybundle.so libpython3.14.so libmain.so libSDL2.so; do
      unzip -l "$apk" "lib/$abi/$lib" >/dev/null 2>&1 || bad "missing lib/$abi/$lib"
    done
  done
  [[ "$abis" == *arm64-v8a* ]] && { unzip -l "$apk" "lib/arm64-v8a/libaria2c.so" >/dev/null 2>&1 && ok "torrent engine (aria2) included" || bad "aria2 missing"; }
  app_files="$(unzip -p "$apk" assets/private.tar | gunzip 2>/dev/null | tar -t 2>/dev/null)"
  files="main.pyc vdl_core.pyc vdl_torrent.pyc android_muxer.pyc yt_dlp.zip"
  # the history database module exists since v2.6.0
  [ "$(printf '%s\n' 2.6.0 "$VERSION" | sort -V | head -1)" = 2.6.0 ] && files="$files vdl_store.pyc vdl_net.pyc vdl_ui.pyc vdl_files.pyc vdl_sense.pyc vdl_collect.pyc"
  # player, subtitles, Library pictures, older downloads: since v2.7.0
  [ "$(printf '%s\n' 2.7.0 "$VERSION" | sort -V | head -1)" = 2.7.0 ] && files="$files vdl_player.pyc vdl_subtitles.pyc vdl_thumbs.pyc vdl_legacy.pyc vdl_text.pyc vdl_notices.pyc vdl_update.pyc"
  # Android glue and Root's screen areas, moved out of main.py: since v2.9.0 (main.py cannot start without them)
  [ "$(printf '%s\n' 2.9.0 "$VERSION" | sort -V | head -1)" = 2.9.0 ] && files="$files vdl_android.pyc vdl_dialogs.pyc vdl_ctl_update.pyc vdl_ctl_subtitles.pyc vdl_ctl_collect.pyc vdl_ctl_downloads.pyc vdl_ctl_library.pyc vdl_i18n.pyc"
  for f in $files; do
    grep -qx "$f" <<<"$app_files" || bad "app file $f missing"
  done
  grep -qx "yt_dlp.zip" <<<"$app_files" && ok "app code + yt-dlp present"
  if [ "$(printf '%s\n' 2.7.0 "$VERSION" | sort -V | head -1)" = 2.7.0 ]; then    # in-app player (Media3)
    unzip -p "$apk" AndroidManifest.xml 2>/dev/null | LC_ALL=C grep -aq "V.d.l.P.l.a.y.e.r.A.c.t.i.v.i.t.y" \
      && ok "player screen declared" || bad "VdlPlayerActivity missing from the manifest"
  fi
  # Pinned build inputs (v2.9.0+ checkout; the v2.8.0 release was built with the
  # same values, so it is checked too). Run from the checkout the APK was built from.
  if [ -f "$PIN_DIR/tools/android-constraints.txt" ] && [ "$(printf '%s\n' 2.8.0 "$VERSION" | sort -V | head -1)" = 2.8.0 ]; then
    api="$(sed -nE 's/^android\.api *= *([0-9]+) *$/\1/p' "$PIN_DIR/buildozer.spec")"
    grep -q "targetSdkVersion:'$api'" <<<"$badging" && grep -q "compileSdkVersion='$api'" <<<"$badging" \
      && ok "target/compile SDK $api (buildozer.spec)" || bad "target/compile SDK is not $api"
    pins_out="$(python3 - "$apk" "$PIN_DIR" $abis <<'PY'
import io, re, sys, tarfile, zipfile
apk, pin_dir, abis = sys.argv[1], sys.argv[2], sys.argv[3:]
norm = lambda n: re.sub(r"[-_.]+", "-", n).lower()
want = {}
for line in open(f"{pin_dir}/tools/android-constraints.txt"):
    line = line.split("#")[0].strip()
    if line:
        name, ver = line.split("==")
        want[norm(name)] = ver
pins = dict(l.strip().split("=", 1) for l in open(f"{pin_dir}/tools/pins.env")
            if re.match(r"^[A-Z0-9_]+=", l))
problems = []
with zipfile.ZipFile(apk) as z:
    for abi in abis:
        with tarfile.open(fileobj=io.BytesIO(z.read(f"lib/{abi}/libpybundle.so"))) as t:
            found = {}
            for n in t.getnames():
                m = re.search(r"([^/]+)-([^-/]+)\.dist-info$", n)
                if m:
                    found[norm(m.group(1))] = m.group(2)
        for name, ver in found.items():
            if name in want and want[name] != ver:
                problems.append(f"{abi}: {name} {ver}, pinned {want[name]}")
        if not set(want) - {"chardet"} <= set(found):
            problems.append(f"{abi}: missing {sorted(set(want) - {'chardet'} - set(found))}")
    with tarfile.open(fileobj=io.BytesIO(z.read("assets/private.tar"))) as t:
        ytz = zipfile.ZipFile(io.BytesIO(t.extractfile("yt_dlp.zip").read()))
    if pins["YTDLP_VERSION"].encode() not in ytz.read("yt_dlp/version.pyc"):
        problems.append(f"yt_dlp.zip is not yt-dlp {pins['YTDLP_VERSION']}")
print("\n".join(problems) if problems else "OK")
PY
)"
    [ "$pins_out" = "OK" ] && ok "bundled Python packages and yt-dlp match the pins" || bad "pins: $pins_out"
  fi
  # Packaging guard (v2.9.0 RC): nothing from the build machine may leak into the APK.
  # A local 2.9.0 build carried the host's site-packages/bin/yt-dlp launcher and, in
  # the armeabi-v7a bundle, an x86-64 chardet library. Phones cannot use them.
  # Rejects: any file under a bin/ folder; any ELF file whose class/machine does not
  # match the CPU type it is packed for (lib/<abi>/*, lib/<abi>/libpybundle.so
  # members); any ELF in assets/private.tar (shared by all CPU types); a non-ELF file
  # in lib/<abi>/ other than libpybundle.so.
  pack_out="$(python3 - "$apk" $abis <<'PY'
import io, sys, tarfile, zipfile
apk, abis = sys.argv[1], sys.argv[2:]
WANT = {"arm64-v8a": (2, 183, "64-bit ARM"), "armeabi-v7a": (1, 40, "32-bit ARM"),
        "x86_64": (2, 62, "x86-64")}
def elf_kind(head):
    if head[:4] != b"\x7fELF" or len(head) < 20:
        return None
    order = "little" if head[5] == 1 else "big"
    return head[4], int.from_bytes(head[18:20], order)
def in_bin(path):
    return "bin" in path.strip("/").split("/")[:-1]
problems = []
def check_elf(where, head, abi):
    kind = elf_kind(head)
    if kind is None:
        return False
    if kind != WANT[abi][:2]:
        problems.append(f"{where}: ELF class/machine {kind}, not {WANT[abi][2]}")
    return True
with zipfile.ZipFile(apk) as z:
    # every lib/<abi>/ folder in the file, not only the declared ones
    present = {n.split("/")[1] for n in z.namelist() if n.startswith("lib/") and n.count("/") >= 2}
    for abi in sorted(set(abis) | present):
        if abi not in WANT:
            problems.append(f"unknown CPU type {abi}")
            continue
        for n in z.namelist():
            if n.startswith(f"lib/{abi}/") and not n.endswith("/") and n != f"lib/{abi}/libpybundle.so":
                if not check_elf(n, z.open(n).read(20), abi):
                    problems.append(f"{n}: not an ELF library")
        if f"lib/{abi}/libpybundle.so" not in z.namelist():
            problems.append(f"lib/{abi}/libpybundle.so missing")
            continue
        with tarfile.open(fileobj=io.BytesIO(z.read(f"lib/{abi}/libpybundle.so"))) as t:
            for m in t.getmembers():
                if not m.isfile():
                    continue
                where = f"lib/{abi}/libpybundle.so:{m.name}"
                if in_bin(m.name):
                    problems.append(f"{where}: host launcher/bin file")
                check_elf(where, t.extractfile(m).read(20), abi)
    with tarfile.open(fileobj=io.BytesIO(z.read("assets/private.tar"))) as t:
        for m in t.getmembers():
            if not m.isfile():
                continue
            where = f"assets/private.tar:{m.name}"
            if in_bin(m.name):
                problems.append(f"{where}: host launcher/bin file")
            if elf_kind(t.extractfile(m).read(20)):
                problems.append(f"{where}: ELF file in the CPU-independent app files")
print("\n".join(problems) if problems else "OK")
PY
)"
  [ "$pack_out" = "OK" ] && ok "packaging: no bin/ scripts, every ELF matches its CPU type" \
    || bad "packaging: $(head -5 <<<"$pack_out" | paste -sd ';' -)$( [ "$(wc -l <<<"$pack_out")" -gt 5 ] && echo " (+$(( $(wc -l <<<"$pack_out") - 5 )) more)")"
  for abi in $abis; do      # history database (v2.6+) needs Python's sqlite3 module
    bundle="$(unzip -p "$apk" "lib/$abi/libpybundle.so" | gunzip 2>/dev/null | tar -t 2>/dev/null)"
    grep -q "modules/_sqlite3\." <<<"$bundle" && unzip -l "$apk" "lib/$abi/libsqlite3.so" >/dev/null 2>&1 \
      || bad "sqlite3 missing for $abi"
  done
done

if [ -n "$SERIAL" ]; then
  E="adb -s $SERIAL"
  dev_abis="$($E shell getprop ro.product.cpu.abilist | tr -d '\r')"
  echo "== Install tests on $SERIAL ($dev_abis)"
  start_ok() {
    $E shell am force-stop "$PKG"; $E logcat -c
    $E shell monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
    for _ in $(seq 1 40); do
      $E logcat -d | grep -q "Android kivy bootstrap done" && break; sleep 1
    done
    sleep 8
    $E shell pidof "$PKG" >/dev/null && ! $E logcat -d | grep -qE "Traceback|FATAL EXCEPTION"
  }
  for apk in "$WORK"/*.apk; do
    name="$(basename "$apk")"
    [[ "$name" == *armeabi-v7a* && "$dev_abis" != *armeabi-v7a* ]] && { echo "  --   $name: skipped (device has no 32-bit ARM)"; continue; }
    $E uninstall "$PKG" >/dev/null 2>&1
    if $E install "$apk" >/dev/null 2>&1 && start_ok; then ok "$name: fresh install + app starts"; else bad "$name: fresh install or start failed"; fi
    if $E install -r "$apk" >/dev/null 2>&1 && start_ok; then ok "$name: install as update + app starts"; else bad "$name: update install failed"; fi
  done
fi

echo
[ $FAIL -eq 0 ] && echo "ALL CHECKS PASSED for $TAG" || echo "SOME CHECKS FAILED for $TAG"
exit $FAIL
