package org.vdlapp.vdl;

/**
 * Test harness for VdlSignerCheck (tests/test_updater_signers.py), plain JVM.
 * args: SDK MODERN LEGACY INSTALLED, each list "null", "" (empty) or
 * comma-separated hex certificate digests, oldest first ("EMPTY" = a zero-length one). Prints ACCEPT or REFUSE,
 * the same decision VdlUpdater.check() makes from these lists.
 */
public class SignerCheckHarness {
    static byte[][] list(String s) {
        if (s.equals("null")) return null;
        if (s.isEmpty()) return new byte[0][];
        String[] parts = s.split(",", -1);
        byte[][] out = new byte[parts.length][];
        for (int i = 0; i < parts.length; i++) {
            String h = parts[i].equals("EMPTY") ? "" : parts[i];
            out[i] = new byte[h.length() / 2];
            for (int j = 0; j < out[i].length; j++) out[i][j] = (byte) Integer.parseInt(h.substring(2 * j, 2 * j + 2), 16);
        }
        return out;
    }

    public static void main(String[] args) {
        int sdk = Integer.parseInt(args[0]);
        byte[][] apk = VdlSignerCheck.pick(list(args[1]), list(args[2]), sdk);
        byte[][] installed = list(args[3]);
        boolean ok = apk.length > 0 && VdlSignerCheck.sameSigners(apk, installed);
        System.out.println(ok ? "ACCEPT" : "REFUSE");
    }
}
