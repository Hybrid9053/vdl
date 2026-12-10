package org.vdlapp.vdl;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.res.Configuration;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.TextView;

import androidx.media3.common.AudioAttributes;
import androidx.media3.common.C;
import androidx.media3.common.Format;
import androidx.media3.common.MediaItem;
import androidx.media3.common.MediaMetadata;
import androidx.media3.common.MimeTypes;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.common.TrackSelectionParameters;
import androidx.media3.common.Tracks;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.datasource.HttpDataSource;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.ui.PlayerView;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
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
 *   artwork    (v3.0) picture shown for audio, when the file has none of its own ("" = none)
 *
 * The player never touches VDL's database. It writes files/playback/<key>.json,
 * which VDL reads when it comes back:
 *   {"key","position_ms","duration_ms","subtitle","error"}
 * (v3.0) The file is written when the screen pauses or stops, when playback pauses
 * or ends, and every 30 s while playing (a crash or a flat battery loses at most
 * 30 s); an unchanged file is not written again.
 *
 * (v3.0) Audio (no video track) gets a simple screen: the title, the picture (the
 * file's own or VDL's) or a note sign, and the controls always visible.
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
    private static final long SAVE_EVERY_MS = 30_000;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private static final long SAME_POSITION_MS = 1000;
    private String lastSaved;          // the hand-back last written, without its position...
    private long lastPosition = -1;    // ...and its position: nearly the same one is not written again
    private boolean audio;
    private boolean live;              // v3.1: a Live TV channel (HLS): no position to keep
    private TextView audioNote;        // "♪" when an audio file has no picture
    // v3.1 live: a dropped connection is retried (waits in ms), with a note on screen
    private static final long[] RECONNECT_MS = {2000, 4000, 8000, 15000, 15000, 15000};
    private int reconnects;
    private TextView liveNote;
    private final Runnable reconnect = new Runnable() {
        @Override
        public void run() {
            if (player == null) return;
            player.seekToDefaultPosition();            // back to the live edge
            player.prepare();
            player.play();
        }
    };
    private final Runnable periodicSave = new Runnable() {
        @Override
        public void run() {
            saveHandBack();
            handler.postDelayed(this, SAVE_EVERY_MS);
        }
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Intent intent = getIntent();
        String uri = text(intent, "uri");
        key = text(intent, "key");
        title = text(intent, "title");
        shareUri = text(intent, "share_uri");
        live = "1".equals(text(intent, "live"));
        if (uri == null || uri.isEmpty()) {        // never crash VDL: nothing to play
            Log.w(TAG, "no video given");
            finish();
            return;
        }
        long start = number(text(intent, "start_ms"));
        if (live) start = 0;                       // live: always the live edge
        if (state != null) {
            if (!live) start = state.getLong("position_ms", start);
            fullscreen = state.getBoolean("fullscreen", false);
        }

        MediaItem.Builder item = new MediaItem.Builder()
                .setUri(uri.startsWith("/") ? Uri.fromFile(new File(uri)) : Uri.parse(uri));
        if (live && uri.toLowerCase(java.util.Locale.ROOT).contains(".m3u8")) {
            item.setMimeType(MimeTypes.APPLICATION_M3U8);   // HLS (media3-exoplayer-hls)
        }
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

        // Title and picture: shown by the player for audio (video looks the same as before)
        MediaMetadata.Builder meta = new MediaMetadata.Builder();
        if (title != null && !title.isEmpty()) meta.setTitle(title);
        byte[] artwork = readPicture(text(intent, "artwork"));
        if (artwork != null) meta.setArtworkData(artwork, MediaMetadata.PICTURE_TYPE_FRONT_COVER);
        item.setMediaMetadata(meta.build());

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
                if (live && e.errorCode == PlaybackException.ERROR_CODE_BEHIND_LIVE_WINDOW) {
                    player.seekToDefaultPosition();        // fell behind the stream: back to live
                    player.prepare();
                    return;
                }
                if (live && canReconnect(e) && reconnects < RECONNECT_MS.length) {
                    Log.w(TAG, "live: connection lost (" + e.getErrorCodeName() + "), retry " + (reconnects + 1));
                    showLiveNote("Connection lost. Reconnecting\u2026");
                    handler.postDelayed(reconnect, RECONNECT_MS[reconnects++]);
                    return;
                }
                hideLiveNote();
                Log.w(TAG, "cannot play: " + e.getErrorCodeName(), e);
                error = e.getErrorCodeName();
                saveHandBack();
                showCannotPlay(e);
            }

            @Override
            public void onIsPlayingChanged(boolean playing) {
                handler.removeCallbacks(periodicSave);
                if (playing) {
                    if (live) {                            // playing again: the connection is back
                        reconnects = 0;
                        hideLiveNote();
                    }
                    getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                    handler.postDelayed(periodicSave, SAVE_EVERY_MS);
                } else {
                    getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                    saveHandBack();                        // paused, buffering or ended
                }
            }

            @Override
            public void onTracksChanged(Tracks tracks) {
                if (!audio && !tracks.isEmpty() && !tracks.containsType(C.TRACK_TYPE_VIDEO)) showAsAudio();
            }

            @Override
            public void onMediaMetadataChanged(MediaMetadata metadata) {
                updateAudioNote();                         // the file's own picture can arrive later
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

    // ----- audio: title, picture and controls that stay
    private void showAsAudio() {
        audio = true;
        player.setAudioAttributes(new AudioAttributes.Builder()
                .setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true);
        view.setFullscreenButtonClickListener(null);      // nothing to make bigger:
        for (String id : new String[] {"exo_fullscreen", "exo_minimal_fullscreen"}) {   // hide its button
            View button = view.findViewById(getResources().getIdentifier(id, "id", getPackageName()));
            if (button != null) button.setVisibility(View.GONE);
        }
        // the controls stay, so their dark layer stays: lighter, to keep the picture visible
        View shade = view.findViewById(getResources().getIdentifier("exo_controls_background", "id",
                getPackageName()));
        if (shade != null) shade.setBackgroundColor(0x40000000);
        if (fullscreen) setFullscreen(false);
        view.setControllerShowTimeoutMs(0);
        view.setControllerHideOnTouch(false);
        view.showController();

        FrameLayout overlay = view.getOverlayFrameLayout();
        if (overlay == null) return;
        int pad = dp(24);
        TextView name = new TextView(this);
        name.setText(title != null && !title.isEmpty() ? title : "");
        name.setTextColor(0xFFFFFFFF);
        name.setTextSize(TypedValue.COMPLEX_UNIT_SP, 20);
        name.setGravity(Gravity.CENTER_HORIZONTAL);
        name.setMaxLines(3);
        name.setEllipsize(android.text.TextUtils.TruncateAt.END);
        name.setPadding(pad, pad, pad, pad);
        name.setOnApplyWindowInsetsListener((v, insets) -> {   // below the status bar
            v.setPadding(pad, pad + insets.getSystemWindowInsetTop(), pad, pad);
            return insets;
        });
        view.addView(name, new FrameLayout.LayoutParams(               // above the controls' shade
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.TOP));
        name.requestApplyInsets();

        audioNote = new TextView(this);
        audioNote.setText("\u266A");
        audioNote.setTextColor(0x66FFFFFF);
        audioNote.setTextSize(TypedValue.COMPLEX_UNIT_SP, 96);
        FrameLayout.LayoutParams noteAt = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.CENTER);
        noteAt.bottomMargin = dp(240);                   // above the play button
        overlay.addView(audioNote, noteAt);
        updateAudioNote();
    }

    private void updateAudioNote() {
        if (audioNote == null || player == null) return;
        audioNote.setVisibility(player.getMediaMetadata().artworkData == null ? View.VISIBLE : View.GONE);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    /** A small picture file's bytes, or null (missing, unreadable or too big). */
    static byte[] readPicture(String path) {
        if (path == null || path.isEmpty()) return null;
        File f = new File(path);
        long size = f.length();
        if (!f.isFile() || size <= 0 || size > 4 * 1024 * 1024) return null;
        byte[] data = new byte[(int) size];
        try (FileInputStream in = new FileInputStream(f)) {
            int read = 0;
            while (read < data.length) {
                int n = in.read(data, read, data.length - read);
                if (n < 0) return null;
                read += n;
            }
            return data;
        } catch (Exception e) {
            Log.w(TAG, "could not read the picture", e);
            return null;
        }
    }

    // ----- live: reconnecting after the network drops
    private static int httpStatus(PlaybackException e) {
        Throwable cause = e.getCause();
        return cause instanceof HttpDataSource.InvalidResponseCodeException
                ? ((HttpDataSource.InvalidResponseCodeException) cause).responseCode : 0;
    }

    /** A passing problem (no network, time-out, server error): worth trying again. */
    private static boolean canReconnect(PlaybackException e) {
        switch (e.errorCode) {
            case PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_FAILED:
            case PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_TIMEOUT:
            case PlaybackException.ERROR_CODE_IO_UNSPECIFIED:
            case PlaybackException.ERROR_CODE_TIMEOUT:
                return true;
            case PlaybackException.ERROR_CODE_IO_BAD_HTTP_STATUS:
                return httpStatus(e) >= 500;
            default:
                return false;
        }
    }

    private void showLiveNote(String text) {
        if (liveNote == null) {
            liveNote = new TextView(this);
            liveNote.setTextColor(0xFFFFFFFF);
            liveNote.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
            liveNote.setBackgroundColor(0xB3000000);
            liveNote.setPadding(dp(16), dp(10), dp(16), dp(10));
            view.addView(liveNote, new FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.CENTER));
        }
        liveNote.setText(text);
        liveNote.setVisibility(View.VISIBLE);
    }

    private void hideLiveNote() {
        if (liveNote != null) liveNote.setVisibility(View.GONE);
    }

    /** Why a live channel can't play, in plain words. */
    private static String liveReason(PlaybackException e, boolean gaveUp) {
        int status = httpStatus(e);
        switch (e.errorCode) {
            case PlaybackException.ERROR_CODE_IO_BAD_HTTP_STATUS:
                if (status == 401 || status == 403 || status == 451) {
                    return "The broadcaster refused this stream. It may only play in some countries, "
                            + "or need a subscription.";
                }
                if (status == 404 || status == 410) return "This channel's stream address no longer works.";
                break;
            case PlaybackException.ERROR_CODE_IO_CLEARTEXT_NOT_PERMITTED:
                return "This stream uses an insecure (http) address, which Android doesn't allow in VDL.";
            case PlaybackException.ERROR_CODE_PARSING_MANIFEST_MALFORMED:
            case PlaybackException.ERROR_CODE_PARSING_CONTAINER_MALFORMED:
            case PlaybackException.ERROR_CODE_PARSING_MANIFEST_UNSUPPORTED:
                return "This channel's stream is damaged or isn't a video stream VDL can play.";
            default:
                break;
        }
        if (gaveUp || canReconnect(e)) {
            return "VDL lost the connection to this channel. Check your internet connection and try again.";
        }
        return "This channel is not available right now. Try again later.";
    }

    // ----- errors: say it plainly and offer another app
    private void showCannotPlay(PlaybackException e) {
        if (isFinishing()) return;
        String reason;
        if (live) {
            reason = liveReason(e, reconnects >= RECONNECT_MS.length);
        } else switch (e.errorCode) {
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
        if (live || key == null || key.isEmpty() || player == null) return;   // live: nothing to keep
        long position = player.getCurrentPosition();
        long duration = player.getDuration();
        String rest = ",\"duration_ms\":" + (duration == C.TIME_UNSET ? -1 : duration)
                + ",\"subtitle\":" + quote(selectedSubtitle())
                + ",\"error\":" + quote(error == null ? "" : error) + "}";
        if (rest.equals(lastSaved) && Math.abs(position - lastPosition) < SAME_POSITION_MS) {
            return;                                        // nothing new (pause then stop): no write
        }
        String json = "{\"key\":" + quote(key) + ",\"position_ms\":" + position + rest;
        File dir = new File(getFilesDir(), "playback");
        dir.mkdirs();
        File tmp = new File(dir, safe(key) + ".json.tmp");
        try (FileOutputStream out = new FileOutputStream(tmp)) {
            out.write(json.getBytes("UTF-8"));
            try {
                out.getFD().sync();                        // on disk before the rename (power loss)
            } catch (IOException e) {
                Log.w(TAG, "could not sync the position file", e);   // still renamed, as before
            }
        } catch (Exception e) {
            Log.w(TAG, "could not save the position", e);
            return;
        }
        if (tmp.renameTo(new File(dir, safe(key) + ".json"))) {
            lastSaved = rest;
            lastPosition = position;
        } else {
            tmp.delete();
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if (player != null) out.putLong("position_ms", player.getCurrentPosition());
        out.putBoolean("fullscreen", fullscreen);
    }

    @Override
    protected void onPause() {
        super.onPause();
        // saved before VDL comes back (its on_resume reads the folder). Leaving (Back):
        // pause first, so this is the last position and onStop has nothing new to write.
        // Otherwise (multi-window) playback goes on; onStop pauses and saves later.
        if (player != null) {
            if (isFinishing()) player.pause();
            saveHandBack();
        }
    }

    @Override
    protected void onRestart() {
        super.onRestart();
        // live: waiting to reconnect while away - try again now that the screen is back
        if (live && player != null && player.getPlayerError() != null && reconnects > 0) {
            handler.removeCallbacks(reconnect);
            handler.post(reconnect);
        }
    }

    @Override
    protected void onStop() {
        super.onStop();
        handler.removeCallbacks(reconnect);               // never start playing in the background
        if (player != null) {
            player.pause();
            saveHandBack();
        }
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacks(periodicSave);
        handler.removeCallbacks(reconnect);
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
