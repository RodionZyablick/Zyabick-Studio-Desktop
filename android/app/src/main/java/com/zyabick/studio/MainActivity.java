package com.zyabick.studio;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentResolver;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.ParcelFileDescriptor;
import android.os.PowerManager;
import android.provider.OpenableColumns;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.window.OnBackInvokedCallback;
import android.window.OnBackInvokedDispatcher;

import androidx.core.content.FileProvider;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/** One WebView with the same interface as the desktop window. */
public final class MainActivity extends Activity {
    private static final int PICK_VIDEO = 1, PICK_FORM_FILE = 2, NOTIFICATIONS = 3, MICROPHONE = 4;
    private FrameLayout root;
    private TextView message;
    private WebView web;
    private Uri home;
    private String pickCall;
    private ValueCallback<Uri[]> formFile;
    private PermissionRequest microphone;
    private View fullscreen;
    private WebChromeClient.CustomViewCallback fullscreenDone;
    private Object backCallback;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        root = new FrameLayout(this);
        root.setBackgroundColor(getColor(R.color.base));
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets i = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(i.left, i.top, i.right, i.bottom);
                return WindowInsets.CONSUMED;
            }
            return view.onApplyWindowInsets(insets);
        });
        message = new TextView(this);
        message.setTextColor(Color.WHITE);
        message.setGravity(Gravity.CENTER);
        message.setPadding(48, 48, 48, 48);
        message.setText("Запускаю студию…");
        root.addView(message, new FrameLayout.LayoutParams(-1, -1));
        setContentView(root);
        String crash = ((Studio) getApplication()).takeReport();
        if (crash == null) begin();
        else new AlertDialog.Builder(this).setTitle("В прошлый раз приложение вылетело")
                .setMessage("Скопируй отчёт и пришли его разработчику, по нему видна причина.\n\n" + crash.substring(0, Math.min(600, crash.length())))
                .setPositiveButton("Скопировать", (dialog, which) ->
                        getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("ShiroCut", crash)))
                .setNegativeButton("Закрыть", null)
                // Only now: a crash at start must not hide its own report.
                .setOnDismissListener(dialog -> {
                    if (!isFinishing() && !isDestroyed()) begin();
                }).show();
    }

    private void begin() {
        Engine.attach(this);
        CheckJob.plan(getApplicationContext());
        Engine.start(this, (url, error) -> {
            if (isDestroyed()) return;
            if (error != null) message.setText("Не удалось запустить студию.\n\n" + error);
            else open(url);
        });
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void open(String url) {
        home = Uri.parse(url);
        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.base));
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.setWebViewClient(new Pages());
        web.setWebChromeClient(new Dialogs());
        // Only the app's own page is ever loaded here: Pages sends every other address to the browser.
        web.addJavascriptInterface(new Bridge(), "ZyabickAndroid");
        web.loadUrl(url);
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        root.removeView(message);
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            root.removeView(web);
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }

    /** What a long montage needs with the screen off: notifications, then no battery limits. Two dialogs never come at once. */
    void askForBackground() {
        if (Build.VERSION.SDK_INT >= 33 && !asked("notifications") && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, NOTIFICATIONS);
        else if (!unlimited() && !asked("battery")) liftLimits();
    }

    /** True from the second call on: a refusal is respected, the button in settings stays. */
    private boolean asked(String what) {
        SharedPreferences known = getPreferences(MODE_PRIVATE);
        boolean before = known.getBoolean(what, false);
        known.edit().putBoolean(what, true).apply();
        return before;
    }

    private boolean unlimited() {
        return getSystemService(PowerManager.class).isIgnoringBatteryOptimizations(getPackageName());
    }

    @SuppressLint("BatteryLife") // Not from a store: hours of encoding at the user's own request.
    private void liftLimits() {
        try {
            startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getPackageName())));
        } catch (ActivityNotFoundException | SecurityException e) {
            try {
                startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName())));
            } catch (ActivityNotFoundException ignored) {
                // Nothing to open on this phone.
            }
        }
    }

    @Override
    public void onRequestPermissionsResult(int request, String[] names, int[] results) {
        if (request == NOTIFICATIONS) askForBackground();
        if (request == MICROPHONE && microphone != null) {
            PermissionRequest asked = microphone;
            microphone = null;
            if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED)
                asked.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
            else asked.deny();
        }
    }

    void showProgress(String text) {
        script("window.zyabickAndroid.progress(" + JSONObject.quote(text) + ")");
    }

    private void script(String code) {
        if (web != null) web.evaluateJavascript(code, null);
    }

    /** Settles the promise that the page made for this call. */
    private void reply(String call, String json, String error) {
        script("window.zyabickAndroid.reply(" + JSONObject.quote(call) + "," + (error == null) + ","
                + (error == null ? json : JSONObject.quote(error)) + ")");
    }

    private void choose(int request, boolean several) {
        // Android has no MIME type for .srt, so the picker must show every file.
        startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
                .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, several), request);
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        Uri uri = result == RESULT_OK && data != null ? data.getData() : null;
        if (request == PICK_FORM_FILE && formFile != null) {
            formFile.onReceiveValue(uri == null ? null : new Uri[]{uri});
            formFile = null;
        } else if (request == PICK_VIDEO && pickCall != null) {
            String call = pickCall;
            pickCall = null;
            List<Uri> files = new ArrayList<>();
            ClipData several = result == RESULT_OK && data != null ? data.getClipData() : null;
            if (several != null) for (int i = 0; i < several.getItemCount(); i++) files.add(several.getItemAt(i).getUri());
            else if (uri != null) files.add(uri);
            if (files.isEmpty()) reply(call, "null", null);
            else Engine.run(() -> importFiles(files), (value, error) -> reply(call, value, error));
        }
    }

    /** One video, one SRT, or both picked together. */
    private String importFiles(List<Uri> files) throws IOException {
        Uri video = null, subtitles = null;
        for (Uri uri : files) {
            boolean srt = name(uri).toLowerCase(Locale.ROOT).endsWith(".srt");
            if (srt ? subtitles != null : video != null) throw new IOException("Выбери одно видео и один SRT к нему.");
            if (srt) subtitles = uri;
            else video = uri;
        }
        // Subtitles are small: a wrong one is reported before a long copy.
        String srt = subtitles == null ? "null" : importFile(subtitles, true);
        return "{\"video\":" + (video == null ? "null" : importFile(video, false)) + ",\"srt\":" + srt + "}";
    }

    private String name(Uri uri) {
        String name = "video";
        try (Cursor c = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (c != null && c.moveToFirst() && c.getString(0) != null) name = c.getString(0);
        }
        return name;
    }

    private String importFile(Uri uri, boolean subtitles) throws IOException {
        ContentResolver resolver = getContentResolver();
        String type = resolver.getType(uri);
        ParcelFileDescriptor file = resolver.openFileDescriptor(uri, "r");
        if (file == null) throw new FileNotFoundException("Файл недоступен.");
        long size = file.getStatSize();
        return subtitles ? Engine.call("pick_srt", file.detachFd(), size, name(uri))
                : Engine.call("pick", file.detachFd(), size, name(uri), type == null ? "" : type);
    }

    private void share(String call, String episode, String clip, String name) {
        Engine.run(() -> Engine.call("clip_file", episode, clip, name), (value, error) -> {
            if (error == null) {
                try {
                    JSONObject info = new JSONObject(value);
                    Uri file = FileProvider.getUriForFile(this, getPackageName() + ".files", new File(info.getString("path")));
                    Intent send = new Intent(Intent.ACTION_SEND).setType(info.getString("type"))
                            .putExtra(Intent.EXTRA_STREAM, file).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                    if (name.endsWith(".mp4"))
                        send.putExtra(Intent.EXTRA_SUBJECT, info.getString("title"))
                                .putExtra(Intent.EXTRA_TEXT, info.getString("description"));
                    send.setClipData(ClipData.newRawUri(null, file));
                    startActivity(Intent.createChooser(send, null));
                } catch (JSONException | RuntimeException e) {
                    error = String.valueOf(e.getMessage());
                }
            }
            if (call != null) reply(call, "true", error);
            else if (error != null) script("status(" + JSONObject.quote(error) + ",true)");
        });
    }

    private boolean openIn(Uri file, String[] apps) {
        for (String app : apps) {
            Intent send = new Intent(Intent.ACTION_SEND).setType("video/mp4").setPackage(app)
                    .putExtra(Intent.EXTRA_STREAM, file).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            send.setClipData(ClipData.newRawUri(null, file));
            try {
                startActivity(send);
                return true;
            } catch (ActivityNotFoundException e) {
                // The other build of the same app may be there.
            }
        }
        return false;
    }

    private void leaveFullscreen() {
        if (fullscreen == null) return;
        root.removeView(fullscreen);
        fullscreen = null;
        web.setVisibility(View.VISIBLE);
        fullscreenDone.onCustomViewHidden();
        if (Build.VERSION.SDK_INT >= 33 && backCallback != null) {
            getOnBackInvokedDispatcher().unregisterOnBackInvokedCallback((OnBackInvokedCallback) backCallback);
            backCallback = null;
        }
    }

    @Override
    @SuppressLint("GestureBackNavigation") // Android 12 and older; newer versions use backCallback.
    public void onBackPressed() {
        if (fullscreen != null) leaveFullscreen();
        else moveTaskToBack(true);
    }

    /** Methods for ui/app.js. They arrive on a WebView thread. */
    @SuppressWarnings("unused")
    private final class Bridge {
        @JavascriptInterface
        public void pickVideo(String call) {
            runOnUiThread(() -> {
                pickCall = call;
                try {
                    choose(PICK_VIDEO, true);
                } catch (ActivityNotFoundException e) {
                    pickCall = null;
                    reply(call, null, "На телефоне нет приложения для выбора файлов.");
                }
            });
        }

        @JavascriptInterface
        public void saveClip(String call, String episode, String clip) {
            Engine.run(() -> Engine.call("save_clip", episode, clip), (value, error) -> reply(call, value, error));
        }

        @JavascriptInterface
        public void shareClip(String call, String episode, String clip) {
            share(call, episode, clip, "Short_Final.mp4");
        }

        /** Open a finished clip right in TikTok or Instagram. The text is in the clipboard: these apps do not take it from others. */
        @JavascriptInterface
        public void sendTo(String call, String episode, String clip, String place) {
            Engine.run(() -> Engine.call("share_file", episode, clip, place), (value, error) -> {
                if (error == null) {
                    try {
                        JSONObject info = new JSONObject(value);
                        Uri file = FileProvider.getUriForFile(MainActivity.this, getPackageName() + ".files", new File(info.getString("path")));
                        error = openIn(file, place.endsWith("tiktok")
                                ? new String[]{"com.zhiliaoapp.musically", "com.ss.android.ugc.trill"} : new String[]{"com.instagram.android"})
                                ? null : (place.endsWith("tiktok") ? "TikTok" : "Instagram") + " не найден на телефоне. Установи его и войди в аккаунт.";
                    } catch (JSONException | RuntimeException e) {
                        error = String.valueOf(e.getMessage());
                    }
                }
                reply(call, "true", error);
            });
        }

        @JavascriptInterface
        public void saveReport(String call) {
            Engine.run(() -> Engine.call("save_report"), (value, error) -> reply(call, value, error));
        }

        @JavascriptInterface
        public boolean backgroundAllowed() {
            return unlimited();
        }

        @JavascriptInterface
        public void allowBackground() {
            runOnUiThread(MainActivity.this::liftLimits);
        }

        @JavascriptInterface
        public void copyText(String call, String text) {
            runOnUiThread(() -> {
                String error = null;
                try {
                    getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("ShiroCut", text));
                } catch (RuntimeException e) {
                    error = "Не удалось скопировать текст.";
                }
                reply(call, "true", error);
            });
        }
    }

    private final class Pages extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if (home.getAuthority().equals(uri.getAuthority())) {
                List<String> path = uri.getPathSegments();
                // Subtitles and metadata: the desktop opens a tab, a phone needs the share sheet.
                if (path.size() == 4 && path.get(0).equals("media")) {
                    share(null, path.get(1), path.get(2), path.get(3));
                    return true;
                }
                return false;
            }
            if ("https".equals(uri.getScheme())) {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (ActivityNotFoundException ignored) {
                    script("status('Нет браузера для этой ссылки.',true)");
                }
            }
            return true;
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            // Low memory can stop the page, not the export: open the page again.
            root.removeView(view);
            view.destroy();
            web = null;
            open(home.toString());
            return true;
        }
    }

    private final class Dialogs extends WebChromeClient {
        /** The microphone, and nothing else, for the app's own page. */
        @Override
        public void onPermissionRequest(PermissionRequest request) {
            String[] wanted = request.getResources();
            if (!home.getAuthority().equals(request.getOrigin().getAuthority()) || wanted.length != 1
                    || !PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(wanted[0])) {
                request.deny();
            } else if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                request.grant(wanted);
            } else {
                if (microphone != null) microphone.deny();
                microphone = request;
                requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, MICROPHONE);
            }
        }

        @Override
        public void onPermissionRequestCanceled(PermissionRequest request) {
            if (request == microphone) microphone = null;
        }

        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
            if (formFile != null) formFile.onReceiveValue(null);
            formFile = callback;
            try {
                choose(PICK_FORM_FILE, false);
            } catch (ActivityNotFoundException e) {
                formFile = null;
                return false;
            }
            return true;
        }

        @Override
        public void onShowCustomView(View view, CustomViewCallback callback) {
            if (fullscreen != null) {
                callback.onCustomViewHidden();
                return;
            }
            fullscreen = view;
            fullscreenDone = callback;
            web.setVisibility(View.INVISIBLE);
            root.addView(view, new FrameLayout.LayoutParams(-1, -1));
            if (Build.VERSION.SDK_INT >= 33) {
                OnBackInvokedCallback leave = MainActivity.this::leaveFullscreen;
                backCallback = leave;
                getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, leave);
            }
        }

        @Override
        public void onHideCustomView() {
            leaveFullscreen();
        }
    }
}
