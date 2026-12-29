package com.zyabick.studio;

import android.app.ActivityManager;
import android.app.ApplicationExitInfo;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.util.Log;

import com.chaquo.python.PyException;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.IOException;
import java.io.OutputStream;
import java.lang.ref.WeakReference;
import java.nio.file.Files;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Owns the Python engine for the life of the process; activities come and go. */
final class Engine {
    interface Reply {
        void done(String value, String error);
    }

    interface Work {
        String run() throws Exception;
    }

    private static final ExecutorService WORKER = Executors.newSingleThreadExecutor();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static PyObject module;
    private static volatile WeakReference<MainActivity> screen = new WeakReference<>(null);

    private Engine() {}

    static void attach(MainActivity activity) {
        screen = new WeakReference<>(activity);
    }

    static void start(Context context, Reply reply) {
        Context app = context.getApplicationContext();
        run(() -> {
            if (!Python.isStarted()) Python.start(new AndroidPlatform(app));
            module = Python.getInstance().getModule("android_main");
            return module.callAttr("start", app.getApplicationInfo().nativeLibraryDir, app.getFilesDir().getPath(),
                    app.getCacheDir().getPath(), stamp(app), new Host(app)).toString();
        }, reply);
    }

    static String call(String function, Object... args) {
        return module.callAttr(function, args).toString();
    }

    /** Runs work off the main thread and answers on the main thread. */
    static void run(Work work, Reply reply) {
        WORKER.execute(() -> {
            String value = null, error = null;
            try {
                value = work.run();
            } catch (Throwable e) {
                error = message(e);
            }
            String v = value, x = error;
            MAIN.post(() -> reply.done(v, x));
        });
    }

    private static String message(Throwable e) {
        String text = e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
        // "ValueError: text" from Python is meant for the user without its class name.
        return e instanceof PyException ? text.replaceFirst("^ValueError: ", "") : text;
    }

    private static String stamp(Context app) throws PackageManager.NameNotFoundException {
        return Long.toString(app.getPackageManager().getPackageInfo(app.getPackageName(), 0).lastUpdateTime);
    }

    /** Called from Python threads. */
    @SuppressWarnings("unused")
    public static final class Host {
        private final Context app;

        Host(Context app) {
            this.app = app;
        }

        public void jobStarted(String label) {
            onScreen(MainActivity::askForBackground);
            JobService.show(app, label);
        }

        public void jobProgress(String text) {
            JobService.update(app, text);
        }

        public void jobFinished(int count) {
            JobService.finish(app, count);
        }

        public void alert(String text) {
            JobService.alert(app, text);
        }

        /** Google sign-in page in the phone's own browser. */
        public void openUrl(String url) {
            app.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        }

        /** Puts a finished clip into Movies/ShiroCut. Works with the screen off too. */
        public void saveVideo(String path, String title) throws IOException {
            String name = title.replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", " ").replaceAll("\\s+", " ").trim();
            ContentValues values = new ContentValues();
            values.put(MediaStore.Video.Media.DISPLAY_NAME, (name.isEmpty() ? "Short" : name) + ".mp4");
            values.put(MediaStore.Video.Media.MIME_TYPE, "video/mp4");
            values.put(MediaStore.Video.Media.RELATIVE_PATH, Environment.DIRECTORY_MOVIES + "/ShiroCut");
            values.put(MediaStore.Video.Media.IS_PENDING, 1);
            ContentResolver resolver = app.getContentResolver();
            Uri target = resolver.insert(MediaStore.Video.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), values);
            if (target == null) throw new IOException("Галерея недоступна.");
            try {
                try (OutputStream out = resolver.openOutputStream(target)) {
                    Files.copy(new File(path).toPath(), out);
                }
                values.clear();
                values.put(MediaStore.Video.Media.IS_PENDING, 0);
                resolver.update(target, values, null, null);
            } catch (IOException | RuntimeException e) {
                resolver.delete(target, null, null);
                throw e;
            }
        }

        /** For the diary: what the program runs on. */
        public String device() {
            return Build.MANUFACTURER + " " + Build.MODEL + ", Android " + Build.VERSION.RELEASE + ", " + Runtime.getRuntime().availableProcessors() + " ядер";
        }

        /** How the last processes of the app ended, as JSON: the only way to learn that the system has killed a montage. */
        public String exits() {
            JSONArray found = new JSONArray();
            if (Build.VERSION.SDK_INT < 30) return found.toString();
            try {
                for (ApplicationExitInfo x : app.getSystemService(ActivityManager.class).getHistoricalProcessExitReasons(null, 0, 8))
                    found.put(new JSONObject().put("at", x.getTimestamp()).put("reason", x.getReason()).put("importance", x.getImportance())
                            .put("rss_mb", x.getRss() / 1024).put("text", String.valueOf(x.getDescription())));
            } catch (JSONException | RuntimeException e) {
                Log.w("Zyabick", "No exit reasons", e);
            }
            return found.toString();
        }

        /** Puts a text file into Download/ShiroCut, where any app can attach it. */
        public void saveText(String path, String name) throws IOException {
            ContentValues values = new ContentValues();
            values.put(MediaStore.Downloads.DISPLAY_NAME, name);
            values.put(MediaStore.Downloads.MIME_TYPE, "text/plain");
            values.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/ShiroCut");
            ContentResolver resolver = app.getContentResolver();
            Uri target = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
            if (target == null) throw new IOException("Папка «Загрузки» недоступна.");
            try (OutputStream out = resolver.openOutputStream(target)) {
                Files.copy(new File(path).toPath(), out);
            } catch (IOException | RuntimeException e) {
                resolver.delete(target, null, null);
                throw e;
            }
        }

        public void copyProgress(int percent) {
            onScreen(a -> a.showProgress("Копирую видео в приложение: " + percent + "%"));
        }

        private void onScreen(java.util.function.Consumer<MainActivity> action) {
            MAIN.post(() -> {
                MainActivity activity = screen.get();
                if (activity != null && !activity.isDestroyed()) action.accept(activity);
            });
        }
    }
}
