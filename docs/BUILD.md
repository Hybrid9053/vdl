# Building VDL — pinned build inputs

Every input that goes into the Android app is pinned to an exact value, so building the same commit twice gives the same app. This applies whether the build runs on GitHub or on a laptop, and whether it runs today or next year. Nothing is fetched as "newest" or "latest".

The pins were introduced in v2.9.0 (WP2). They were verified against the build that produced the published **v2.8.0** release:
- **Build:** GitHub Actions run `47150440391`, 2026-12-03.
- **Tag:** `v2.8.0` = `3633264fb6904a140f889723717cd50eb5d2df24`.
- **Evidence:** the build log, and the contents of the published APK `VDL-v2.8.0-all-devices.apk`, SHA-256 `e78eaa3fc2da88198a3bd353bbf0fbd8adabb104096092e7bbfee989a8949021`.

## Where the pins live

| File | What it pins | Read by |
|---|---|---|
| `tools/pins.env` | Build image, python-for-android, build-tools, yt-dlp, aria2, CI Python | `tools/patch_p4a.sh`, `tools/prepare_android.sh`, `tools/make_ytdlp_zip.py`, `tools/check_build_env.sh`, `build-apk.sh`, `.github/workflows/build-apk.yml` |
| `buildozer.spec` | Android API, minimum API, NDK, NDK API, Media3 | buildozer |
| `tools/android-constraints.txt` | Pure-Python packages put into the APK | pip inside the build container (`PIP_CONSTRAINT`) |
| `.github/workflows/*.yml` | Each GitHub Action by full commit; runner image name | GitHub Actions |

Each value is written in exactly one place. `tests/test_pins.py` checks four things:
- the values are complete (full hashes and digests, exact versions);
- they are the v2.8.0 values;
- every script and workflow uses them;
- the drift checks really refuse anything else.

## The pins and how each was verified

### Build image and toolchain
| Input | Pinned value | How it was verified |
|---|---|---|
| Docker build image | `kivy/buildozer@sha256:92860ae3822fd533b90ab11f7c2272859980d34b791b1454a09a90e9849a5c7a` | v2.8.0 log: `Digest: sha256:92860ae3…a5c7a` when pulling `kivy/buildozer:latest`. Same digest on Docker Hub (OCI index; linux/amd64 manifest `sha256:336e5ceb9a94fa317f34df980ea8d6d1c1ec8cbf9077d4188993641ef1210491`) and locally (image id `sha256:a8c950f465fb73751274a470189fca2c4f23bc474c567e37ebbdf8cb281a4e6d`, created 2026-10-22). It contains buildozer 1.6.1.dev0 and Python 3.14.4. |
| python-for-android | `58d21141f17c889bf8585f5665921d72028f8831` from `https://github.com/kivy/python-for-android.git` | The v2.8.0 build cloned `master` at 2026-12-03T16:26:23Z. GitHub's API shows `58d21141…` (release 2026.05.09, committed 2026-05-10) as the last `master` commit before that time and still the current one, so no other commit was possible. All three p4a fixes reported "applied" in the log, and the local checkout is the same commit. |
| What the p4a commit fixes | CPython **3.14.2** (app and host), Kivy **2.3.1**, pyjnius **1.7.0**, SDL2 **2.30.11**, Gradle **8.14.3**, Android Gradle plugin **8.11.0** | Recipe and template files at that commit. Kivy 2.3.1 and pyjnius 1.7.0 are also confirmed in the published APK. |
| Android API (compile/target) | `android.api = 36` | v2.8.0 log: `Android API target in $ANDROIDAPI: 36`. Published APK: `compileSdkVersion='36'`, `targetSdkVersion:'36'`. It is also buildozer's default `ANDROID_API = '36'` in the pinned image. |
| Minimum Android | `android.minapi = 24` | Already in the spec; APK `minSdkVersion:'24'` |
| NDK | `android.ndk = 28c` | v2.8.0 log: `android-ndk-r28c` paths. It is buildozer's default in the image (`DEFAULT_ANDROID_NDK_VERSION = '28c'`). Local archive `android-ndk-r28c-linux.zip`: SHA-256 `dfb20d396df28ca02a8c708314b814a4d961dc9074f9a161932746f815aa552f`, recorded only, because buildozer downloads it itself. |
| NDK API | `android.ndk_api = 24` | v2.8.0 log: `--ndk-api=24`. It is buildozer's default (= minapi). |
| SDK build-tools | `ANDROID_BUILD_TOOLS=37.0.0` | v2.8.0 log, sdkmanager "Installed packages": `build-tools;37.0.0`, the only one, so the one p4a used. |
| SDK platform | `platforms;android-36` revision 2 | Same list. |
| Media3 (Maven) | `androidx.media3:media3-exoplayer:1.11.1`, `androidx.media3:media3-ui:1.11.1`, `androidx.media3:media3-exoplayer-hls:1.11.1` (v3.1, Live TV) | Already exact in `buildozer.spec` since v2.7.0 |

