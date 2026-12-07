package org.vdlapp.vdl;

import android.app.Activity;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.util.Log;

import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.security.MessageDigest;

/**
 * VDL's in-app update (v2.8): installs a downloaded VDL APK as an update of
 * the running app through Android's PackageInstaller. Python downloads and
 * checks the file's SHA-256 first; this class checks that the APK really is
 * VDL (same package, SAME SIGNING CERTIFICATE, higher version) before handing
 * it to Android. Android then shows its normal "update this app?" screen
 * (it may skip it on Android 12+ once VDL itself installed the current copy).
 *
 * Everything is called from VDL's main thread (static methods, plain strings).
 */
public class VdlUpdater {
    private static final String TAG = "VdlUpdater";
    private static final String ACTION = "org.vdlapp.vdl.UPDATE_STATUS";

    /** Last result for Python to read: "" (none yet), "pending", "success", "failure:<message>". */
    public static volatile String status = "";
    private static BroadcastReceiver receiver;

    /** May VDL install APKs? (Android 8+: the one-time "Install unknown apps" switch.) */
    public static boolean canInstall(Context context) {
        if (Build.VERSION.SDK_INT < 26) return true;
        return context.getPackageManager().canRequestPackageInstalls();
    }

    /** Open Android's "Install unknown apps" switch for VDL. */
    public static void openInstallSettings(Activity activity) {
        try {
            Intent intent = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + activity.getPackageName()));
            activity.startActivity(intent);
        } catch (Exception e) {
            Log.w(TAG, "no settings screen", e);
        }
    }

    /**
     * "" when the APK at path is a newer VDL signed with the same key as this
     * copy, otherwise a short reason for the user.
     */
    public static String check(Context context, String path) {
        try {
            PackageManager pm = context.getPackageManager();
            String me = context.getPackageName();
            PackageInfo apk = archiveInfo(pm, path);
            if (apk == null) return "The downloaded file is not a valid app";
            if (!me.equals(apk.packageName)) return "The downloaded file is not VDL";
            PackageInfo installed = installedInfo(pm, me);
            if (versionCode(apk) <= versionCode(installed)) return "The download is not newer than this VDL";
            byte[][] a = signers(apk), b = signers(installed);
            if (a.length == 0 || !VdlSignerCheck.sameSigners(a, b)) return "The download is not signed by VDL's author";
            return "";
        } catch (Exception e) {
            Log.w(TAG, "check failed", e);
            return "The downloaded update could not be checked";
        }
    }

    /** Hand the APK to Android's installer as an update of this app. */
    public static void install(Activity activity, String path) {
        status = "pending";
        Context context = activity.getApplicationContext();
        PackageInstaller.Session session = null;
        try {
            PackageInstaller installer = context.getPackageManager().getPackageInstaller();
            PackageInstaller.SessionParams params =
                    new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            params.setAppPackageName(context.getPackageName());
            if (Build.VERSION.SDK_INT >= 31) {
                // allowed only when VDL installed the current copy itself; Android
                // shows its confirmation screen otherwise
                params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
            }
            int id = installer.createSession(params);
            session = installer.openSession(id);
            File file = new File(path);
            try (InputStream in = new FileInputStream(file);
                 OutputStream out = session.openWrite("vdl.apk", 0, file.length())) {
                byte[] buffer = new byte[65536];
                int n;
                while ((n = in.read(buffer)) > 0) out.write(buffer, 0, n);
                session.fsync(out);
            }
            listen(context);
            Intent intent = new Intent(ACTION).setPackage(context.getPackageName());
            int flags = PendingIntent.FLAG_UPDATE_CURRENT;
            if (Build.VERSION.SDK_INT >= 31) flags |= PendingIntent.FLAG_MUTABLE;   // the installer adds its result
            PendingIntent pending = PendingIntent.getBroadcast(context, id, intent, flags);
            session.commit(pending.getIntentSender());
            session.close();
        } catch (Exception e) {
            Log.w(TAG, "install failed", e);
            status = "failure:" + e.getMessage();
            if (session != null) {
                try { session.abandon(); } catch (Exception ignored) { }
            }
        }
    }

    private static synchronized void listen(Context context) {
        if (receiver != null) return;
        receiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context c, Intent intent) {
                int code = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
                if (code == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                    Intent confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT);
                    if (confirm != null) {
                        confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                        c.startActivity(confirm);           // Android's "update this app?" screen
                    }
                } else if (code == PackageInstaller.STATUS_SUCCESS) {
                    status = "success";                      // (usually never seen: Android restarts VDL)
                } else {
                    String msg = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
                    status = "failure:" + (code == PackageInstaller.STATUS_FAILURE_ABORTED ? "cancelled"
                            : (msg != null ? msg : "code " + code));
                }
            }
        };
        IntentFilter filter = new IntentFilter(ACTION);
        if (Build.VERSION.SDK_INT >= 33) {
            context.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            context.registerReceiver(receiver, filter);
        }
    }

    // ----- helpers
    @SuppressWarnings("deprecation")
    private static PackageInfo archiveInfo(PackageManager pm, String path) {
        int flags = Build.VERSION.SDK_INT >= 28 ? PackageManager.GET_SIGNING_CERTIFICATES
                                                : PackageManager.GET_SIGNATURES;
        // Android 9/10 only read (and verify) an APK file's certificates when
        // GET_SIGNATURES is asked for; with GET_SIGNING_CERTIFICATES alone
        // signingInfo stays empty and every update was refused (2.8.0)
        if (Build.VERSION.SDK_INT >= 28 && Build.VERSION.SDK_INT < 30) flags |= PackageManager.GET_SIGNATURES;
        PackageInfo info = pm.getPackageArchiveInfo(path, flags);
        if (info != null && info.applicationInfo != null) {
            info.applicationInfo.sourceDir = path;
            info.applicationInfo.publicSourceDir = path;
        }
        return info;
    }

    @SuppressWarnings("deprecation")
    private static PackageInfo installedInfo(PackageManager pm, String pkg) throws Exception {
        int flags = Build.VERSION.SDK_INT >= 28 ? PackageManager.GET_SIGNING_CERTIFICATES
                                                : PackageManager.GET_SIGNATURES;
        return pm.getPackageInfo(pkg, flags);
    }

    @SuppressWarnings("deprecation")
    private static long versionCode(PackageInfo info) {
        return Build.VERSION.SDK_INT >= 28 ? info.getLongVersionCode() : info.versionCode;
    }

    @SuppressWarnings("deprecation")
    private static byte[][] signers(PackageInfo info) throws Exception {
        byte[][] modern = null;
        if (Build.VERSION.SDK_INT >= 28 && info.signingInfo != null) {
            modern = digests(info.signingInfo.hasMultipleSigners() ? info.signingInfo.getApkContentsSigners()
                                                                   : info.signingInfo.getSigningCertificateHistory());
        }
        return VdlSignerCheck.pick(modern, digests(info.signatures), Build.VERSION.SDK_INT);
    }

    private static byte[][] digests(Signature[] sigs) throws Exception {
        if (sigs == null) return null;
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        byte[][] out = new byte[sigs.length][];
        for (int i = 0; i < sigs.length; i++) out[i] = sha.digest(sigs[i].toByteArray());
        return out;
    }

    /** SHA-256 of this app's signing certificate, hex (shown in diagnostics/tests). */
    public static String myCertificate(Context context) {
        try {
            byte[][] s = signers(installedInfo(context.getPackageManager(), context.getPackageName()));
            if (s.length == 0) return "";
            StringBuilder hex = new StringBuilder();
            for (byte x : s[s.length - 1]) hex.append(String.format("%02x", x));
            return hex.toString();
        } catch (Exception e) {
            return "";
        }
    }
}
