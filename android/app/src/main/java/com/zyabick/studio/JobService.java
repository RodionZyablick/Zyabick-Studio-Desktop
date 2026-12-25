package com.zyabick.studio;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;

/** Keeps an export running with the screen off or another app in front. */
public final class JobService extends Service {
    private static final String CHANNEL = "jobs", TEXT = "text";
    private static final int RUNNING = 1, RESULT = 2, ALERT = 3;
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static volatile boolean active;
    /** Set only after startForeground(), so it is always safe to stop. Main thread only. */
    private static JobService running;
    private PowerManager.WakeLock wake;

    static void show(Context app, String text) {
        active = true;
        manager(app).cancel(RESULT);
        try {
            app.startForegroundService(new Intent(app, JobService.class).putExtra(TEXT, text));
        } catch (IllegalStateException e) {
            // The export itself still runs while the app is open.
            Log.w("Zyabick", "Foreground service is not allowed now", e);
        }
    }

    static void update(Context app, String text) {
        if (active) manager(app).notify(RUNNING, notification(app, "Монтаж", text, true));
    }

    static void finish(Context app, int count) {
        active = false;
        MAIN.post(() -> {
            if (!active && running != null) running.end();
        });
        if (count == -2) return;
        String text = count < 0 ? "Монтаж не завершён. Открой приложение, чтобы увидеть причину." : "Готово роликов: " + count;
        manager(app).notify(RESULT, notification(app, "ShiroCut", text, false));
    }

    /** A problem with an uploaded clip. Every one gets its own notification with sound. */
    static void alert(Context app, String text) {
        NotificationManager manager = app.getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel("alerts", "Проблемы на YouTube", NotificationManager.IMPORTANCE_DEFAULT));
        PendingIntent open = PendingIntent.getActivity(app, 0, new Intent(app, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        manager.notify(text, ALERT, new Notification.Builder(app, "alerts").setSmallIcon(R.drawable.ic_job).setContentTitle("Проблема с роликом")
                .setContentText(text).setStyle(new Notification.BigTextStyle().bigText(text)).setContentIntent(open).setAutoCancel(true).build());
    }

    private static NotificationManager manager(Context app) {
        NotificationManager manager = app.getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(CHANNEL, "Монтаж", NotificationManager.IMPORTANCE_LOW));
        return manager;
    }

    private static Notification notification(Context app, String title, String text, boolean ongoing) {
        PendingIntent open = PendingIntent.getActivity(app, 0, new Intent(app, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder builder = new Notification.Builder(app, CHANNEL).setSmallIcon(R.drawable.ic_job)
                .setContentTitle(title).setContentText(text).setContentIntent(open)
                .setOnlyAlertOnce(true).setOngoing(ongoing).setAutoCancel(!ongoing);
        if (ongoing) builder.setProgress(0, 0, true);
        return builder.build();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String text = intent == null ? "" : intent.getStringExtra(TEXT);
        // Android requires this call after startForegroundService(), even if the job is already over.
        startForeground(RUNNING, notification(this, "Монтаж", text, true),
                Build.VERSION.SDK_INT >= 35 ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING
                        : ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        running = this;
        if (!active) {
            end();
        } else if (wake == null) {
            wake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "zyabick:export");
            wake.acquire(6 * 60 * 60 * 1000L);
        }
        return START_NOT_STICKY;
    }

    private void end() {
        running = null;
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    @Override
    public void onTimeout(int startId, int type) {
        // Android 15+ allows six hours a day for this kind of work.
        end();
    }

    @Override
    public void onDestroy() {
        if (running == this) running = null;
        if (wake != null && wake.isHeld()) wake.release();
        wake = null;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
