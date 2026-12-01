package org.vdlapp.vdl;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.res.Configuration;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;

import androidx.media3.common.AudioAttributes;
import androidx.media3.common.C;
import androidx.media3.common.Format;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MimeTypes;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.common.TrackSelectionParameters;
import androidx.media3.common.Tracks;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.ui.PlayerView;

import java.io.File;
import java.io.FileOutputStream;
import java.util.ArrayList;
import java.util.List;

/**
 * VDL's in-app video player (AndroidX Media3, Apache-2.0).
 *
 * Started by VDL only (not exported). Extras, all plain strings (passed in a
 * Bundle with putString so pyjnius cannot pick a wrong putExtra overload):
 *   uri        file path of the video                 (required)
 *   share_uri  content:// address, for "Open with another app" when VDL can't play it
 *   key        VDL's id of the download (for the hand-back file)
 *   title      shown in error messages
 *   start_ms   position to start at
 *   subs / sub_langs / sub_labels   newline-separated subtitle files, languages, labels
 *   lang       preferred subtitle language ("" = none)
 *   subtitle   last choice for this video: "off", a language, or ""
 *
 * The player never touches VDL's database. When it closes it writes
 * files/playback/<key>.json, which VDL reads when it comes back:
 *   {"key","position_ms","duration_ms","subtitle","error"}
 */
@androidx.annotation.OptIn(markerClass = UnstableApi.class)
public class VdlPlayerActivity extends Activity {
    private static final String TAG = "VdlPlayer";
    private ExoPlayer player;
    private PlayerView view;
    private String key;
    private String title;
    private String shareUri;
    private String error;
    private boolean fullscreen;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Intent intent = getIntent();
        String uri = text(intent, "uri");
        key = text(intent, "key");
        title = text(intent, "title");
        shareUri = text(intent, "share_uri");
        if (uri == null || uri.isEmpty()) {        // never crash VDL: nothing to play
            Log.w(TAG, "no video given");
            finish();
            return;
        }
        long start = number(text(intent, "start_ms"));
        if (state != null) {
            start = state.getLong("position_ms", start);
            fullscreen = state.getBoolean("fullscreen", false);
        }

        MediaItem.Builder item = new MediaItem.Builder()
                .setUri(uri.startsWith("/") ? Uri.fromFile(new File(uri)) : Uri.parse(uri));
        String[] subs = lines(text(intent, "subs"));
        String[] langs = lines(text(intent, "sub_langs"));
        String[] labels = lines(text(intent, "sub_labels"));
        List<MediaItem.SubtitleConfiguration> configs = new ArrayList<>();
        for (int i = 0; i < subs.length; i++) {
            String mime = subtitleMime(subs[i]);
            if (mime == null) continue;
            MediaItem.SubtitleConfiguration.Builder sub =
                    new MediaItem.SubtitleConfiguration.Builder(Uri.fromFile(new File(subs[i])))
                            .setMimeType(mime);
            if (i < langs.length && !langs[i].isEmpty()) sub.setLanguage(langs[i]);
            if (i < labels.length && !labels[i].isEmpty()) sub.setLabel(labels[i]);
            configs.add(sub.build());
        }
        item.setSubtitleConfigurations(configs);

