package com.stereobridge.speaker;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.drawable.Icon;
import android.media.MediaMetadata;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;

import org.json.JSONObject;

import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * Runs while this device plays as a speaker.  The audio itself is the server's page in the WebView
 * (MainActivity); this service is what keeps it going with the screen off or another app in front:
 * a "media playback" foreground service (the system leaves the process and its network alone), a
 * CPU wake lock, Wi-Fi locks (no Wi-Fi power saving while the PC sends 50 packets a second), and a
 * media notification with a Stop button on the lock screen.
 *
 * The notification (and the lock screen / Xiaomi's island, which show the media session) carries the
 * song the PC plays, read every POLL_MS from the service's /nowplaying, with its cover; without one it
 * shows this device's role and the user's own picture (Covers).
 */
public class PlaybackService extends Service {
    private static final String TAG = "StereoBridge";
    private static final String CHANNEL = "playback";
    private static final int NOTE_ID = 1;
    private static final String ACTION_SHOW = "com.stereobridge.speaker.SHOW";
    private static final String ACTION_STOP = "com.stereobridge.speaker.STOP";

    /** Set by MainActivity: stops playback in the page.  Without it the service just ends. */
    static volatile Runnable stopHandler;
    private static PlaybackService current;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private PowerManager.WakeLock cpuLock;
    private WifiManager.WifiLock wifiLock, wifiLowLatency;
    private MediaSession session;
    private static final long POLL_MS = 2000, POLL_OLD_SERVER_MS = 15000;

    // what the page reports (main thread)
    private volatile String base;
    private String role = "", status = "", address = "";
    // what the PC plays (main thread; written by the poller through the handler)
    private String song = "", artist = "";
    private Bitmap songArt;
    private boolean foreground, updated;
    private String shown;                       // what the notification shows now (to skip needless updates)
    private Bitmap shownArt;

    private volatile ScheduledExecutorService poller;
    // poller thread only
    private String pollTag;
    private Bitmap pollArt;

    /**
     * Start the service, or update its notification when it already runs.
     * @param base the PC's address ("http://host:port/"), asked for what it plays
     * @param role e.g. "StereoBridge · 前左 FL"
     * @param status the page's status line ("播放中")
     * @param address "192.168.137.1:8765"
     */
    static void show(Context c, String base, String role, String status, String address) {
        PlaybackService s = current;
        if (s != null) {
            s.update(base, role, status, address);
            return;
        }
        Intent i = new Intent(c, PlaybackService.class).setAction(ACTION_SHOW).putExtra("base", base)
                .putExtra("role", role).putExtra("status", status).putExtra("address", address);
        try {
            if (Build.VERSION.SDK_INT >= 26) c.startForegroundService(i);
            else c.startService(i);
        } catch (RuntimeException e) {
            // Android 12+: not allowed from the background.  Playback still runs, only less protected.
            Log.w(TAG, "cannot start the playback service", e);
        }
    }

    static void stop(Context c) {
        c.stopService(new Intent(c, PlaybackService.class));
    }

    /** The user chose another picture (or the default again). */
    static void coverChanged() {
        PlaybackService s = current;
        if (s != null) s.handler.post(s::refresh);
    }

    @Override
    public void onCreate() {
        super.onCreate();
        current = this;
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(CHANNEL, getString(R.string.notif_channel),
                    NotificationManager.IMPORTANCE_LOW);
            ch.setDescription(getString(R.string.notif_channel_desc));
            ch.setShowBadge(false);
            getSystemService(NotificationManager.class).createNotificationChannel(ch);
        }
        acquireLocks();
        session = new MediaSession(this, "StereoBridge");
        session.setCallback(new MediaSession.Callback() {
            @Override
            public void onPause() {
                requestStop();
            }

            @Override
            public void onStop() {
                requestStop();
            }
        });
        session.setPlaybackState(new PlaybackState.Builder()
                .setActions(PlaybackState.ACTION_PAUSE | PlaybackState.ACTION_STOP | PlaybackState.ACTION_PLAY_PAUSE)
                .setState(PlaybackState.STATE_PLAYING, PlaybackState.PLAYBACK_POSITION_UNKNOWN, 1f)
                .build());
        session.setActive(true);
        poller = Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "sb-nowplaying");
            t.setDaemon(true);
            return t;
        });
        poller.schedule(this::poll, 300, TimeUnit.MILLISECONDS);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            requestStop();
            if (!foreground) stopSelf();     // a stale notification started this service just to stop it
            return START_NOT_STICKY;
        }
        if (intent != null && !updated) {    // update() may already have brought newer text
            base = intent.getStringExtra("base");
            role = str(intent.getStringExtra("role"));
            status = str(intent.getStringExtra("status"));
            address = str(intent.getStringExtra("address"));
        }
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                startForeground(NOTE_ID, build(art()), ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
            } else {
                startForeground(NOTE_ID, build(art()));
            }
            foreground = true;
        } catch (RuntimeException e) {
            Log.w(TAG, "cannot run in the foreground", e);
            stopSelf();
        }
        refresh();
        return START_NOT_STICKY;
    }

    private void update(String base, String role, String status, String address) {
        updated = true;
        this.base = base;
        this.role = str(role);
        this.status = str(status);
        this.address = str(address);
        refresh();
    }

    // ------------------------------------------------------------------ what is shown

    private String title() {
        if (!song.isEmpty()) return song;
        return role.isEmpty() ? getString(R.string.app_name) : role;
    }

    private String text() {
        if (!song.isEmpty()) return artist.isEmpty() ? role : artist;
        return status.isEmpty() ? getString(R.string.notif_playing) : status;
    }

    private String sub() {
        return song.isEmpty() ? address : role;
    }

    /** The song's cover; without one the user's picture or the built-in cover. */
    private Bitmap art() {
        return songArt != null ? songArt : Covers.idle(this);
    }

    /** Push the current text and picture to the notification and the media session, if they changed. */
    private void refresh() {
        if (session == null) return;
        Bitmap a = art();
        String now = title() + "\n" + text() + "\n" + sub();
        if (now.equals(shown) && a == shownArt) return;
        shown = now;
        shownArt = a;
        session.setMetadata(new MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, title())
                .putString(MediaMetadata.METADATA_KEY_ARTIST, text())
                .putString(MediaMetadata.METADATA_KEY_ALBUM, song.isEmpty() ? "StereoBridge" : role)
                .putString(MediaMetadata.METADATA_KEY_DISPLAY_TITLE, title())
                .putString(MediaMetadata.METADATA_KEY_DISPLAY_SUBTITLE, text())
                .putBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART, a)
                .putBitmap(MediaMetadata.METADATA_KEY_ART, a)
                .putBitmap(MediaMetadata.METADATA_KEY_DISPLAY_ICON, a)
                .build());
        if (!foreground) return;
        try {
            getSystemService(NotificationManager.class).notify(NOTE_ID, build(a));
        } catch (RuntimeException e) {
            Log.w(TAG, "cannot update the notification", e);
        }
    }

    // ------------------------------------------------------------------ the PC's song (poller thread)

    private void poll() {
        long next = POLL_MS;
        String b = base;
        try {
            if (b != null) next = readNowPlaying(b);
        } catch (RuntimeException e) {
            Log.w(TAG, "now playing", e);
        }
        ScheduledExecutorService p = poller;
        if (p != null && !p.isShutdown()) {
            try {
                p.schedule(this::poll, next, TimeUnit.MILLISECONDS);
            } catch (RuntimeException ignored) {
                // shut down meanwhile
            }
        }
    }

    /** One look at GET /nowplaying (and /nowplaying/art when the cover changed).  Returns the next delay. */
    private long readNowPlaying(String b) {
        JSONObject j;
        HttpURLConnection c = null;
        try {
            c = open(b + "nowplaying");
            int code = c.getResponseCode();
            if (code == 404) {                       // a PC service from before /nowplaying: ask rarely
                post("", "", null, null);
                return POLL_OLD_SERVER_MS;
            }
            if (code != 200) throw new java.io.IOException("HTTP " + code);
            try (InputStream in = c.getInputStream()) {
                j = new JSONObject(new String(Covers.readAll(in, 256 * 1024), "UTF-8"));
            }
        } catch (Exception e) {
            post("", "", null, null);                // PC unreachable for a moment: show the role meanwhile
            return POLL_MS;
        } finally {
            if (c != null) c.disconnect();
        }
        if (!j.optBoolean("available")) {
            post("", "", null, null);
            return POLL_OLD_SERVER_MS;
        }
        String title = j.optString("title", "").trim();
        String artist = j.optString("artist", "").trim();
        String tag = j.isNull("art") ? null : j.optString("art", null);
        if (title.isEmpty()) tag = null;
        if (tag == null) {
            pollArt = null;
        } else if (!tag.equals(pollTag)) {
            pollArt = fetchArt(b);
        }
        pollTag = tag;
        post(title, artist, tag, pollArt);
        return POLL_MS;
    }

    private Bitmap fetchArt(String b) {
        HttpURLConnection c = null;
        try {
            c = open(b + "nowplaying/art");
            if (c.getResponseCode() != 200) return null;
            try (InputStream in = c.getInputStream()) {
                return Covers.decode(Covers.readAll(in, 8 << 20), Covers.SIZE);
            }
        } catch (Exception e) {
            Log.w(TAG, "cover", e);
            return null;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    private static HttpURLConnection open(String url) throws java.io.IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(1500);
        c.setReadTimeout(4000);
        c.setUseCaches(false);
        return c;
    }

    private void post(String title, String artist, String tag, Bitmap art) {
        handler.post(() -> {
            song = title;
            this.artist = artist;
            songArt = art;
            refresh();
        });
    }

    private Notification build(Bitmap art) {
        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL)
                : new Notification.Builder(this);
        PendingIntent open = PendingIntent.getActivity(this, 0,
                new Intent(this, MainActivity.class).setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        PendingIntent stop = PendingIntent.getService(this, 1,
                new Intent(this, PlaybackService.class).setAction(ACTION_STOP),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        b.setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(title())
                .setContentText(text())
                .setSubText(sub())
                .setLargeIcon(art)
                .setContentIntent(open)
                .setOngoing(true)
                .setShowWhen(false)
                .setOnlyAlertOnce(true)
                .setCategory(Notification.CATEGORY_TRANSPORT)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .addAction(new Notification.Action.Builder(
                        Icon.createWithResource(this, R.drawable.ic_stop), getString(R.string.notif_stop), stop).build())
                .setStyle(new Notification.MediaStyle()
                        .setMediaSession(session.getSessionToken())
                        .setShowActionsInCompactView(0));
        if (Build.VERSION.SDK_INT >= 31) b.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
        return b.build();
    }

    private void requestStop() {
        Runnable h = stopHandler;
        if (h != null) h.run();
        else stopSelf();
    }

    /** The CPU lock times out by itself (2 h) should this service ever leak; renewed every hour while it runs. */
    private final Runnable renewCpuLock = new Runnable() {
        @Override
        public void run() {
            if (cpuLock == null) return;
            cpuLock.acquire(2 * 60 * 60 * 1000L);
            handler.postDelayed(this, 60 * 60 * 1000L);
        }
    };

    @SuppressWarnings("deprecation")
    private void acquireLocks() {
        try {
            PowerManager pm = getSystemService(PowerManager.class);
            cpuLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "StereoBridge:playback");
            cpuLock.setReferenceCounted(false);
            renewCpuLock.run();
        } catch (RuntimeException e) {
            Log.w(TAG, "no CPU wake lock", e);
        }
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            // Keeps Wi-Fi out of power saving with the screen off (up to Android 13; a no-op from 14 on)
            wifiLock = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "StereoBridge:playback");
            wifiLock.setReferenceCounted(false);
            wifiLock.acquire();
            if (Build.VERSION.SDK_INT >= 29) {
                // Android 10+: lowest Wi-Fi latency while the app is in front and the screen is on
                wifiLowLatency = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_LOW_LATENCY, "StereoBridge:lowlatency");
                wifiLowLatency.setReferenceCounted(false);
                wifiLowLatency.acquire();
            }
        } catch (RuntimeException e) {
            Log.w(TAG, "no Wi-Fi lock", e);
        }
    }

    private void releaseLocks() {
        handler.removeCallbacks(renewCpuLock);
        try {
            if (cpuLock != null && cpuLock.isHeld()) cpuLock.release();
            if (wifiLock != null && wifiLock.isHeld()) wifiLock.release();
            if (wifiLowLatency != null && wifiLowLatency.isHeld()) wifiLowLatency.release();
        } catch (RuntimeException e) {
            Log.w(TAG, "releasing locks", e);
        }
        cpuLock = null;
        wifiLock = wifiLowLatency = null;
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        // swiped away from the recent apps: the page (and its audio) is gone with the task
        stopSelf();
    }

    @Override
    public void onDestroy() {
        if (current == this) current = null;
        if (poller != null) {
            poller.shutdownNow();
            poller = null;
        }
        releaseLocks();
        if (session != null) {
            session.setActive(false);
            session.release();
            session = null;
        }
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private static String str(String s) {
        return s == null ? "" : s;
    }
}
