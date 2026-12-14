import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:universal_downloader_mobile/main.dart';
import 'package:universal_downloader_mobile/models/media_models.dart';
import 'package:universal_downloader_mobile/services/mobile_download_engine.dart';
import 'package:universal_downloader_mobile/widgets/download_list_item.dart';

void main() {
  testWidgets('Home screen shows dynamic Paste from Clipboard / Search button', (tester) async {
    await tester.pumpWidget(const UniversalDownloaderMobileApp());
    expect(find.text('Paste from Clipboard'), findsOneWidget);

    await tester.enterText(find.byType(TextField), 'https://example.com/file.pdf');
    await tester.pump();
    expect(find.text('Search'), findsOneWidget);
  });

  test('URL validator, filename sanitizer, settings, and format parsing work cleanly', () {
    expect(MobileDownloadEngine.isValidHttpUrl('https://youtube.com/watch?v=1'), isTrue);
    expect(MobileDownloadEngine.isValidHttpUrl('ftp://example.com/a'), isFalse);
    expect(MobileDownloadEngine.sanitizeFilename('a<b>c:d.mp4'), 'a_b_c_d.mp4');

    final settings = MobileSettings.fromJson({
      'themeMode': 'dark',
      'glassEffect': false,
      'animationsEnabled': false,
      'customBackgroundPath': '/tmp/bg.jpg',
      'customBackgroundLabel': 'bg.jpg',
      'notifyOnComplete': false,
      'notifyOnFailed': true,
      'autoCheckUpdates': false,
      'chunksPerDownload': 8,
      'maxConcurrentDownloads': 3,
      'speedLimitKbps': 512,
    });
    expect(settings.themeMode, ThemeMode.dark);
    expect(settings.glassEffect, isFalse);
    expect(settings.animationsEnabled, isFalse);
    expect(settings.customBackgroundPath, '/tmp/bg.jpg');
    expect(settings.customBackgroundLabel, 'bg.jpg');
    expect(settings.notifyOnComplete, isFalse);
    expect(settings.notifyOnFailed, isTrue);
    expect(settings.autoCheckUpdates, isFalse);
    expect(settings.chunksPerDownload, 8);
    expect(settings.maxConcurrentDownloads, 3);
    expect(settings.speedLimitKbps, 512);

    expect(MobileDownloadEngine.isNewerVersion('v1.0.08', '1.0.07'), isTrue);
    expect(MobileDownloadEngine.isNewerVersion('1.0.7', '1.0.07'), isFalse);
    expect(MobileDownloadEngine.isNewerVersion('v1.0.06', '1.0.07'), isFalse);

    final fmt = MobileFormatOption.fromJson({
      'format_id': '137+140',
      'ext': 'mp4',
      'quality_label': '1080p MP4 (avc1 + mp4a)',
      'category': 'video_audio',
      'resolution': '1080p',
      'has_video': true,
      'has_audio': true,
      'media_url': 'https://cdn.example.com/v.mp4',
      'audio_media_url': 'https://cdn.example.com/a.m4a',
      'mux_format': 'mp4',
    });
    expect(fmt.category, 'video_audio');
    expect(fmt.audioMediaUrl, 'https://cdn.example.com/a.m4a');
    expect(fmt.muxFormat, 'mp4');
  });

  test('Middle truncation, relative dates, and ETA formatting handle edge cases', () {
    const style = TextStyle(fontSize: 14, fontWeight: FontWeight.w600);
    const longZip = 'A.Business.Proposal.S01.1080p.10Bit.Hindi.Korean.English.zip';
    final truncated = truncateMiddlePreservingExt(longZip, maxWidth: 260, style: style);
    expect(truncated.endsWith('...zip'), isTrue);
    expect(truncated.startsWith('A.Business'), isTrue);
    expect(truncated.length, lessThan(longZip.length));

    // Short names remain untruncated
    expect(
      truncateMiddlePreservingExt('song.mp3', maxWidth: 210, style: style),
      'song.mp3',
    );

    // Unicode / emoji names do not crash or split surrogate pairs
    final unicodeName = '🔥🚀_VeryLongUnicodeVideoTitleWithEmojis_🎬🎉_Final_Cut.mp4';
    final uniTrunc = truncateMiddlePreservingExt(unicodeName, maxWidth: 180, style: style);
    expect(uniTrunc.endsWith('...mp4'), isTrue);

    final now = DateTime(2026, 12, 14, 15, 0);
    expect(formatRelativeTime(now.subtract(const Duration(hours: 2)), now: now), '2 hours ago');
    expect(formatRelativeTime(now.subtract(const Duration(days: 1)), now: now), 'Yesterday');
    expect(formatEtaCompact(420), '7 min left');
  });

  testWidgets('Completed and downloading DownloadListItem states, menu, and swipe Hide work', (
    tester,
  ) async {
    final engine = MobileDownloadEngine();
    engine.settings.animationsEnabled = false;
    final completedTask = MobileDownloadTask(
      id: 't_done',
      sourceUrl: 'https://example.com/file.zip',
      downloadUrl: 'https://cdn.example.com/file.zip',
      filename: 'A.Business.Proposal.S01.1080p.10Bit.Hindi.Korean.English.zip',
      subfolder: 'Archives',
      platform: 'example.com',
      status: MobileDownloadStatus.completed,
      downloadedBytes: 7365868912,
      totalBytes: 7365868912,
      completedAt: DateTime.now().subtract(const Duration(hours: 2)),
      openTargetUri: 'content://downloads/public_downloads/1',
    );
    final activeTask = MobileDownloadTask(
      id: 't_active',
      sourceUrl: 'https://example.com/movie.mp4',
      downloadUrl: 'https://cdn.example.com/movie.mp4',
      filename: 'movie.mp4',
      subfolder: 'Videos',
      platform: 'example.com',
      status: MobileDownloadStatus.downloading,
      downloadedBytes: 45 * 1024 * 1024,
      totalBytes: 100 * 1024 * 1024,
      speedBps: 5 * 1024 * 1024,
      etaSeconds: 420,
    );
    engine.tasks.addAll([completedTask, activeTask]);

    await tester.pumpWidget(
      MaterialApp(
        home: StatefulBuilder(
          builder: (context, setHostState) => StreamBuilder<void>(
            stream: engine.onChanged,
            builder: (context, _) {
              final visible = engine.tasks.where((t) => !t.isHidden).toList();
              return Scaffold(
                body: ListView.builder(
                  padding: const EdgeInsets.all(12),
                  itemCount: visible.length,
                  itemBuilder: (_, idx) => DownloadListItem(
                    key: ValueKey(visible[idx].id),
                    task: visible[idx],
                    engine: engine,
                    onListChanged: () => setHostState(() {}),
                  ),
                ),
              );
            },
          ),
        ),
      ),
    );
    await tester.pump();

    // Completed item shows size + relative time, no COMPLETED label
    expect(find.textContaining('6.86 GB'), findsOneWidget);
    expect(find.textContaining('2 hours ago'), findsOneWidget);
    expect(find.textContaining('COMPLETED'), findsNothing);

    // Active item shows single progress bar + percent + speed + ETA
    expect(find.byType(LinearProgressIndicator), findsOneWidget);
    expect(find.textContaining('45%'), findsOneWidget);
    expect(find.textContaining('5.00 MB/s'), findsOneWidget);
    expect(find.textContaining('7 min left'), findsOneWidget);

    // Three-dot contextual menus replace per-card action buttons
    expect(find.byIcon(Icons.more_vert), findsNWidgets(2));

    // Swipe right on completed item triggers Hide + Undo snackbar without deleting
    await tester.drag(find.byKey(ValueKey(completedTask.id)), const Offset(500, 0));
    await tester.pumpAndSettle();
    expect(completedTask.isHidden, isTrue);
    expect(find.text('Removed from downloads'), findsOneWidget);
    expect(find.text('Undo'), findsOneWidget);

    // Tap Undo restores visibility
    await tester.tap(find.text('Undo'));
    await tester.pump();
    await tester.runAsync(() async {});
    expect(completedTask.isHidden, isFalse);

    // Swipe left on completed item opens confirmation dialog; Cancel keeps item
    await tester.drag(find.byKey(ValueKey(completedTask.id)), const Offset(-500, 0));
    await tester.pumpAndSettle();
    expect(find.text('Delete file?'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(engine.tasks.any((t) => t.id == completedTask.id), isTrue);

    // Three-dot menu on completed item shows expected options
    await tester.tap(find.byIcon(Icons.more_vert).first);
    await tester.pumpAndSettle();
    expect(find.text('Open file'), findsOneWidget);
    expect(find.text('Share file'), findsOneWidget);
    expect(find.text('File details'), findsOneWidget);
    expect(find.text('Hide from downloads'), findsOneWidget);
    expect(find.text('Delete file'), findsOneWidget);
    await tester.tapAt(const Offset(5, 5)); // close popup menu
    await tester.pumpAndSettle();

    // Three-dot menu on active item shows Pause / Cancel / Download details
    await tester.tap(find.byIcon(Icons.more_vert).last);
    await tester.pumpAndSettle();
    expect(find.text('Pause'), findsOneWidget);
    expect(find.text('Cancel download'), findsOneWidget);
    expect(find.text('Download details'), findsOneWidget);
    await tester.tap(find.text('Cancel download'));
    await tester.pumpAndSettle();
    expect(activeTask.status, MobileDownloadStatus.cancelled);
  });
}