The SDK's platform-tools (`37.0.3`, adb) and the old `tools` package (`2.0.0`) were also installed. They are not used to build the APK and are not pinned.

### What the app bundles
| Input | Pinned value | How it was verified |
|---|---|---|
| yt-dlp | `YTDLP_VERSION=2026.11.23`, wheel `yt_dlp-2026.11.23-py3-none-any.whl` SHA-256 `e9188e0c559905f7ee05acc1ba0b6fb3f310e7565bf6dea5f62b5300e0775e35` | v2.8.0 log: `yt_dlp.zip: yt-dlp 2026.11.23 (python 3.14.4)`. The script compared the download with PyPI's checksum, and PyPI states the value above for that file; PyPI files cannot be replaced. |
| aria2 | `https://github.com/aria2/aria2/releases/download/release-1.37.0/aria2-1.37.0-aarch64-linux-android-build1.zip`, SHA-256 `a22d18b621f06025926f581875b094e89899fda123a7d2286fe5841e1b4e13a1` | Unchanged from v2.8.0 (it was already pinned in `tools/prepare_android.sh`; moved to `tools/pins.env`). |
| Python packages in the APK | `certifi==2026.11.20`, `chardet==7.7.0`, `charset-normalizer==3.5.3`, `filetype==1.2.0`, `idna==3.20`, `requests==2.34.2`, `six==1.17.0`, `urllib3==2.8.0` | v2.8.0 log: `Successfully installed certifi-2026.11.20 chardet-7.7.0 charset-normalizer-3.5.3 filetype-1.2.0 idna-3.20 requests-2.34.2 six-1.17.0 urllib3-2.8.0`. Published APK (all three CPU types) contains exactly these `.dist-info` versions; chardet is installed but left out by `android_res/blacklist.txt`. |

### Release workflow (GitHub)
| Input | Pinned value | How it was verified |
|---|---|---|
| `actions/checkout` v4 | `11d5960a326750d5838078e36cf38b85af677262` | v2.8.0 log: `Download action repository 'actions/checkout@v4' (SHA:11d5960a…)`; the tag still resolves to it |
| `actions/cache` v4 | `0057852bfaa89a56745cba8c7296529d2fc39830` | Same method |
| `actions/setup-python` v5 | `a26af69be951a213d495a4c3e4e4022e16d87065` | Same method |
| `actions/upload-artifact` v4 | `ea165f8d65b6e75b540449e92b4886f43607fa02` | Same method |
| `softprops/action-gh-release` v2 | `3bb12739c298aeb8a4eeaf626c5b8d85266b0e65` | Same method |
| Runner | `ubuntu-26.04` | v2.8.0 log: `Image: ubuntu-26.04` (`ubuntu-latest` then), version `20261129.15.1` |
| Python for the workflow's unit tests and APK split | `CI_PYTHON=3.12.16` | v2.8.0 log: `Successfully set up CPython (3.12.16)` for `python-version: "3.12"` |

## How the pins are enforced

**Fetched at the pinned value:**
- **python-for-android:** `tools/patch_p4a.sh` fetches exactly `P4A_COMMIT`. It refuses to continue if an existing checkout is at any other commit or comes from any other URL. buildozer's own `p4a.commit` option is deliberately not used, because it runs `git reset --hard` and would undo VDL's p4a fixes.
- **Build image:** every `docker run` uses `"$BUILDOZER_IMAGE"`, which is a digest, never a tag.
- **yt-dlp:** `tools/make_ytdlp_zip.py` asks PyPI for the pinned release only. It refuses a wheel whose SHA-256 differs from the pin or from PyPI's statement.
- **Python packages:** every APK build passes `PIP_CONSTRAINT=tools/android-constraints.txt` into the build container. p4a passes its environment to pip, so these packages resolve to exactly the pinned versions.

