import 'dart:async';
import 'dart:convert';
import 'package:flutter/services.dart';

/// Platform channel bridge to Kotlin MainActivity (Share Intent, Chaquopy yt-dlp, MediaMuxer, MediaStore).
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

  static Future<String> getAppStorageDir() async {
    final dir = await _method.invokeMethod<String>('getAppStorageDir');
    return dir ?? '/data/local/tmp';
  }

  static Future<Map<String, dynamic>> analyzeWithPython(
    String url, {
    String proxyUrl = '',
    double timeout = 20.0,
    String cookiesPath = '',
  }) async {
    final rawJson = await _method.invokeMethod<String>('analyzeMedia', {
      'url': url,
      'proxyUrl': proxyUrl,
      'timeout': timeout,
      'cookiesPath': cookiesPath,
    });
    if (rawJson == null || rawJson.isEmpty) {
      return {'ok': false, 'fallback_direct': true, 'error': 'Empty response'};
    }
    return jsonDecode(rawJson) as Map<String, dynamic>;
  }

  static Future<Map<String, dynamic>> getDiagnostics() async {
    final rawJson = await _method.invokeMethod<String>('getDiagnostics');
    if (rawJson == null || rawJson.isEmpty) return {};
    return jsonDecode(rawJson) as Map<String, dynamic>;
  }

  static Future<String> muxVideoAndAudio({
    required String videoPath,
    required String audioPath,
    required String outputPath,
    required String muxFormat,
  }) async {
    final out = await _method.invokeMethod<String>('muxVideoAndAudio', {
      'videoPath': videoPath,
      'audioPath': audioPath,
      'outputPath': outputPath,
      'muxFormat': muxFormat,
    });
    return out ?? outputPath;
  }

  static Future<({String uri, String label})?> pickDownloadFolder() async {
    final raw = await _method.invokeMethod<Map<Object?, Object?>>('pickDownloadFolder');
    if (raw == null) return null;
    final uri = raw['uri']?.toString() ?? '';
    final label = raw['label']?.toString() ?? 'Selected Folder';
    if (uri.isEmpty) return null;
    return (uri: uri, label: label);
  }

  static Future<({String path, String label})?> pickCookiesFile() async {
    final raw = await _method.invokeMethod<Map<Object?, Object?>>('pickCookiesFile');
    if (raw == null) return null;
    final path = raw['path']?.toString() ?? '';
    final label = raw['label']?.toString() ?? 'cookies.txt';
    if (path.isEmpty) return null;
    return (path: path, label: label);
  }

  static Future<void> clearCookiesFile() async {
    try {
      await _method.invokeMethod('clearCookiesFile');
    } catch (_) {}
  }

  static Future<({String path, String label})?> pickBackgroundImage() async {
    final raw = await _method.invokeMethod<Map<Object?, Object?>>('pickBackgroundImage');
    if (raw == null) return null;
    final path = raw['path']?.toString() ?? '';
    final label = raw['label']?.toString() ?? 'Custom Image';
    if (path.isEmpty) return null;
    return (path: path, label: label);
  }

  static Future<void> clearBackgroundImage() async {
    try {
      await _method.invokeMethod('clearBackgroundImage');
    } catch (_) {}
  }

  static Future<({String displayPath, String uri})> saveToDownloads({
    required String tempPath,
    required String filename,
    required String subfolder,
    String baseFolder = 'UniversalDownloader',
    String customTreeUri = '',
  }) async {
    final raw = await _method.invokeMethod<Map<Object?, Object?>>('saveToDownloads', {
      'tempPath': tempPath,
      'filename': filename,
      'subfolder': subfolder,
      'baseFolder': baseFolder,
      'customTreeUri': customTreeUri,
    });
    final displayPath =
        raw?['displayPath']?.toString() ?? 'Downloads/$baseFolder/$subfolder/$filename';
    final uri = raw?['uri']?.toString() ?? displayPath;
    return (displayPath: displayPath, uri: uri);
  }

  static Future<bool> openFile(String target, String filename) async {
    final ok = await _method.invokeMethod<bool>('openFile', {
      'target': target,
      'filename': filename,
    });
    return ok == true;
  }

  static Future<bool> openUrl(String url) async {
    final ok = await _method.invokeMethod<bool>('openUrl', {'url': url});
    return ok == true;
  }

  static Future<bool> shareFile(String target, String filename) async {
    final ok = await _method.invokeMethod<bool>('shareFile', {
      'target': target,
      'filename': filename,
    });
    return ok == true;
  }

  static Future<({bool deleted, String? error})> deleteDownloadedFile(
    String target,
    String filename,
  ) async {
    final raw = await _method.invokeMethod<Map<Object?, Object?>>('deleteDownloadedFile', {
      'target': target,
      'filename': filename,
    });
    final deleted = raw?['deleted'] == true;
    final error = raw?['error']?.toString();
    return (deleted: deleted, error: error);
  }

  static Future<String?> getFileThumbnail(String target, String filename) async {
    try {
      return await _method.invokeMethod<String>('getFileThumbnail', {
        'target': target,
        'filename': filename,
      });
    } catch (_) {
      return null;
    }
  }

  static Future<void> deleteFileThumbnail(String target, String filename) async {
    try {
      await _method.invokeMethod('deleteFileThumbnail', {
        'target': target,
        'filename': filename,
      });
    } catch (_) {}
  }

  static Future<void> showNotification(String title, String message) async {
    try {
      await _method.invokeMethod('showNotification', {'title': title, 'message': message});
    } catch (_) {}
  }

  static Future<Map<String, dynamic>> extractInstagramWithWebView(String url) async {
    try {
      final rawJson = await _method.invokeMethod<String>('extractInstagramWithWebView', {
        'url': url,
      });
      if (rawJson == null || rawJson.isEmpty) {
        return {'ok': false, 'error': 'Empty browser response.'};
      }
      return jsonDecode(rawJson) as Map<String, dynamic>;
    } catch (e) {
      return {'ok': false, 'error': e.toString()};
    }
  }

  static Future<({String path, String label})?> signInInstagramWebView() async {
    try {
      final raw = await _method.invokeMethod<Map<Object?, Object?>>('signInInstagramWebView');
      if (raw == null) return null;
      final path = raw['path']?.toString() ?? '';
      final label = raw['label']?.toString() ?? 'Instagram Session';
      if (path.isEmpty) return null;
      return (path: path, label: label);
    } catch (_) {
      return null;
    }
  }
}
