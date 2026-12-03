#!/usr/bin/env bash
# Prepare python-for-android for VDL's multi-architecture APK build.
# Buildozer reuses an existing checkout as long as the URL/branch match, so we
# clone it ourselves (if needed) and patch it before running buildozer.
#
# Fix 1 - build venv: when one APK is built for several CPU types, p4a
#   re-creates its venv on top of the previous one, leaving a broken pip:
#     ImportError: cannot import name 'capture_logging' ...
#   -> create the venv with --clear.
#
# Fix 2 - Android wheels: p4a resolves dependencies for the Android platform
#   (e.g. charset_normalizer-...-android_24_arm64_v8a.whl) but installs them
#   without the platform tags, so pip refuses them:
#     ERROR: ...android_24_arm64_v8a.whl is not a supported wheel on this platform.
#   -> pass the same --platform tags to the install step.
#
# Fix 3 - background downloads (see below).
# Fix 4 - links shared while VDL is still starting (see below).
# Fix 5 - in-app player screen (see below).
set -euo pipefail
cd "$(dirname "$0")/.."

. tools/pins.env                              # P4A_URL, P4A_COMMIT

# python-for-android at exactly the pinned commit (tools/pins.env). It is checked
# out as a local branch "master" with origin = P4A_URL, which is what buildozer
# expects (default p4a.url/p4a.branch), so buildozer reuses it and never pulls.
# (buildozer's own p4a.commit option is NOT used: it runs "git reset --hard",
# which would throw away the fixes below.)
P4A_DIR=".buildozer/android/platform/python-for-android"
if [ ! -d "$P4A_DIR/.git" ]; then
  mkdir -p "$P4A_DIR"
  git -C "$P4A_DIR" init -q
  git -C "$P4A_DIR" remote add origin "$P4A_URL"
  git -C "$P4A_DIR" fetch -q --depth 1 origin "$P4A_COMMIT"
  git -C "$P4A_DIR" checkout -q -b master FETCH_HEAD
fi
P4A_HEAD="$(git -C "$P4A_DIR" rev-parse HEAD)"
P4A_ORIGIN="$(git -C "$P4A_DIR" config --get remote.origin.url)"
if [ "$P4A_HEAD" != "$P4A_COMMIT" ] || [ "$P4A_ORIGIN" != "$P4A_URL" ]; then
  echo "python-for-android in $P4A_DIR is $P4A_HEAD from $P4A_ORIGIN," >&2
  echo "but tools/pins.env pins $P4A_COMMIT from $P4A_URL." >&2
  echo "Delete $P4A_DIR (it is re-created at the pinned commit) and run again." >&2
  exit 1
fi
echo "python-for-android: $P4A_HEAD (pinned)"

python3 - "$P4A_DIR/pythonforandroid/build.py" <<'PY'
import sys

path = sys.argv[1]
src = open(path).read()

fixes = [
    ("venv --clear",
     "shprint(host_python, '-m', 'venv', 'venv')",
     "shprint(host_python, '-m', 'venv', '--clear', 'venv')"),
    ("android wheel platform tags",
     """                "install -v --target '{0}' --no-deps -r requirements.txt"
            ).format(ctx.get_site_packages_dir(arch).replace("'", "'\\"'\\"'")),""",
     """                "install -v --target '{0}' --no-deps -r requirements.txt {1}"
            ).format(ctx.get_site_packages_dir(arch).replace("'", "'\\"'\\"'"),
                     " ".join("--platform=" + t for t in
                              PyProjectRecipe.get_wheel_platform_tags(arch.arch, ctx))),  # vdl-patch"""),
]

changed = False
for name, old, new in fixes:
    if new in src:
        print(f"p4a fix already applied: {name}")
    elif old in src:
        src = src.replace(old, new)
        changed = True
        print(f"p4a fix applied: {name}")
    else:
        print(f"p4a fix NOT applied (upstream code changed): {name}", file=sys.stderr)
if changed:
    open(path, "w").write(src)
PY

