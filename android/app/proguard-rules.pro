# Release builds are not minified (see build.gradle).  Should that change, keep the page bridge:
-keepclassmembers class com.stereobridge.speaker.MainActivity$Bridge {
    @android.webkit.JavascriptInterface <methods>;
}
