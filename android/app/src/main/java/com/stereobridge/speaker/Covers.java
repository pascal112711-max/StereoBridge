package com.stereobridge.speaker;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Rect;
import android.graphics.drawable.Drawable;
import android.net.Uri;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;

/**
 * The picture the notification, lock screen and Xiaomi's "island" show: the cover of the song the PC
 * plays when there is one (PlaybackService), otherwise the user's own picture, otherwise the default.
 */
final class Covers {
    private static final String TAG = "StereoBridge";
    static final int SIZE = 512;                    // plenty for any media notification
    private static final String FILE = "cover.jpg";

    private static Bitmap custom;
    private static boolean customLoaded;
    private static Bitmap fallback;

    private Covers() {}

    /** The user's own picture, or null. */
    static synchronized Bitmap custom(Context c) {
        if (!customLoaded) {
            customLoaded = true;
            File f = new File(c.getFilesDir(), FILE);
            custom = f.isFile() ? BitmapFactory.decodeFile(f.getPath()) : null;
        }
        return custom;
    }

    /** The built-in cover (drawable/cover_default). */
    static synchronized Bitmap fallback(Context c) {
        if (fallback == null) {
            Drawable d = c.getDrawable(R.drawable.cover_default);
            Bitmap b = Bitmap.createBitmap(SIZE, SIZE, Bitmap.Config.ARGB_8888);
            if (d != null) {
                d.setBounds(0, 0, SIZE, SIZE);
                d.draw(new Canvas(b));
            }
            fallback = b;
        }
        return fallback;
    }

    /** What to show when the PC reports no cover: the user's picture, else the built-in one. */
    static Bitmap idle(Context c) {
        Bitmap b = custom(c);
        return b != null ? b : fallback(c);
    }

    /** Store a picture the user chose (cropped to a square).  Runs off the main thread. */
    static boolean setCustom(Context c, Uri uri) {
        try (InputStream in = c.getContentResolver().openInputStream(uri)) {
            if (in == null) return false;
            Bitmap b = square(decode(readAll(in, 40 << 20), SIZE));
            if (b == null) return false;
            File f = new File(c.getFilesDir(), FILE);
            try (FileOutputStream out = new FileOutputStream(f)) {
                b.compress(Bitmap.CompressFormat.JPEG, 90, out);
            }
            synchronized (Covers.class) {
                custom = b;
                customLoaded = true;
            }
            return true;
        } catch (IOException | RuntimeException e) {
            Log.w(TAG, "cannot use that picture", e);
            return false;
        }
    }

    static synchronized void clearCustom(Context c) {
        //noinspection ResultOfMethodCallIgnored
        new File(c.getFilesDir(), FILE).delete();
        custom = null;
        customLoaded = true;
    }

    /** Decode image bytes, scaled down so the shorter side is about `target` pixels.  Null if not an image. */
    static Bitmap decode(byte[] data, int target) {
        if (data == null || data.length == 0) return null;
        BitmapFactory.Options o = new BitmapFactory.Options();
        o.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, o);
        if (o.outWidth <= 0 || o.outHeight <= 0) return null;
        int sample = 1;
        while (Math.min(o.outWidth, o.outHeight) / (sample * 2) >= target) sample *= 2;
        BitmapFactory.Options d = new BitmapFactory.Options();
        d.inSampleSize = sample;
        Bitmap b = BitmapFactory.decodeByteArray(data, 0, data.length, d);
        if (b == null) return null;
        int shorter = Math.min(b.getWidth(), b.getHeight());
        if (shorter > target * 1.5) {
            float k = (float) target / shorter;
            Bitmap s = Bitmap.createScaledBitmap(b, Math.round(b.getWidth() * k), Math.round(b.getHeight() * k), true);
            if (s != b) b.recycle();
            b = s;
        }
        return b;
    }

    /** The middle square of a picture, SIZE x SIZE. */
    static Bitmap square(Bitmap b) {
        if (b == null) return null;
        int side = Math.min(b.getWidth(), b.getHeight());
        int x = (b.getWidth() - side) / 2, y = (b.getHeight() - side) / 2;
        Bitmap out = Bitmap.createBitmap(SIZE, SIZE, Bitmap.Config.ARGB_8888);
        new Canvas(out).drawBitmap(b, new Rect(x, y, x + side, y + side), new Rect(0, 0, SIZE, SIZE), null);
        return out;
    }

    static byte[] readAll(InputStream in, int max) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[16384];
        int n;
        while ((n = in.read(buf)) > 0) {
            out.write(buf, 0, n);
            if (out.size() > max) throw new IOException("too big");
        }
        return out.toByteArray();
    }
}
