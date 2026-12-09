import 'dart:async';
import 'dart:convert';
import 'package:flutter/services.dart';

/// Platform channel bridge to Kotlin MainActivity (Share Intent, Chaquopy yt-dlp, MediaStore).
class AndroidBridge {
  static const MethodChannel _method = MethodChannel('com.universaldownloader/bridge');
  static const EventChannel _shareEvents = EventChannel('com.universaldownloader/shared_urls');

  static Future<String?> getInitialSharedUrl() async {
    return _method.invokeMethod<String>('getInitialSharedUrl');
  }

  static Stream<String> sharedUrlStream() {
    return _shareEvents
        .receiveBroadcastStream()
        .where((event) => event is String && event.isNotEmpty)
        .cast<String>();
  }

  static Future<String> getTempDir() async {
    final dir = await _method.invokeMethod<String>('getTempDir');
    return dir ?? '/data/local/tmp';
  }

  static Future<Map<String, dynamic>> analyzeWithPython(String url) async {
    final rawJson = await _method.invokeMethod<String>('analyzeMedia', {'url': url});
    if (rawJson == null || rawJson.isEmpty) {
      return {'ok': false, 'fallback_direct': true, 'error': 'Empty response'};
    }
    return jsonDecode(rawJson) as Map<String, dynamic>;
  }

  static Future<String> saveToDownloads({
    required String tempPath,
    required String filename,
    required String subfolder,
  }) async {
    final path = await _method.invokeMethod<String>('saveToDownloads', {
      'tempPath': tempPath,
      'filename': filename,
      'subfolder': subfolder,
    });
    return path ?? 'Downloads/UniversalDownloader/$subfolder/$filename';
  }
}

