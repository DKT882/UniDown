import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:universal_downloader_mobile/main.dart';
import 'package:universal_downloader_mobile/models/media_models.dart';
import 'package:universal_downloader_mobile/services/mobile_download_engine.dart';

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
}
