"""
android_muxer.py - merge an MP4 video-only file and an M4A audio-only file
into one MP4 on Android, without ffmpeg.

Uses Android's built-in android.media.MediaExtractor + MediaMuxer through
pyjnius. The streams are copied as-is (no re-encoding), so it is fast and
lossless. MediaMuxer's MP4 output accepts H.264/H.265 video and AAC audio,
which is exactly what vdl_core picks on Android.
"""

try:
    from jnius import autoclass
except ImportError:          # desktop: only the pure helpers below are usable (tests)
    autoclass = None


def next_audio_time(timestamp, last):
    """
    Audio timestamps written to MediaMuxer must always increase: its MP4
    writer stops with "do not support out of order frames" otherwise, and the
    merge fails with "...muxer would have stopped already". Android's own
    MediaExtractor occasionally reports a slightly earlier time for a few
    samples of long YouTube audio (seen at ~6 min: 40 ms backwards), so nudge
    such samples just after the previous one (inaudible).
    """
    if last is None or timestamp > last:
        return timestamp
    return last + 1


_load = autoclass is not None

MediaExtractor = autoclass("android.media.MediaExtractor") if _load else None
MediaMuxer = autoclass("android.media.MediaMuxer") if _load else None
BufferInfo = autoclass("android.media.MediaCodec$BufferInfo") if _load else None
ByteBuffer = autoclass("java.nio.ByteBuffer") if _load else None

MUXER_OUTPUT_MPEG_4 = 0
SAMPLE_FLAG_SYNC = 1          # MediaExtractor.SAMPLE_FLAG_SYNC
BUFFER_FLAG_KEY_FRAME = 1     # MediaCodec.BUFFER_FLAG_KEY_FRAME
DEFAULT_BUFFER = 4 * 1024 * 1024


def _open_track(path, kind, muxer):
    """Select the first `kind` ('video'/'audio') track of a file and add it to the muxer."""
    extractor = MediaExtractor()
    extractor.setDataSource(path)
    for i in range(extractor.getTrackCount()):
        fmt = extractor.getTrackFormat(i)
        mime = fmt.getString("mime") or ""
        if mime.startswith(kind + "/"):
            extractor.selectTrack(i)
            size = DEFAULT_BUFFER
            if fmt.containsKey("max-input-size"):
                size = max(size, fmt.getInteger("max-input-size"))
            return extractor, muxer.addTrack(fmt), ByteBuffer.allocate(size)
    extractor.release()
    raise RuntimeError(f"no {kind} track found in {path}")


def mux(video_path, audio_path, out_path):
    """Combine video_path (video track) and audio_path (audio track) into out_path."""
    muxer = MediaMuxer(out_path, MUXER_OUTPUT_MPEG_4)
    tracks = []
    try:
        tracks.append(_open_track(video_path, "video", muxer))
        tracks.append(_open_track(audio_path, "audio", muxer))
        muxer.start()
        info = BufferInfo()
        audio_track = tracks[1][1]
        last_audio = None
        # Interleave samples by timestamp so the file streams/plays smoothly.
        pending = list(tracks)
        while pending:
            pending.sort(key=lambda t: t[0].getSampleTime())
            extractor, track_index, buf = pending[0]
            size = extractor.readSampleData(buf, 0)
            if size < 0:
                pending.pop(0)
                continue
            flags = BUFFER_FLAG_KEY_FRAME if extractor.getSampleFlags() & SAMPLE_FLAG_SYNC else 0
            timestamp = extractor.getSampleTime()
            if track_index == audio_track:
                timestamp = last_audio = next_audio_time(timestamp, last_audio)
            info.set(0, size, timestamp, flags)
            muxer.writeSampleData(track_index, buf, info)
            extractor.advance()
        muxer.stop()
    finally:
        for extractor, _, _ in tracks:
            extractor.release()
        muxer.release()
    return out_path
