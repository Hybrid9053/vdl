#!/usr/bin/env python3
"""
Turn one universal APK (all CPU types) into small per-CPU APKs.

A phone only ever uses the native code for its own CPU type, so shipping all
three triples the download. This copies the universal APK once per CPU type,
keeping only that type's lib/<abi>/ folder, then zipaligns and re-signs it with
the same release key (so every variant installs as an update of the others).

Usage:
  split_apk.py UNIVERSAL.apk OUT_DIR BASENAME --build-tools DIR \
      --keystore KS --ks-pass ENV:VAR --key-alias ALIAS --key-pass ENV:VAR

Writes OUT_DIR/BASENAME-<abi>.apk for every ABI found in the APK.
"""
import argparse
import os
import subprocess
import sys
import tempfile
import zipfile

ABIS = ("arm64-v8a", "armeabi-v7a", "x86_64", "x86")


def abis_in(apk):
    with zipfile.ZipFile(apk) as z:
        return sorted({n.split("/")[1] for n in z.namelist()
                       if n.startswith("lib/") and n.count("/") >= 2 and n.split("/")[1] in ABIS})


def strip_to_abi(src, dst, abi):
    """Copy the APK without other CPU types' libraries and without the old signature."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        for item in zin.infolist():
            name = item.filename
            if name.startswith("lib/") and not name.startswith(f"lib/{abi}/"):
                continue
            if name.startswith("META-INF/") and name.rsplit(".", 1)[-1] in ("SF", "RSA", "DSA", "EC", "MF"):
                continue
            zout.writestr(item, zin.read(name), compress_type=item.compress_type)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("apk")
    ap.add_argument("out_dir")
    ap.add_argument("basename")
    ap.add_argument("--build-tools", required=True, help="folder containing zipalign and apksigner")
    ap.add_argument("--keystore", required=True)
    ap.add_argument("--ks-pass", required=True, help="apksigner password spec, e.g. env:KS_PASS")
    ap.add_argument("--key-alias", required=True)
    ap.add_argument("--key-pass", required=True)
    a = ap.parse_args()

    zipalign = os.path.join(a.build_tools, "zipalign")
    apksigner = os.path.join(a.build_tools, "apksigner")
    os.makedirs(a.out_dir, exist_ok=True)
    abis = abis_in(a.apk)
    if len(abis) < 2:
        sys.exit(f"{a.apk} contains {abis}; nothing to split")

    for abi in abis:
        out = os.path.join(a.out_dir, f"{a.basename}-{abi}.apk")
        with tempfile.TemporaryDirectory() as tmp:
            stripped = os.path.join(tmp, "stripped.apk")
            aligned = os.path.join(tmp, "aligned.apk")
            strip_to_abi(a.apk, stripped, abi)
            subprocess.run([zipalign, "-p", "-f", "4", stripped, aligned], check=True)
            subprocess.run([apksigner, "sign", "--ks", a.keystore, "--ks-pass", a.ks_pass,
                            "--ks-key-alias", a.key_alias, "--key-pass", a.key_pass,
                            "--v4-signing-enabled", "false",
                            "--out", out, aligned], check=True)
            subprocess.run([apksigner, "verify", out], check=True)
        print(f"{out}  {os.path.getsize(out) / 1048576:.1f} MB")


if __name__ == "__main__":
    main()
