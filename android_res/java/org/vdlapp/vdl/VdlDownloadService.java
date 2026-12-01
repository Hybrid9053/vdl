package org.vdlapp.vdl;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;

/**
 * Foreground service that keeps VDL's process running while downloads are in
 * progress, so they continue when the user switches to another app or turns
 * the screen off. It runs in the app's own process (no android:process), so
 * the Python download threads keep going; it only shows the notification and
 * holds a partial wake lock.
 */
public class VdlDownloadService extends Service {
    private static final String CHANNEL_ID = "vdl_downloads";
    private static final int NOTIFICATION_ID = 4711;
    private PowerManager.WakeLock wakeLock;

    /** Start the service, or update its notification text if already running. */
    public static void update(Context context, String text) {
        Intent intent = new Intent(context, VdlDownloadService.class);
        intent.putExtra("text", text);
        if (Build.VERSION.SDK_INT >= 26) {
            context.startForegroundService(intent);
        } else {
            context.startService(intent);
        }
    }

    public static void stop(Context context) {
        context.stopService(new Intent(context, VdlDownloadService.class));
    }

    private static final String DONE_CHANNEL_ID = "vdl_finished";

    /**
     * "Ready: <title>" / "Failed: <title>" notification for one finished
     * download (separate channel, so users can turn these off on their own).
     * Tapping it opens VDL. Does nothing without the notification permission.
     */
    public static void notifyFinished(Context context, int id, String title, String text) {
        if (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(
                "android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            return;
        }
        NotificationManager nm = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= 26) {
            if (nm.getNotificationChannel(DONE_CHANNEL_ID) == null) {
                NotificationChannel channel = new NotificationChannel(
                        DONE_CHANNEL_ID, "Finished downloads", NotificationManager.IMPORTANCE_DEFAULT);
                channel.setDescription("Tells you when a download is ready or has failed");
                nm.createNotificationChannel(channel);
            }
            builder = new Notification.Builder(context, DONE_CHANNEL_ID);
        } else {
            builder = new Notification.Builder(context);
        }
        Intent open = context.getPackageManager().getLaunchIntentForPackage(context.getPackageName());
        int piFlags = Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0;
        PendingIntent contentIntent = PendingIntent.getActivity(context, 1000 + id, open, piFlags);
        nm.notify(10000 + id, builder
                .setContentTitle(title)
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setSmallIcon(context.getApplicationInfo().icon)
                .setContentIntent(contentIntent)
                .setAutoCancel(true)
                .build());
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String text = intent != null ? intent.getStringExtra("text") : null;
        Notification notification = build(text != null ? text : "Downloading...");
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        } else {
            startForeground(NOTIFICATION_ID, notification);
        }
        if (wakeLock == null) {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "VDL:downloads");
            wakeLock.setReferenceCounted(false);
            wakeLock.acquire(6 * 60 * 60 * 1000L);   // safety limit: 6 hours
        }
        return START_NOT_STICKY;
    }

    private Notification build(String text) {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= 26) {
            if (nm.getNotificationChannel(CHANNEL_ID) == null) {
                NotificationChannel channel = new NotificationChannel(
                        CHANNEL_ID, "Downloads", NotificationManager.IMPORTANCE_LOW);
                channel.setDescription("Shown while VDL is downloading");
                nm.createNotificationChannel(channel);
            }
            builder = new Notification.Builder(this, CHANNEL_ID);
        } else {
            builder = new Notification.Builder(this);
        }
        Intent open = getPackageManager().getLaunchIntentForPackage(getPackageName());
        int piFlags = Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0;
        PendingIntent contentIntent = PendingIntent.getActivity(this, 0, open, piFlags);
        return builder
                .setContentTitle("VDL")
                .setContentText(text)
                .setSmallIcon(getApplicationInfo().icon)
                .setContentIntent(contentIntent)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .build();
    }

    /**
     * Android 15+ limits "dataSync" foreground services to about 6 hours per
     * day. When the limit is reached the system calls onTimeout; the service
     * must stop itself, otherwise the app is crashed with
     * ForegroundServiceDidNotStopInTimeException. Downloads that are still
     * running continue while VDL is open.
     */
    @Override
    public void onTimeout(int startId, int fgsType) {
        stopSelf();
    }

    /** Android 14 variant of the same callback. */
    @Override
    public void onTimeout(int startId) {
        stopSelf();
    }

    @Override
    public void onDestroy() {
        if (wakeLock != null && wakeLock.isHeld()) {
            wakeLock.release();
        }
        wakeLock = null;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