# Fix 3 - background downloads: declare VDL's foreground service (Java source in
#   android_res/java) inside the app's own process, typed "dataSync" as Android 14+
#   requires. Buildozer has no option for this, so it goes into the manifest template.
# The template is patched in the p4a source AND in any existing build ("dist")
# folder, because p4a keeps reusing the copy it made there.
shopt -s nullglob
python3 - "$P4A_DIR/pythonforandroid/bootstraps/_sdl_common/build/templates/AndroidManifest.tmpl.xml" \
  .buildozer/android/platform/build-*/dists/*/templates/AndroidManifest.tmpl.xml <<'PY'
import sys

marker = "{% for name in native_services %}"
service = """{% if args.package == "org.vdlapp.vdl" %}
        <service android:name="org.vdlapp.vdl.VdlDownloadService"
                 android:foregroundServiceType="dataSync"
                 android:exported="false" />
        {% endif %}
        """
for path in sys.argv[1:]:
    src = open(path).read()
    if "org.vdlapp.vdl.VdlDownloadService" in src:
        print(f"p4a fix already applied: VDL download service ({path.split('/')[-4]})")
    elif marker in src:
        open(path, "w").write(src.replace(marker, service + marker, 1))
        print(f"p4a fix applied: VDL download service ({path.split('/')[-4]})")
    else:
        print(f"p4a fix NOT applied (upstream code changed): VDL download service ({path})", file=sys.stderr)
PY

# Fix 4 - links shared while VDL is still starting: p4a's PythonActivity drops
#   onNewIntent() when no Python listener is registered yet (the app was opened
#   but Python had not finished starting), so the shared link was lost.
#   -> remember it with setIntent(); VDL reads getIntent() when it starts.
python3 - "$P4A_DIR/pythonforandroid/bootstraps/sdl2/build/src/main/java/org/kivy/android/PythonActivity.java" \
  .buildozer/android/platform/build-*/dists/*/src/main/java/org/kivy/android/PythonActivity.java <<'PY'
import sys

old = """    protected void onNewIntent(Intent intent) {
        if (this.newIntentListeners == null) return;"""
new = """    protected void onNewIntent(Intent intent) {
        setIntent(intent);  // vdl-patch: keep links that arrive before Python listens
        if (this.newIntentListeners == null) return;"""
for path in sys.argv[1:]:
    src = open(path).read()
    if "vdl-patch: keep links" in src:
        print(f"p4a fix already applied: keep early intents ({path.split('/')[-9]})")
    elif old in src:
        open(path, "w").write(src.replace(old, new, 1))
        print(f"p4a fix applied: keep early intents ({path.split('/')[-9]})")
    else:
        print(f"p4a fix NOT applied (upstream code changed): keep early intents ({path})", file=sys.stderr)
PY

# Fix 5 - declare VDL's in-app player screen (org.vdlapp.vdl.VdlPlayerActivity, not exported:
#   only VDL can open it), handling rotation itself so playback is not restarted.
python3 - "$P4A_DIR/pythonforandroid/bootstraps/_sdl_common/build/templates/AndroidManifest.tmpl.xml" \
  .buildozer/android/platform/build-*/dists/*/templates/AndroidManifest.tmpl.xml <<'PY'
import sys

marker = "{% for name in native_services %}"
activity = """{% if args.package == "org.vdlapp.vdl" %}
        <activity android:name="org.vdlapp.vdl.VdlPlayerActivity"
                  android:theme="@android:style/Theme.Material.NoActionBar.Fullscreen"
                  android:configChanges="orientation|screenSize|screenLayout|smallestScreenSize|keyboardHidden"
                  android:exported="false" />
        {% endif %}
        """
start = '{% if args.package == "org.vdlapp.vdl" %}\n        <activity android:name="org.vdlapp.vdl.VdlPlayerActivity"'
for path in sys.argv[1:]:
    src = open(path).read()
    if activity in src:
        print("p4a fix already applied: player screen")
        continue
    if start in src:                            # an older version of the entry: replace it
        i = src.index(start)
        j = src.index("{% endif %}", i) + len("{% endif %}")
        src = src[:i] + src[j:].lstrip()
    if marker in src:
        open(path, "w").write(src.replace(marker, activity + marker, 1))
        print("p4a fix applied: player screen")
    else:
        print("p4a fix NOT applied (upstream code changed): player screen", file=sys.stderr)
PY
