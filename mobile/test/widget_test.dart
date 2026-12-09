import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:universal_downloader_mobile/main.dart';
import 'package:universal_downloader_mobile/services/mobile_download_engine.dart';

void main() {
  testWidgets('Home screen shows dynamic Paste from Clipboard / Search button', (tester) async {
    await tester.pumpWidget(const UniversalDownloaderMobileApp());
    expect(find.text('Paste from Clipboard'), findsOneWidget);

    await tester.enterText(find.byType(TextField), 'https://example.com/file.pdf');
    await tester.pump();
    expect(find.text('Search'), findsOneWidget);
  });

  test('URL validator and filename sanitizer work cleanly', () {
    expect(MobileDownloadEngine.isValidHttpUrl('https://youtube.com/watch?v=1'), isTrue);
    expect(MobileDownloadEngine.isValidHttpUrl('ftp://example.com/a'), isFalse);
    expect(MobileDownloadEngine.sanitizeFilename('a<b>c:d.mp4'), 'a_b_c_d.mp4');
  });
}
