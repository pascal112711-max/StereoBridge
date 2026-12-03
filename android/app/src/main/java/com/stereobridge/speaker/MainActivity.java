package com.stereobridge.speaker;

import android.Manifest;
import android.annotation.SuppressLint;
import android.annotation.TargetApi;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Insets;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.MediaStore;
import android.provider.Settings;
import android.util.Log;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.webkit.ConsoleMessage;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;
import android.window.OnBackInvokedDispatcher;

import com.google.zxing.integration.android.IntentIntegrator;
import com.google.zxing.integration.android.IntentResult;

import java.util.List;

/**
 * The whole app: a connect screen (last PC, automatic search, QR code, typed address) and a WebView
 * that shows the PC's own device page, http://<PC>:8765/.  Playing, roles, speaker maximum, effects
 * and every other setting are that page's, unchanged, so the app always matches the PC's version and
 * speaks the same protocol as a browser.  What the app adds is keeping it playing in the background
 * (PlaybackService) and finding the PC.
 */
public class MainActivity extends Activity {
    private static final String TAG = "StereoBridge";
    private static final String PREFS = "stereobridge";
    private static final String KEY_LAST = "last_base";
    private static final String KEY_ASKED_NOTIFY = "asked_notify";
    private static final String KEY_ASKED_BATTERY = "asked_battery";
    private static final int REQ_COVER = 41;

    /**
     * Follows the page's state through its store (window.__sb.store, a zustand store; see
     * client/src/main.tsx) and reports it to the app.  Read-only: the page is not changed.
     */
    private static final String HOOK_JS = "(function(){"
            + "if(window.__sbAndroid)return;window.__sbAndroid=1;"
            + "var tries=0,last='';"
            + "function theme(){return document.documentElement.getAttribute('data-theme')||'';}"
            + "function push(s){"
            + "var label=(s&&s.status&&s.status.label)||'';"
            + "var key=(s.running?1:0)+'|'+(s.sessionRole||'')+'|'+label+'|'+theme();"
            + "if(key===last)return;last=key;"
            + "try{StereoBridgeAndroid.state(!!s.running,String(s.sessionRole||''),String(label),theme());}catch(e){}}"
            + "function hook(){"
            + "var sb=window.__sb;"
            + "if(!sb||!sb.store||!sb.store.subscribe){"
            + "if(++tries<40){setTimeout(hook,250);}else{try{StereoBridgeAndroid.unknownPage();}catch(e){}}return;}"
            + "sb.store.subscribe(push);push(sb.store.getState());"
            + "try{new MutationObserver(function(){push(sb.store.getState());})"
            + ".observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});}catch(e){}}"
            + "hook();})();";

    /** The page's own Start / Stop button (#connect, client/src/ui/shared.tsx), pressed if playing. */
    private static final String STOP_JS = "(function(){"
            + "var sb=window.__sb,s=sb&&sb.store&&sb.store.getState();"
            + "if(s&&s.running){var b=document.getElementById('connect');if(b){b.click();return 1;}}"
            + "return 0;})()";

    private final Handler main = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;
    private View root, panel;
    private FrameLayout webHolder;
    private WebView web;
    private EditText addrField;
    private TextView statusText;
    private LinearLayout foundList;
    private Button batteryButton;
    private ImageView coverPreview;
    private ServerFinder finder;
    private ConnectivityManager.NetworkCallback netCallback;

    /** The PC whose page the WebView shows; null while the connect screen is up. */
    private String currentBase;
    /** A speaker session runs in the page (the control panel role does not count). */
    private boolean playing;
    private boolean unknownPage;
    private int checkSeq;

    // ------------------------------------------------------------------ lifecycle

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        setContentView(R.layout.activity_main);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        root = findViewById(R.id.root);
        panel = findViewById(R.id.panel);
        webHolder = findViewById(R.id.webHolder);
        addrField = findViewById(R.id.address);
        statusText = findViewById(R.id.status);
        foundList = findViewById(R.id.found);
        batteryButton = findViewById(R.id.battery);
        setupWindow();

