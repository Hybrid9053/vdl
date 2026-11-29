"""
android_muxer.py - merge an MP4 video-only file and an M4A audio-only file
into one MP4 on Android, without ffmpeg.

Uses Android's built-in android.media.MediaExtractor + MediaMuxer through
pyjnius. The streams are copied as-is (no re-encoding), so it is fast and
lossless. MediaMuxer's MP4 output accepts H.264/H.265 video and AAC audio,
which is exactly what vdl_core picks on Android.
"""

from jnius import autoclass

MediaExtractor = autoclass("android.media.MediaExtractor")
MediaMuxer = autoclass("android.media.MediaMuxer")
BufferInfo = autoclass("android.media.MediaCodec$BufferInfo")
ByteBuffer = autoclass("java.nio.ByteBuffer")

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
            info.set(0, size, extractor.getSampleTime(), flags)
            muxer.writeSampleData(track_index, buf, info)
            extractor.advance()
        muxer.stop()
    finally:
        for extractor, _, _ in tracks:
            extractor.release()
        muxer.release()
    return out_path
