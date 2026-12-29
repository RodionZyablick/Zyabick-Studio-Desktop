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

import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Keeps an export running with the screen off or another app in front. */
public final class JobService extends Service {
    private static final String CHANNEL = "jobs", TEXT = "text";
    private static final int RUNNING = 1, RESULT = 2, ALERT = 3;
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static volatile boolean active;
    /** Set only after startForeground(), so it is always safe to stop. Main thread only. */
    private static JobService running;
    private PowerManager.WakeLock wake;
    private String text = "";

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
        if (active) manager(app).notify(RUNNING, notification(app, "Монтаж", text));
    }

    static void finish(Context app, int count) {
        active = false;
        MAIN.post(() -> {
            if (!active && running != null) running.end();
        });
        if (count == -2) return;
        String title = count == -3 ? "Моменты найдены" : count < 0 ? "Монтаж не завершён" : count == 0 ? "Роликов не вышло" : "Готово роликов: " + count;
        String text = count == -3 ? "Открой и отметь, какие смонтировать." : count <= 0 ? "Открой приложение, чтобы увидеть причину." : "Открой и посмотри, что получилось.";
        // Its own channel: the quiet one of the progress would hide the result.
        NotificationManager manager = manager(app);
        manager.createNotificationChannel(new NotificationChannel("results", "Монтаж готов", NotificationManager.IMPORTANCE_HIGH));
        manager.notify(RESULT, new Notification.Builder(app, "results").setSmallIcon(R.drawable.ic_job).setContentTitle(title).setContentText(text)
                .setContentIntent(open(app)).setAutoCancel(true).build());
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

    private static PendingIntent open(Context app) {
        return PendingIntent.getActivity(app, 0, new Intent(app, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
    }

    /** «Сцена 3 из 8 · 40%» is 30 percent of the whole montage; -1 when it is not known. */
    static int percent(String text) {
        Matcher scene = Pattern.compile("(\\d+) из (\\d+)").matcher(text), part = Pattern.compile("(\\d+)%").matcher(text);
        int done = part.find() ? Integer.parseInt(part.group(1)) : 0;
        if (!text.startsWith("Сцена ") || !scene.find()) return part.reset().find() ? Math.min(100, done) : -1;
        int all = Math.max(1, Integer.parseInt(scene.group(2)));
        return Math.min(100, ((Integer.parseInt(scene.group(1)) - 1) * 100 + done) / all);
    }

    private static Notification notification(Context app, String title, String text) {
        Notification.Builder builder = new Notification.Builder(app, CHANNEL).setSmallIcon(R.drawable.ic_job)
                .setContentTitle(title).setContentText(text).setContentIntent(open(app))
                .setOnlyAlertOnce(true).setOngoing(true);
        // Without it Android 12+ may show the notification only after ten seconds.
        if (Build.VERSION.SDK_INT >= 31) builder.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
        int percent = percent(text);
        builder.setProgress(percent < 0 ? 0 : 100, Math.max(0, percent), percent < 0);
        return builder.build();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String said = intent == null ? null : intent.getStringExtra(TEXT);
        text = said == null ? "" : said;
        // Android requires this call after startForegroundService(), even if the job is already over.
        if (!(Build.VERSION.SDK_INT >= 35 && front(ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING))
                && !front(ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)) {
            stopSelf();
            return START_NOT_STICKY;
        }
        running = this;
        if (!active) {
            end();
        } else if (wake == null) {
            wake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "zyabick:export");
            wake.acquire(6 * 60 * 60 * 1000L);
        }
        return START_NOT_STICKY;
    }

    /** False when Android does not allow this type now, for example after its six hours a day. */
    private boolean front(int type) {
        try {
            startForeground(RUNNING, notification(this, "Монтаж", text), type);
            return true;
        } catch (RuntimeException e) {
            Log.w("Zyabick", "Foreground type is refused: " + type, e);
            return false;
        }
    }

    private void end() {
        running = null;
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    @Override
    public void onTimeout(int startId, int type) {
        // Android 15+ allows six hours a day for every kind of work: go on as the other kind.
        if (type != ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING || !active || !front(ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)) end();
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
