package com.stereobridge.speaker;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.RouteInfo;
import android.util.Log;

import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

/** Which local networks this device is on, and which one leads to the PC. */
final class Net {
    private static final String TAG = "StereoBridge";

    private Net() {}

    /** Wi-Fi and Ethernet (including USB tethering to the PC) networks. */
    private static List<Network> lanNetworks(ConnectivityManager cm) {
        List<Network> out = new ArrayList<>();
        if (cm == null) return out;
        try {
            for (Network n : cm.getAllNetworks()) {
                NetworkCapabilities nc = cm.getNetworkCapabilities(n);
                if (nc == null) continue;
                if (nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                        || nc.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)
                        || nc.hasTransport(NetworkCapabilities.TRANSPORT_USB)) {
                    out.add(n);
                }
            }
        } catch (RuntimeException e) {
            Log.w(TAG, "cannot list networks", e);
        }
        return out;
    }

    /** IPv4 gateways of the local networks.  On the PC's own hotspot the gateway is the PC. */
    static List<String> gateways(Context c) {
        Set<String> out = new LinkedHashSet<>();
        ConnectivityManager cm = c.getSystemService(ConnectivityManager.class);
        for (Network n : lanNetworks(cm)) {
            LinkProperties lp = cm.getLinkProperties(n);
            if (lp == null) continue;
            for (RouteInfo r : lp.getRoutes()) {
                InetAddress g = r.getGateway();
                if (r.isDefaultRoute() && g instanceof Inet4Address && !g.isAnyLocalAddress()) out.add(g.getHostAddress());
            }
        }
        return new ArrayList<>(out);
    }

    /** This device's own private IPv4 addresses (Wi-Fi, Ethernet, USB or Wi-Fi tethering). */
    static List<Inet4Address> ownAddresses() {
        List<Inet4Address> out = new ArrayList<>();
        try {
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!ni.isUp() || ni.isLoopback()) continue;
                for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                    InetAddress a = ia.getAddress();
                    if (a instanceof Inet4Address && a.isSiteLocalAddress()) out.add((Inet4Address) a);
                }
            }
        } catch (Exception e) {
            Log.w(TAG, "cannot list interfaces", e);
        }
        return out;
    }

    /**
     * Send this app's traffic, the WebView's included, over the Wi-Fi / Ethernet network that holds
     * `host`.  Without this, a phone on a hotspot that Android judges "no internet" may route the
     * PC's address over mobile data and never reach it.  Any other host: the system's default network.
     */
    static void bindTo(Context c, String host) {
        ConnectivityManager cm = c.getSystemService(ConnectivityManager.class);
        if (cm == null) return;
        Network target = null;
        byte[] ip = parseIpv4(host);
        if (ip != null) {
            outer:
            for (Network n : lanNetworks(cm)) {
                LinkProperties lp = cm.getLinkProperties(n);
                if (lp == null) continue;
                for (LinkAddress la : lp.getLinkAddresses()) {
                    if (la.getAddress() instanceof Inet4Address
                            && sameSubnet(la.getAddress().getAddress(), ip, la.getPrefixLength())) {
                        target = n;
                        break outer;
                    }
                }
            }
        }
        try {
            Network now = cm.getBoundNetworkForProcess();
            if (target == null ? now != null : !target.equals(now)) {
                cm.bindProcessToNetwork(target);
                Log.i(TAG, "traffic now goes over " + (target == null ? "the default network" : "network " + target));
            }
        } catch (RuntimeException e) {
            Log.w(TAG, "cannot bind to the network", e);
        }
    }

    /** "192.168.137.1" → its 4 bytes; null for anything else (no DNS lookups here). */
    static byte[] parseIpv4(String s) {
        if (s == null) return null;
        String[] p = s.split("\\.");
        if (p.length != 4) return null;
        byte[] out = new byte[4];
        for (int i = 0; i < 4; i++) {
            if (!p[i].matches("\\d{1,3}")) return null;
            int v = Integer.parseInt(p[i]);
            if (v > 255) return null;
            out[i] = (byte) v;
        }
        return out;
    }

    static boolean sameSubnet(byte[] a, byte[] b, int prefix) {
        if (a.length != b.length) return false;
        for (int i = 0; i < a.length && prefix > 0; i++, prefix -= 8) {
            int mask = prefix >= 8 ? 0xff : (0xff << (8 - prefix)) & 0xff;
            if ((a[i] & mask) != (b[i] & mask)) return false;
        }
        return true;
    }
}
