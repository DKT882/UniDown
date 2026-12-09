# Known Limitations & Platform Notes

## Content & Platform Restrictions
- **No DRM / Paywall / Access-Control Bypass**: DRM-protected streams (e.g., Widevine, FairPlay, PlayReady), paywalled content, private accounts, and login-gated content without user authorization are intentionally unsupported and reported clearly as restricted.
- **Third-Party Extractor Volatility**: Platforms such as YouTube, Instagram, TikTok, LinkedIn, Snapchat, X/Twitter, and Scribd frequently alter their web APIs or anti-bot protections. Extraction relies on `yt-dlp` and `gallery-dl` and may require periodic dependency updates.
- **No Silent Upscaling**: Converting a lower-quality source (e.g., 128 kbps audio or 480p video) into a higher bitrate/container does not improve original fidelity. The UI explicitly distinguishes source quality from output settings.

## Download & Resume Limitations
- **Non-Range / Live / Ephemeral Sources**: If an origin server does not advertise `Accept-Ranges: bytes` or omits `Content-Length`, multi-connection chunking and byte-offset resume are unavailable; downloads fall back to single-connection streaming and inform the user that interruptions may require restarting.
- **Segmented Streams (HLS/DASH)**: Resumption and fragment concurrency are delegated to `yt-dlp`'s fragment engine rather than raw HTTP byte-range splitting.

## Media Processing
- **FFmpeg Dependency**: Stream merging (separate video + audio DASH/HLS tracks), container transcoding, and audio extraction require `ffmpeg` and `ffprobe` (either on `PATH` or configured in Settings -> Advanced). If absent, direct downloads, single-stream files, and Pillow image conversions still function, while merge/convert actions display a clear error explaining how to install or configure FFmpeg.

## Packaging & Cross-Platform Verification
- **Verified Platform**: The automated test suite (33 tests), `ruff check`, and the PyInstaller standalone build (`dist/UniversalDownloader/UniversalDownloader.exe`) were executed and verified on **Windows (win32, Python 3.12.10)**.
- **Unverified Platforms**: Linux (`scripts/build_linux.sh`, `scripts/setup_dev.sh`) and macOS configurations are provided using cross-platform APIs (`pathlib`, `PySide6`, `xdg-open`/`open`) and the shared `scripts/universal_downloader.spec`, but standalone builds on Linux and macOS have not been executed or verified in this Windows environment.
