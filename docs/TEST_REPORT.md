# Automated Test Report

## Test Environment
- **OS**: Windows (`win32`)
- **Python**: `3.12.10`
- **GUI Runtime**: `PySide6 6.12.1`
- **Media Tools**: `FFmpeg 8.1.1` and `FFprobe 8.1.1`
- **Lint & Format**: `ruff check src tests` -> **All checks passed (0 errors)**
- **Automated Suite**: `pytest tests -v` -> **33 passed in 12.94s**

## Required Coverage Checklist (22/22 Verified)

1. [x] Valid and invalid URL detection (`tests/unit/test_foundation.py::test_url_validation_accepts_valid_and_rejects_invalid`)
2. [x] Direct file downloading (`tests/integration/test_download_engine.py::test_four_chunk_parallel_download_and_duplicate_policy`)
3. [x] Four-chunk parallel downloading (`tests/integration/test_download_engine.py::test_four_chunk_parallel_download_and_duplicate_policy`)
4. [x] Correct chunk merging (`tests/integration/test_download_engine.py::test_four_chunk_parallel_download_and_duplicate_policy`)
5. [x] Servers without Range support (`tests/integration/test_download_engine.py::test_non_range_server_falls_back_gracefully`)
6. [x] Pause and resume (`tests/integration/test_download_engine.py::test_pause_resume_and_restart_recovery`)
7. [x] Internet interruption and reconnection (`tests/integration/test_download_engine.py::test_network_interruption_recovery`)
8. [x] Application restart during downloading (`tests/integration/test_download_engine.py::test_pause_resume_and_restart_recovery`)
9. [x] Cancellation and temporary file cleanup (`tests/integration/test_download_engine.py::test_cancel_cleans_only_task_temp_dir`)
10. [x] Playlist detection (`tests/unit/test_extractors.py::test_yt_dlp_playlist_normalization_handles_unavailable_items`)
11. [x] Individual playlist item selection (`tests/integration/test_ui.py::test_playlist_individual_toggle_and_override`)
12. [x] Unavailable playlist items (`tests/unit/test_extractors.py::test_yt_dlp_playlist_normalization_handles_unavailable_items`, `tests/integration/test_ui.py::test_playlist_screen_selection_and_resilience`)
13. [x] Audio and video merging (`tests/integration/test_media_processing.py::test_ffmpeg_merge_convert_probe_and_cancel`)
14. [x] Format conversion (`tests/integration/test_media_processing.py::test_ffmpeg_merge_convert_probe_and_cancel`, `test_pillow_image_conversion_without_ffmpeg`)
15. [x] Duplicate filenames (`tests/unit/test_foundation.py::test_duplicate_filename_policies`, `tests/integration/test_download_engine.py::test_four_chunk_parallel_download_and_duplicate_policy`)
16. [x] Insufficient disk space (`tests/unit/test_foundation.py::test_disk_space_check_raises_when_too_large`)
17. [x] Concurrent downloads (`tests/integration/test_download_engine.py::test_concurrent_queue_and_corrupted_partial_recovery`)
18. [x] Expired media URLs (`tests/integration/test_download_engine.py::test_expired_media_url_reextraction`)
19. [x] Corrupted partial files (`tests/integration/test_download_engine.py::test_concurrent_queue_and_corrupted_partial_recovery`)
20. [x] Download state transitions (`tests/unit/test_foundation.py::test_state_machine_transitions_and_terminal_cancelled`)
21. [x] Cancellation during conversion (`tests/integration/test_media_processing.py::test_ffmpeg_merge_convert_probe_and_cancel`)
22. [x] GUI responsiveness (`tests/integration/test_ui.py::test_gui_remains_responsive_during_background_work`)

## Test Suites Breakdown
- `tests/unit/test_foundation.py`: 9 passed
- `tests/unit/test_extractors.py`: 7 passed
- `tests/integration/test_download_engine.py`: 7 passed
- `tests/integration/test_media_processing.py`: 3 passed
- `tests/integration/test_ui.py`: 7 passed