**Checked after the build:**
- **Build environment:** `tools/check_build_env.sh` runs right after the buildozer build, locally and on GitHub. It refuses the APK unless all of these hold:
  - p4a is the pinned commit;
  - the newest build-tools in the SDK are `ANDROID_BUILD_TOOLS`;
  - the API platform and NDK named in `buildozer.spec` are present.

  The build-tools are the one pin that can only be checked. buildozer has no setting for them: it always installs the newest available, and p4a always uses the newest installed. If Google publishes newer build-tools, the build stops instead of silently changing.
- **APK contents:** `tools/verify_release.sh` already gates publishing. It now also checks the APK itself:
  - target and compile SDK equal `android.api`;
  - every bundled pinned package has its pinned version;
  - the bundled yt-dlp is `YTDLP_VERSION`.
- **APK split:** splitting and verification use `build-tools/$ANDROID_BUILD_TOOLS` by name, not "the newest folder".

## Not pinnable, recorded instead

| Input | v2.8.0 value | Why it is not pinned |
|---|---|---|
| GitHub runner image version | `ubuntu-26.04` `20261129.15.1` | GitHub replaces hosted-runner images weekly and does not allow a specific version to be chosen. The app is built inside the pinned Docker image, so the runner only runs the unit tests and the split and verify scripts. |
| p4a's build helpers from PyPI (Cython, setuptools, pip, build, wheel inside p4a's own build environments) | Log shows Cython 3.3.2, setuptools 84.2.1, pip 25.3 → 26.3 | p4a installs these with its own version ranges, and different recipes need different Cython ranges (`<3.1`, `<3.2`, any). One constraints file would contradict p4a's ranges and could change how Kivy is compiled. They are build tools, not files shipped as-is. A change would show up in the APK comparison in `docs/V2.9-TEST-REPORT.md` (WP2). |
| Source archives of p4a's recipes: CPython 3.14.2, OpenSSL 3.3.1, SQLite 3.50.4, libffi 3.4.2, SDL2 2.30.11, SDL2_image 2.8.2, SDL2_mixer 2.6.3, SDL2_ttf 2.22.0, Kivy 2.3.1, pyjnius 1.7.0; and SDL2_image's `external/` git clones (jpeg, libpng, libwebp, libtiff, zlib, libjxl, libavif, dav1d), fetched by tag | Versions and URLs are fixed by the p4a commit | p4a downloads them by version URL and checks a checksum for SDL2 only (md5). The v2.8.0 build did not record their hashes, so no checksum can be verified against v2.8.0, and none is invented. The SHA-256s of the copies downloaded on this machine on 2026-11-29 with the same p4a commit are recorded in `docs/V2.9-TEST-REPORT.md` (WP2) as evidence for a later decision. |
| Gradle's transitive Maven dependencies | Resolved by Gradle 8.14.3 from the exact Media3 1.11.1 and AGP 8.11.0 | Maven releases cannot be replaced, and the top-level versions are exact. |

## Changing a pin on purpose

Moving to a newer yt-dlp or build-tools is a release decision, not something a build does by itself.

1. Change the value in the one file that holds it (table above).
2. For yt-dlp, take the wheel SHA-256 from `https://pypi.org/pypi/yt-dlp/<version>/json`, for the file `…-py3-none-any.whl`.
3. Update `tests/test_pins.py` (`V280_BUILD` and its neighbours) in the same commit, and record the new evidence in this file.
4. Build, run `tools/verify_release.sh --dir …`, and test on devices as for any release.

## Building

| Where | How |
|---|---|
| Locally (signed) | `./build-apk.sh`. It needs Docker and `~/vdl-keys/keystore.properties`. It runs `tools/prepare_android.sh`, the build, `tools/check_build_env.sh` and the APK split. |
| GitHub | Push a version tag, or "Run workflow". The workflow does the same, plus the unit tests against the bundled yt-dlp and `tools/verify_release.sh` before publishing. |