        String last = lastBase();
        addrField.setText(LanAddress.display(last != null ? last : LanAddress.DEFAULT_BASE));
        addrField.setOnEditorActionListener((v, id, ev) -> {
            if (id == EditorInfo.IME_ACTION_GO || id == EditorInfo.IME_ACTION_DONE
                    || (ev != null && ev.getKeyCode() == KeyEvent.KEYCODE_ENTER && ev.getAction() == KeyEvent.ACTION_UP)) {
                connectTyped();
                return true;
            }
            return false;
        });
        findViewById(R.id.connect).setOnClickListener(v -> connectTyped());
        findViewById(R.id.scan).setOnClickListener(v -> scanQr());
        findViewById(R.id.find).setOnClickListener(v -> find(false));
        batteryButton.setOnClickListener(v -> openBatterySettings());
        coverPreview = findViewById(R.id.coverPreview);
        findViewById(R.id.coverPick).setOnClickListener(v -> pickCover());
        findViewById(R.id.coverReset).setOnClickListener(v -> {
            Covers.clearCustom(this);
            showCover();
            PlaybackService.coverChanged();
        });
        showCover();
        ((TextView) findViewById(R.id.version)).setText(getString(R.string.app_version, BuildConfig.VERSION_NAME));

        PlaybackService.stopHandler = this::stopFromNotification;
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG);   // chrome://inspect on debug builds
        watchNetworks();
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT,
                    () -> {
                        if (!handleBack()) finish();
                    });
        }
        askNotificationsOnce();
        if (!openFromIntent(getIntent())) find(true);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        openFromIntent(intent);
    }

    @Override
    protected void onStart() {
        super.onStart();
        if (web != null) web.onResume();
        updateBatteryButton();
    }

    @Override
    protected void onStop() {
        super.onStop();
        // While playing the page must keep running in the background: never pause the WebView then.
        if (web != null && !playing) web.onPause();
    }

    @Override
    protected void onDestroy() {
        PlaybackService.stopHandler = null;
        cancelFind();
        if (netCallback != null) {
            try {
                getSystemService(ConnectivityManager.class).unregisterNetworkCallback(netCallback);
            } catch (RuntimeException ignored) {
                // not registered
            }
        }
        PlaybackService.stop(this);
        if (web != null) {
            webHolder.removeView(web);
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }

    @Override
    public void onConfigurationChanged(Configuration c) {
        super.onConfigurationChanged(c);
        if (currentBase == null) applyBars(isSystemDark());
    }

    /** Android 7–12 only: from 13 on the OnBackInvokedCallback registered in onCreate gets the back gesture. */
    @SuppressWarnings("deprecation")
    @SuppressLint("GestureBackNavigation")
    @Override
    public void onBackPressed() {
        if (!handleBack()) super.onBackPressed();
    }

    /** Playing: go to the background and keep playing.  Page open: back to the connect screen. */
    private boolean handleBack() {
        if (currentBase == null) return false;
        if (playing) {
            moveTaskToBack(true);
            Toast.makeText(this, R.string.toast_background, Toast.LENGTH_SHORT).show();
        } else {
            showPanel(null);
        }
        return true;
    }

    // ------------------------------------------------------------------ finding the PC

    private String lastBase() {
        return LanAddress.normalize(prefs.getString(KEY_LAST, null));
    }

    private boolean openFromIntent(Intent i) {
        if (i == null || !Intent.ACTION_VIEW.equals(i.getAction()) || i.getData() == null) return false;
        String base = LanAddress.normalize(i.getData().toString());
        if (base == null) return false;
        if (base.equals(currentBase)) return true;       // already showing it (and maybe playing)
        checkAndOpen(base);
        return true;
    }

    /** At start-up (auto) and on "Find": last PC, hotspot address, gateway, then the whole subnet. */
    private void find(boolean auto) {
        cancelFind();
        checkSeq++;
        foundList.removeAllViews();
        String last = lastBase();
        setStatus(auto && last != null ? getString(R.string.status_trying_last, LanAddress.display(last))
                : getString(R.string.status_searching));
        ServerFinder f = new ServerFinder(this, new ServerFinder.Listener() {
            @Override
            public void onProgress(String text) {
                setStatus(text);
            }

            @Override
            public void onFound(ServerFinder.Found s) {
                addFound(s);
            }

            @Override
            public void onDone(List<ServerFinder.Found> all) {
                finder = null;
                if (currentBase != null) return;
                if (all.isEmpty()) {
                    setStatus(getString(R.string.status_none));
                    return;
                }
                if (auto) {
                    for (ServerFinder.Found s : all) {
                        if (s.base.equals(last)) {
                            open(s.base);
                            return;
                        }
                    }
                    if (all.size() == 1) {
                        open(all.get(0).base);
                        return;
                    }
                }
                setStatus(getString(R.string.status_pick, all.size()));
            }
        });
        finder = f;
        f.start(last);
    }

    private void cancelFind() {
        if (finder != null) finder.cancel();
        finder = null;
    }

    private void addFound(ServerFinder.Found s) {
        for (int i = 0; i < foundList.getChildCount(); i++) {
            if (s.base.equals(foundList.getChildAt(i).getTag())) return;
        }
        Button b = new Button(this);
        b.setTag(s.base);
        b.setAllCaps(false);
        b.setText(getString(R.string.found_item, LanAddress.display(s.base), s.version, s.devices));
        b.setOnClickListener(v -> open(s.base));
        foundList.addView(b, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));
    }

    private void connectTyped() {
        String base = LanAddress.normalize(addrField.getText().toString());
        if (base == null) {
            setStatus(getString(R.string.status_invalid));
            return;
        }
        hideKeyboard();
        checkAndOpen(base);
    }

    /** Ask the address's /health first: a clear message beats the WebView's error page. */
    private void checkAndOpen(String base) {
        cancelFind();
        int seq = ++checkSeq;
        showPanel(null);
        addrField.setText(LanAddress.display(base));
        setStatus(getString(R.string.status_checking, LanAddress.display(base)));
        Thread t = new Thread(() -> {
            Net.bindTo(this, LanAddress.host(base));
            ServerFinder.Found f = ServerFinder.probe(base, 3000);
            main.post(() -> {
                if (seq != checkSeq || isFinishing()) return;
                if (f != null) open(base);
                else setStatus(getString(R.string.status_unreachable, LanAddress.display(base)));
            });
        }, "sb-check");
        t.setDaemon(true);
        t.start();
    }

    private void scanQr() {
        IntentIntegrator ii = new IntentIntegrator(this);
        ii.setDesiredBarcodeFormats(IntentIntegrator.QR_CODE);
        ii.setPrompt(getString(R.string.scan_prompt));
        ii.setBeepEnabled(false);
        ii.setOrientationLocked(false);
        ii.initiateScan();
    }

    @SuppressWarnings("deprecation")
    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQ_COVER) {
            if (resultCode == RESULT_OK && data != null && data.getData() != null) useCover(data.getData());
            return;
        }
        IntentResult r = IntentIntegrator.parseActivityResult(requestCode, resultCode, data);
        if (r == null) {
            super.onActivityResult(requestCode, resultCode, data);
            return;
        }
        String text = r.getContents();
        if (text == null) return;                       // cancelled
        String base = LanAddress.normalize(text);
        if (base == null) setStatus(getString(R.string.status_scan_bad, text));
        else checkAndOpen(base);
    }

    // ------------------------------------------------------------------ the cover picture

    /** The user's picture for the notification / lock screen / island when the PC's song has no cover. */
    private void pickCover() {
        Intent[] tries = Build.VERSION.SDK_INT >= 33
                ? new Intent[]{new Intent(MediaStore.ACTION_PICK_IMAGES).setType("image/*"),
                        new Intent(Intent.ACTION_GET_CONTENT).setType("image/*")}
                : new Intent[]{new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("image/*"),
                        new Intent(Intent.ACTION_GET_CONTENT).setType("image/*")};
        for (Intent i : tries) {
            try {
                startActivityForResult(i, REQ_COVER);
                return;
            } catch (RuntimeException ignored) {
                // no picker of that kind: try the next
            }
        }
        Toast.makeText(this, R.string.cover_failed, Toast.LENGTH_SHORT).show();
    }

    private void useCover(Uri uri) {
        Thread t = new Thread(() -> {
            boolean ok = Covers.setCustom(this, uri);
            main.post(() -> {
                if (isFinishing()) return;
                if (!ok) Toast.makeText(this, R.string.cover_failed, Toast.LENGTH_SHORT).show();
                showCover();
                PlaybackService.coverChanged();
            });
        }, "sb-cover");
        t.setDaemon(true);
        t.start();
    }

    private void showCover() {
        coverPreview.setImageBitmap(Covers.idle(this));
    }

    // ------------------------------------------------------------------ the page

    private void open(String base) {
        cancelFind();
        checkSeq++;
        prefs.edit().putString(KEY_LAST, base).apply();
        addrField.setText(LanAddress.display(base));
        Net.bindTo(this, LanAddress.host(base));
        currentBase = base;
        unknownPage = false;
        ensureWeb();
        web.onResume();
        web.loadUrl(base);
        panel.setVisibility(View.GONE);
        webHolder.setVisibility(View.VISIBLE);
    }

    /** Back to the connect screen; closes the page (and with it any playback). */
    private void showPanel(String message) {
        currentBase = null;
        setPlaying(false, "", "");
        if (web != null) web.loadUrl("about:blank");
        webHolder.setVisibility(View.GONE);
        panel.setVisibility(View.VISIBLE);
        applyBars(isSystemDark());
        updateBatteryButton();
        if (message != null) setStatus(message);
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void ensureWeb() {
        if (web != null) return;
        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.bg));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);                    // the page keeps this device's choices in localStorage
        s.setMediaPlaybackRequiresUserGesture(false);    // the page's silent "media session" <audio> loop
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setUserAgentString(userAgent(s.getUserAgentString()));
        if (Build.VERSION.SDK_INT >= 26) {
            // keep the page's process as important as the app even when it is not visible (background play)
            web.setRendererPriorityPolicy(WebView.RENDERER_PRIORITY_IMPORTANT, false);
        }
        web.addJavascriptInterface(new Bridge(), "StereoBridgeAndroid");
        web.setWebViewClient(new PageClient());
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onConsoleMessage(ConsoleMessage m) {
                Log.d(TAG, "page: " + m.message() + " (" + m.sourceId() + ":" + m.lineNumber() + ")");
                return true;
            }
        });
        webHolder.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
    }

    /**
     * The page reads the device name and kind from the user agent (client/src/platform.ts).  A WebView
     * adds " Build/..." to the model name and calls tablets "Mobile"; tidy both, and say it is the app.
     */
    private String userAgent(String ua) {
        String out = ua.replaceFirst(" Build/[^;)]+", "");
        if (getResources().getConfiguration().smallestScreenWidthDp >= 600) out = out.replace(" Mobile Safari/", " Safari/");
        return out + " StereoBridgeAndroid/" + BuildConfig.VERSION_NAME;
    }

    private final class PageClient extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
            Uri u = r.getUrl();
            if (currentBase != null && LanAddress.sameServer(u, currentBase)) return false;
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, u));       // other links: the browser
            } catch (RuntimeException ignored) {
                // no app for it
            }
            return true;
        }

        @Override
        public void onPageStarted(WebView v, String url, android.graphics.Bitmap icon) {
            // a (re)load ends any session of the previous page
            if (playing) setPlaying(false, "", "");
        }

        @Override
        public void onPageFinished(WebView v, String url) {
            if (currentBase != null && LanAddress.sameServer(Uri.parse(url), currentBase)) {
                v.evaluateJavascript(HOOK_JS, null);
            }
        }

        @Override
        public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (r.isForMainFrame() && currentBase != null) {
                String base = currentBase;
                showPanel(getString(R.string.status_load_failed, LanAddress.display(base), String.valueOf(e.getDescription())));
            }
        }

        @Override
        public void onReceivedHttpError(WebView v, WebResourceRequest r, WebResourceResponse resp) {
            if (r.isForMainFrame() && currentBase != null) {
                String base = currentBase;
                showPanel(getString(R.string.status_load_failed, LanAddress.display(base), "HTTP " + resp.getStatusCode()));
            }
        }

        @TargetApi(26)          // only ever called on Android 8+
        @Override
        public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
            // the system ended the page's process (low memory) or it crashed: start over without the app crashing
            Log.w(TAG, "page process gone, crashed=" + d.didCrash());
            if (web == v) {
                webHolder.removeView(web);
                web.destroy();
                web = null;
            }
            showPanel(getString(R.string.status_renderer_gone));
            return true;
        }
    }

    /** Called by HOOK_JS from the page (on a WebView thread). */
    private final class Bridge {
        @JavascriptInterface
        public void state(boolean running, String role, String label, String theme) {
            main.post(() -> onPageState(running, role, label, theme));
        }

        /** The page has no window.__sb store (a very old or a different page): assume it may play. */
        @JavascriptInterface
        public void unknownPage() {
            main.post(() -> {
                if (currentBase == null) return;
                Log.w(TAG, "page without window.__sb: keeping the background service while it is open");
                unknownPage = true;
                setPlaying(true, "", "");
            });
        }

        @JavascriptInterface
        public String appVersion() {
            return BuildConfig.VERSION_NAME;
        }
    }

    private void onPageState(boolean running, String role, String label, String theme) {
        if (currentBase == null || unknownPage) return;
        applyBars("dark".equals(theme) || (theme.isEmpty() && isSystemDark()));
        setPlaying(running && !"CONTROL".equals(role), role, label);
    }

    private void setPlaying(boolean on, String role, String label) {
        if (on) {
            boolean first = !playing;
            playing = true;
            PlaybackService.show(this, currentBase, roleTitle(role), label,
                    currentBase != null ? LanAddress.display(currentBase) : "");
            if (first) askBatteryOnce();
        } else if (playing) {
            playing = false;
            PlaybackService.stop(this);
        }
    }

    /** Stop from the notification / lock screen: press the page's own Stop button. */
    private void stopFromNotification() {
        main.post(() -> {
            if (web == null || !playing) {
                PlaybackService.stop(this);
                return;
            }
            web.evaluateJavascript(STOP_JS, null);
            main.postDelayed(() -> {
                // the page did not report a stop: reload it, which ends its session for sure
                if (playing && web != null && currentBase != null) {
                    setPlaying(false, "", "");
                    web.loadUrl(currentBase);
                }
            }, 2000);
        });
    }

    private String roleTitle(String role) {
        int id;
        switch (role == null ? "" : role) {
            case "FL": id = R.string.role_FL; break;
            case "FR": id = R.string.role_FR; break;
            case "SL": id = R.string.role_SL; break;
            case "SR": id = R.string.role_SR; break;
            case "FC": id = R.string.role_FC; break;
            case "LFE": id = R.string.role_LFE; break;
            case "FRONT": id = R.string.role_FRONT; break;
            case "REAR": id = R.string.role_REAR; break;
            default: return getString(R.string.app_name);
        }
        return "StereoBridge · " + getString(id);
    }

    // ------------------------------------------------------------------ background playback

    private void askNotificationsOnce() {
        if (Build.VERSION.SDK_INT < 33 || prefs.getBoolean(KEY_ASKED_NOTIFY, false)) return;
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) return;
        prefs.edit().putBoolean(KEY_ASKED_NOTIFY, true).apply();
        requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 7);
    }

    private boolean ignoringBatteryOptimizations() {
        PowerManager pm = getSystemService(PowerManager.class);
        return pm != null && pm.isIgnoringBatteryOptimizations(getPackageName());
    }

    private void askBatteryOnce() {
        if (ignoringBatteryOptimizations() || prefs.getBoolean(KEY_ASKED_BATTERY, false) || isFinishing()) return;
        prefs.edit().putBoolean(KEY_ASKED_BATTERY, true).apply();
        new AlertDialog.Builder(this)
                .setTitle(R.string.battery_title)
                .setMessage(R.string.battery_msg)
                .setPositiveButton(R.string.battery_go, (d, w) -> openBatterySettings())
                .setNegativeButton(R.string.battery_later, null)
                .show();
    }

    @SuppressLint("BatteryLife")
    private void openBatterySettings() {
        String pkg = getPackageName();
        Intent[] tries = ignoringBatteryOptimizations()
                ? new Intent[]{new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + pkg))}
                : new Intent[]{
                        new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + pkg)),
                        new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS),
                        new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + pkg))};
        for (Intent i : tries) {
            try {
                startActivity(i);
                return;
            } catch (RuntimeException ignored) {
                // this phone has no such screen: try the next
            }
        }
    }

    private void updateBatteryButton() {
        if (batteryButton != null) {
            batteryButton.setText(ignoringBatteryOptimizations() ? R.string.btn_battery_on : R.string.btn_battery_off);
        }
    }

    /** Re-pick the network to the PC when Wi-Fi comes, goes or changes address. */
    private void watchNetworks() {
        ConnectivityManager cm = getSystemService(ConnectivityManager.class);
        if (cm == null) return;
        NetworkRequest req = new NetworkRequest.Builder()
                .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
                .addTransportType(NetworkCapabilities.TRANSPORT_ETHERNET)
                .build();
        netCallback = new ConnectivityManager.NetworkCallback() {
            @Override
            public void onAvailable(Network n) {
                main.post(MainActivity.this::rebind);
            }

            @Override
            public void onLinkPropertiesChanged(Network n, LinkProperties lp) {
                main.post(MainActivity.this::rebind);
            }

            @Override
            public void onLost(Network n) {
                main.postDelayed(MainActivity.this::rebind, 500);
            }
        };
        try {
            cm.registerNetworkCallback(req, netCallback);
        } catch (RuntimeException e) {
            netCallback = null;
            Log.w(TAG, "cannot watch networks", e);
        }
    }

    private void rebind() {
        if (currentBase != null) Net.bindTo(this, LanAddress.host(currentBase));
    }

    // ------------------------------------------------------------------ window

    @SuppressWarnings("deprecation")
    private void setupWindow() {
        Window w = getWindow();
        // Edge to edge on every version (Android 15+ enforces it); the root view pads itself instead.
        if (Build.VERSION.SDK_INT >= 30) {
            w.setDecorFitsSystemWindows(false);
        } else {
            root.setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        }
        root.setOnApplyWindowInsetsListener((v, in) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                Insets i = in.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout()
                        | WindowInsets.Type.ime());
                v.setPadding(i.left, i.top, i.right, i.bottom);
                return WindowInsets.CONSUMED;
            }
            v.setPadding(in.getSystemWindowInsetLeft(), in.getSystemWindowInsetTop(),
                    in.getSystemWindowInsetRight(), in.getSystemWindowInsetBottom());
            return in.consumeSystemWindowInsets();
        });
        applyBars(isSystemDark());
    }

    private boolean isSystemDark() {
        return (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
    }

    /** Background behind the status / navigation bars and their icon colour, matching the page's theme. */
    @SuppressWarnings("deprecation")
    private void applyBars(boolean dark) {
        root.setBackgroundColor(dark ? 0xFF000000 : 0xFFF5F5F7);
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController c = getWindow().getInsetsController();
            if (c != null) {
                int light = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                c.setSystemBarsAppearance(dark ? 0 : light, light);
            }
        } else {
            int f = root.getSystemUiVisibility();
            int light = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
                    | (Build.VERSION.SDK_INT >= 26 ? View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR : 0);
            root.setSystemUiVisibility(dark ? f & ~light : f | light);
        }
    }

    private void setStatus(String s) {
        statusText.setText(s);
    }

    private void hideKeyboard() {
        InputMethodManager imm = getSystemService(InputMethodManager.class);
        if (imm != null) imm.hideSoftInputFromWindow(addrField.getWindowToken(), 0);
    }
}
