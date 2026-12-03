package com.stereobridge.speaker;

import android.net.Uri;

import java.util.Locale;

/**
 * Addresses of the StereoBridge service on the PC.  Always plain http: the service has no https, and
 * typing "https://" (or a browser adding it) is what made iPhones fail with "cannot connect securely".
 */
final class LanAddress {
    static final int DEFAULT_PORT = 8765;
    /** Windows Mobile Hotspot: the PC is always 192.168.137.1 on its own hotspot. */
    static final String DEFAULT_BASE = "http://192.168.137.1:8765/";

    private LanAddress() {}

    /**
     * "192.168.137.1", "192.168.137.1:8765", "https://192.168.137.1:8765/#x" ... → "http://host:port/".
     * Null when the text is not an address.
     */
    static String normalize(String raw) {
        if (raw == null) return null;
        // a Chinese keyboard easily types a full-width colon or dot
        String s = raw.trim().replace('：', ':').replace('。', '.').replace('．', '.').replace('／', '/');
        if (s.isEmpty()) return null;
        String lower = s.toLowerCase(Locale.ROOT);
        if (lower.startsWith("https://")) s = "http://" + s.substring(8);
        else if (lower.startsWith("ws://")) s = "http://" + s.substring(5);
        else if (lower.startsWith("wss://")) s = "http://" + s.substring(6);
        else if (!lower.startsWith("http://")) {
            if (s.contains("://")) return null;
            s = "http://" + s;
        }
        Uri u = Uri.parse(s);
        String host = u.getHost();
        if (host == null || host.isEmpty() || !host.matches("[A-Za-z0-9.-]+")) return null;
        int port = u.getPort();
        if (port <= 0 || port > 65535) port = DEFAULT_PORT;
        return "http://" + host.toLowerCase(Locale.ROOT) + ":" + port + "/";
    }

    static String host(String base) {
        return Uri.parse(base).getHost();
    }

    /** What the user sees and types: "192.168.137.1:8765". */
    static String display(String base) {
        Uri u = Uri.parse(base);
        return u.getHost() + ":" + port(u);
    }

    /** Is `url` a page of the service at `base` (so it stays in the app rather than opening a browser)? */
    static boolean sameServer(Uri url, String base) {
        if (url == null || base == null || !"http".equalsIgnoreCase(url.getScheme())) return false;
        Uri b = Uri.parse(base);
        return url.getHost() != null && url.getHost().equalsIgnoreCase(b.getHost()) && port(url) == port(b);
    }

    private static int port(Uri u) {
        return u.getPort() > 0 ? u.getPort() : 80;
    }
}
