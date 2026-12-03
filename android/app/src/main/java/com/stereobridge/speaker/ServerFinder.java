package com.stereobridge.speaker;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

/**
 * Looks for the StereoBridge service: first the last PC, the Windows hotspot address and the
 * network's gateway; if none answers, every address of this device's own /24 network.
 * Asks only GET /health, which every StereoBridge service answers with its version.
 */
final class ServerFinder {
    static final class Found {
        final String base, version;
        final int devices;

        Found(String base, String version, int devices) {
            this.base = base;
            this.version = version;
            this.devices = devices;
        }
    }

    /** Called on the main thread. */
    interface Listener {
        void onProgress(String text);

        void onFound(Found f);

        void onDone(List<Found> all);
    }

    private final Context app;
    private final Listener listener;
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile boolean cancelled;
    private ExecutorService pool;

    ServerFinder(Context c, Listener l) {
        app = c.getApplicationContext();
        listener = l;
    }

    void start(String last) {
        pool = Executors.newFixedThreadPool(48);
        Thread t = new Thread(() -> run(last), "sb-find");
        t.setDaemon(true);
        t.start();
    }

    void cancel() {
        cancelled = true;
        if (pool != null) pool.shutdownNow();
    }

    private void run(String last) {
        List<Found> found = new ArrayList<>();
        try {
            Set<String> quick = new LinkedHashSet<>();
            if (last != null) quick.add(last);
            quick.add(LanAddress.DEFAULT_BASE);
            for (String gw : Net.gateways(app)) quick.add("http://" + gw + ":" + LanAddress.DEFAULT_PORT + "/");
            found.addAll(probeAll(quick, 1500));

            if (found.isEmpty() && !cancelled) {
                Set<String> prefixes = new LinkedHashSet<>();
                for (Inet4Address a : Net.ownAddresses()) {
                    byte[] b = a.getAddress();
                    prefixes.add((b[0] & 0xff) + "." + (b[1] & 0xff) + "." + (b[2] & 0xff) + ".");
                }
                for (String prefix : prefixes) {
                    if (cancelled) break;
                    post(() -> listener.onProgress(app.getString(R.string.status_scanning, prefix + "*")));
                    List<String> hosts = new ArrayList<>();
                    for (int i = 1; i < 255; i++) {
                        String base = "http://" + prefix + i + ":" + LanAddress.DEFAULT_PORT + "/";
                        if (!quick.contains(base)) hosts.add(base);
                    }
                    found.addAll(probeAll(hosts, 900));
                }
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } finally {
            if (pool != null) pool.shutdownNow();
        }
        if (!cancelled) post(() -> listener.onDone(found));
    }

    private List<Found> probeAll(Collection<String> bases, int timeoutMs) throws InterruptedException {
        List<Future<Found>> jobs = new ArrayList<>();
        for (String b : bases) {
            jobs.add(pool.submit(() -> {
                Found f = probe(b, timeoutMs);
                if (f != null && !cancelled) post(() -> listener.onFound(f));
                return f;
            }));
        }
        List<Found> out = new ArrayList<>();
        for (Future<Found> j : jobs) {
            try {
                Found f = j.get(timeoutMs * 3L + 2000, TimeUnit.MILLISECONDS);
                if (f != null) out.add(f);
            } catch (InterruptedException e) {
                throw e;
            } catch (Exception ignored) {
                // nothing there, or it took too long
            }
        }
        return out;
    }

    private void post(Runnable r) {
        main.post(() -> {
            if (!cancelled) r.run();
        });
    }

    /** GET /health.  Null when nothing answers, or something that is not StereoBridge. */
    static Found probe(String base, int timeoutMs) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(base + "health").openConnection();
            c.setConnectTimeout(timeoutMs);
            c.setReadTimeout(timeoutMs + 1000);
            c.setUseCaches(false);
            c.setInstanceFollowRedirects(false);
            if (c.getResponseCode() != 200) return null;
            JSONObject j = new JSONObject(read(c.getInputStream()));
            if (!j.has("version") || !j.has("sample_rate")) return null;
            JSONArray d = j.optJSONArray("devices");
            return new Found(base, j.optString("version", "?"), d == null ? 0 : d.length());
        } catch (Exception e) {
            return null;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    private static String read(InputStream in) throws java.io.IOException {
        try (InputStream s = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            int n;
            while ((n = s.read(buf)) > 0) {
                out.write(buf, 0, n);
                if (out.size() > 256 * 1024) break;
            }
            return out.toString("UTF-8");
        }
    }
}
