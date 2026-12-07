package org.vdlapp.vdl;

import java.util.Arrays;

/**
 * Which signing certificates of an APK VDL's updater compares, and how (v2.9.0).
 * No Android classes here, so tests can run it on a plain JVM
 * (tests/test_updater_signers.py).
 *
 * Certificates are SHA-256 digests of the encoded certificate, oldest first.
 * "modern" comes from PackageInfo.signingInfo (Android 9+), "legacy" from the
 * old PackageInfo.signatures; null means Android did not fill that field.
 *
 * Android 9 and 10 (API 28/29) leave signingInfo empty for an APK file unless
 * GET_SIGNATURES is requested too (VdlUpdater asks for both there); if it is
 * still empty, the legacy list is used, but only when it holds exactly one
 * certificate: that list has no rotation history, so with several signers we
 * could not tell which one is current, and VDL is signed by one key.
 */
final class VdlSignerCheck {
    private VdlSignerCheck() { }

    static byte[][] pick(byte[][] modern, byte[][] legacy, int sdk) {
        if (sdk < 28) return legacy != null ? legacy : new byte[0][];   // unchanged since 2.8.0
        if (modern != null) return modern;
        if (sdk < 30 && legacy != null && legacy.length == 1) return legacy;
        return new byte[0][];
    }

    /** The newest certificate must match (key rotation keeps older ones in the history). */
    static boolean sameSigners(byte[][] a, byte[][] b) {
        if (a == null || b == null || a.length == 0 || b.length == 0) return false;
        byte[] x = a[a.length - 1], y = b[b.length - 1];
        return x != null && y != null && x.length > 0 && Arrays.equals(x, y);
    }
}
