package com.zyabick.studio;

import android.app.Application;
import android.os.Build;
import android.util.Log;

import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;

/** Writes down why the app crashed, so that the next start can show it. Nothing is sent anywhere. */
public final class Studio extends Application {
    private File report;

    @Override
    public void onCreate() {
        super.onCreate();
        report = new File(getFilesDir(), "crash.txt");
        Thread.UncaughtExceptionHandler system = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler((thread, error) -> {
            try {
                String text = "ShiroCut " + getPackageManager().getPackageInfo(getPackageName(), 0).versionName
                        + ", Android " + Build.VERSION.RELEASE + ", " + Build.MODEL + "\n" + Log.getStackTraceString(error);
                Files.write(report.toPath(), text.getBytes(StandardCharsets.UTF_8));
            } catch (Exception ignored) {
                // The crash itself matters more than its report.
            }
            if (system != null) system.uncaughtException(thread, error);
        });
    }

    /** The last crash, once, or null. */
    String takeReport() {
        try {
            if (!report.isFile()) return null;
            String text = new String(Files.readAllBytes(report.toPath()), StandardCharsets.UTF_8);
            // The diary of the program takes it from here (android_main.py).
            Files.move(report.toPath(), new File(getFilesDir(), "crash-seen.txt").toPath(), StandardCopyOption.REPLACE_EXISTING);
            return text;
        } catch (IOException e) {
            return null;
        }
    }
}