        player = new ExoPlayer.Builder(this)
                .setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MOVIE).build(),
                        true)                              // pause for calls / other audio
                .setHandleAudioBecomingNoisy(true)         // pause when headphones are unplugged
                .build();

        // Subtitles: the last choice for this video, else the preferred language, else off.
        String choice = text(intent, "subtitle");
        String lang = text(intent, "lang");
        TrackSelectionParameters.Builder params = player.getTrackSelectionParameters().buildUpon();
        if ("off".equals(choice)) {
            params.setTrackTypeDisabled(C.TRACK_TYPE_TEXT, true);
        } else if (choice != null && !choice.isEmpty()) {
            params.setPreferredTextLanguage(choice);
        } else if (lang != null && !lang.isEmpty()) {
            params.setPreferredTextLanguage(lang);
        }
        player.setTrackSelectionParameters(params.build());

        player.addListener(new Player.Listener() {
            @Override
            public void onPlayerError(PlaybackException e) {
                Log.w(TAG, "cannot play: " + e.getErrorCodeName(), e);
                error = e.getErrorCodeName();
                saveHandBack();
                showCannotPlay(e);
            }

            @Override
            public void onIsPlayingChanged(boolean playing) {
                if (playing) {
                    getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                } else {
                    getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                }
            }
        });

        view = new PlayerView(this);
        view.setKeepContentOnPlayerReset(true);
        view.setShowSubtitleButton(true);
        view.setShowNextButton(false);
        view.setShowPreviousButton(false);
        view.setFullscreenButtonClickListener(this::setFullscreen);
        view.setPlayer(player);
        view.setBackgroundColor(0xFF000000);
        setContentView(view);
        applyFullscreen();

        player.setMediaItem(item.build());
        if (start > 0) player.seekTo(start);
        player.prepare();
        player.play();
    }

    // ----- fullscreen / rotation
    private void setFullscreen(boolean on) {
        fullscreen = on;
        setRequestedOrientation(on ? ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
                                   : ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
        applyFullscreen();
    }

    private void applyFullscreen() {
        boolean landscape = getResources().getConfiguration().orientation
                == Configuration.ORIENTATION_LANDSCAPE;
        boolean hide = fullscreen || landscape;               // landscape = watching: no bars
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController c = getWindow().getInsetsController();
            if (c != null) {
                if (hide) {
                    c.hide(WindowInsets.Type.systemBars());
                    c.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
                } else {
                    c.show(WindowInsets.Type.systemBars());
                }
            }
        } else {
            getWindow().getDecorView().setSystemUiVisibility(hide
                    ? View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                      | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                    : View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
        }
    }

    @Override
    public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        applyFullscreen();
    }

    // ----- errors: say it plainly and offer another app
    private void showCannotPlay(PlaybackException e) {
        if (isFinishing()) return;
        String reason;
        switch (e.errorCode) {
            case PlaybackException.ERROR_CODE_IO_FILE_NOT_FOUND:
                reason = "The file was deleted or moved.";
                break;
            case PlaybackException.ERROR_CODE_IO_NO_PERMISSION:
                reason = "VDL is not allowed to read this file.";
                break;
            case PlaybackException.ERROR_CODE_PARSING_CONTAINER_UNSUPPORTED:
            case PlaybackException.ERROR_CODE_DECODING_FORMAT_UNSUPPORTED:
            case PlaybackException.ERROR_CODE_DECODING_FORMAT_EXCEEDS_CAPABILITIES:
                reason = "This phone can't play this kind of video in VDL.";
                break;
            default:
                reason = "VDL couldn't play this video.";
        }
        AlertDialog.Builder dialog = new AlertDialog.Builder(this)
                .setTitle(title != null && !title.isEmpty() ? title : "Can't play this video")
                .setMessage(reason + (shareUri != null && !shareUri.isEmpty()
                        ? " You can open it with another app." : ""))
                .setOnCancelListener(d -> finish())
                .setNegativeButton("Close", (d, w) -> finish());
        if (shareUri != null && !shareUri.isEmpty() && e.errorCode != PlaybackException.ERROR_CODE_IO_FILE_NOT_FOUND) {
            dialog.setPositiveButton("Open with another app", (d, w) -> openElsewhere());
        }
        dialog.show();
    }

    private void openElsewhere() {
        try {
            Intent view = new Intent(Intent.ACTION_VIEW);
            view.setDataAndType(Uri.parse(shareUri), "video/*");
            view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivity(Intent.createChooser(view, "Open with"));
        } catch (Exception e) {
            Log.w(TAG, "no other app", e);
        }
        finish();
    }

    // ----- hand-back to VDL (position, subtitle choice) when leaving
    private String selectedSubtitle() {
        if (player == null) return "";
        if (player.getTrackSelectionParameters().disabledTrackTypes.contains(C.TRACK_TYPE_TEXT)) return "off";
        boolean anyText = false;
        for (Tracks.Group group : player.getCurrentTracks().getGroups()) {
            if (group.getType() != C.TRACK_TYPE_TEXT) continue;
            anyText = true;
            for (int i = 0; i < group.length; i++) {
                if (group.isTrackSelected(i)) {
                    Format f = group.getTrackFormat(i);
                    return f.language != null ? f.language : "";
                }
            }
        }
        return anyText ? "off" : "";
    }

    private void saveHandBack() {
        if (key == null || key.isEmpty()) return;
        long position = player != null ? player.getCurrentPosition() : 0;
        long duration = player != null ? player.getDuration() : C.TIME_UNSET;
        String json = "{\"key\":" + quote(key)
                + ",\"position_ms\":" + position
                + ",\"duration_ms\":" + (duration == C.TIME_UNSET ? -1 : duration)
                + ",\"subtitle\":" + quote(selectedSubtitle())
                + ",\"error\":" + quote(error == null ? "" : error) + "}";
        File dir = new File(getFilesDir(), "playback");
        dir.mkdirs();
        File tmp = new File(dir, safe(key) + ".json.tmp");
        try (FileOutputStream out = new FileOutputStream(tmp)) {
            out.write(json.getBytes("UTF-8"));
        } catch (Exception e) {
            Log.w(TAG, "could not save the position", e);
            return;
        }
        if (!tmp.renameTo(new File(dir, safe(key) + ".json"))) tmp.delete();
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if (player != null) out.putLong("position_ms", player.getCurrentPosition());
        out.putBoolean("fullscreen", fullscreen);
    }

    @Override
    protected void onStop() {
        super.onStop();
        if (player != null) {
            player.pause();
            saveHandBack();
        }
    }

    @Override
    protected void onDestroy() {
        if (player != null) {
            player.release();
            player = null;
        }
        super.onDestroy();
    }

    // ----- helpers
    /** An extra as text, whether stored as String or CharSequence. */
    static String text(Intent intent, String name) {
        Bundle extras = intent.getExtras();
        Object value = extras == null ? null : extras.get(name);
        return value == null ? null : value.toString();
    }

    static long number(String s) {
        try {
            return s == null || s.isEmpty() ? 0 : Long.parseLong(s.trim());
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    static String[] lines(String s) {
        return s == null || s.isEmpty() ? new String[0] : s.split("\n", -1);
    }

    static String safe(String key) {
        return key.replaceAll("[^A-Za-z0-9_-]", "_");
    }

    static String quote(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            if (c == '"' || c == '\\') b.append('\\').append(c);
            else if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
            else b.append(c);
        }
        return b.append('"').toString();
    }

    static String subtitleMime(String path) {
        String p = path.toLowerCase();
        if (p.endsWith(".srt")) return MimeTypes.APPLICATION_SUBRIP;
        if (p.endsWith(".ass") || p.endsWith(".ssa")) return MimeTypes.TEXT_SSA;
        if (p.endsWith(".vtt")) return MimeTypes.TEXT_VTT;
        if (p.endsWith(".ttml") || p.endsWith(".dfxp")) return MimeTypes.APPLICATION_TTML;
        return null;
    }
}
