import 'dart:async';
import 'dart:io';
import 'dart:math';

import '../models/media_models.dart';
import 'android_bridge.dart';

class _CancelSignal implements Exception {}

class _PauseSignal implements Exception {}

/// Analyzes direct HTTP URLs and executes multi-chunk + muxed downloads on Android.
class MobileDownloadEngine {
  int maxConcurrentDownloads = 2;
  int chunksPerDownload = 4;

  final List<MobileDownloadTask> tasks = [];
  final Map<String, bool> _cancelFlags = {};
  final Map<String, bool> _pauseFlags = {};
  final Set<String> _runningIds = {};
  final StreamController<void> _changes = StreamController<void>.broadcast();

  Stream<void> get onChanged => _changes.stream;

  void _notify() {
    if (!_changes.isClosed) _changes.add(null);
  }

  static bool isValidHttpUrl(String input) {
    final trimmed = input.trim();
    if (trimmed.isEmpty || trimmed.contains(RegExp(r'\s'))) return false;
    final uri = Uri.tryParse(trimmed);
    return uri != null &&
        (uri.scheme == 'http' || uri.scheme == 'https') &&
        uri.host.isNotEmpty;
  }

  static String sanitizeFilename(String raw, {String fallback = 'download'}) {
    var cleaned = raw.replaceAll(RegExp(r'[<>:"/\\|?*\x00-\x1f]'), '_').trim();
    cleaned = cleaned.replaceAll(RegExp(r'\s+'), ' ');
    if (cleaned.isEmpty || cleaned == '.' || cleaned == '..') return fallback;
    if (cleaned.length > 140) return cleaned.substring(0, 140);
    return cleaned;
  }

  static String subfolderForContentType(String contentType) {
    switch (contentType) {
      case 'video':
        return 'Videos';
      case 'audio':
        return 'Audio';
      case 'image':
      case 'gif':
      case 'gallery':
        return 'Images';
      case 'playlist':
        return 'Playlists';
      case 'document':
        return 'Documents';
      case 'archive':
        return 'Archives';
      default:
        return 'Others';
    }
  }

  Future<MobileAnalysisResult> analyzeUrl(String rawUrl) async {
    final url = rawUrl.trim();
    if (!isValidHttpUrl(url)) {
      throw Exception('Please enter a valid HTTP or HTTPS link.');
    }

    final uri = Uri.parse(url);
    final lowerPath = uri.path.toLowerCase();
    const directExts = [
      '.pdf', '.zip', '.rar', '.7z', '.tar', '.gz', '.apk', '.exe',
      '.mp3', '.m4a', '.wav', '.flac', '.mp4', '.mkv', '.webm',
      '.jpg', '.jpeg', '.png', '.webp', '.gif', '.docx', '.xlsx',
    ];
    final looksDirect = directExts.any((e) => lowerPath.endsWith(e));

    if (!looksDirect) {
      final pyResult = await AndroidBridge.analyzeWithPython(url);
      if (pyResult['ok'] == true && pyResult['data'] is Map<String, dynamic>) {
        final data = pyResult['data'] as Map<String, dynamic>;
        final isCol = data['is_collection'] == true;
        final formatsJson = (data['formats'] as List?) ?? const [];
        final itemsJson = (data['items'] as List?) ?? const [];

        return MobileAnalysisResult(
          originalUrl: url,
          isCollection: isCol,
          extractor: (data['extractor'] ?? 'yt_dlp').toString(),
          platform: (data['platform'] ?? uri.host).toString(),
          contentType: (data['content_type'] ?? 'video').toString(),
          title: (data['title'] ?? 'Untitled').toString(),
          uploader: data['uploader']?.toString(),
          durationSeconds: data['duration_seconds'] is num
              ? (data['duration_seconds'] as num).toDouble()
              : null,
          thumbnailUrl: data['thumbnail_url']?.toString(),
          supportsRange: true,
          formats: formatsJson
              .whereType<Map<String, dynamic>>()
              .map(MobileFormatOption.fromJson)
              .toList(),
          items: itemsJson
              .whereType<Map<String, dynamic>>()
              .map(MobilePlaylistItem.fromJson)
              .toList(),
        );
      }
    }

    return _probeDirectHttp(url);
  }

  Future<MobileAnalysisResult> _probeDirectHttp(String url) async {
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 20);
    try {
      final uri = Uri.parse(url);
      var req = await client.openUrl('HEAD', uri);
      req.headers.set(HttpHeaders.userAgentHeader, 'UniversalDownloader/1.0');
      var resp = await req.close();
      await resp.drain();

      if (resp.statusCode == 405 || resp.statusCode == 501 || resp.statusCode == 403) {
        req = await client.openUrl('GET', uri);
        req.headers.set(HttpHeaders.rangeHeader, 'bytes=0-0');
        req.headers.set(HttpHeaders.userAgentHeader, 'UniversalDownloader/1.0');
        resp = await req.close();
        await resp.drain();
      }

      if (resp.statusCode >= 400) {
        throw Exception('Server returned HTTP ${resp.statusCode}.');
      }

      final mime = (resp.headers.contentType?.mimeType ?? '').toLowerCase();
      final disp = resp.headers.value('content-disposition') ?? '';
      if ((mime == 'text/html' || mime == 'application/xhtml+xml') &&
          !disp.toLowerCase().contains('attachment')) {
        throw Exception('This webpage is not supported or does not point to a downloadable file.');
      }

      int? totalBytes;
      final cr = resp.headers.value(HttpHeaders.contentRangeHeader);
      if (cr != null && cr.contains('/')) {
        totalBytes = int.tryParse(cr.split('/').last.trim());
      }
      totalBytes ??= resp.contentLength >= 0 ? resp.contentLength : null;

      final acceptRanges =
          (resp.headers.value(HttpHeaders.acceptRangesHeader) ?? '').toLowerCase() == 'bytes' ||
              resp.statusCode == 206;

      var filename = uri.pathSegments.isNotEmpty ? uri.pathSegments.last : 'download.bin';
      if (disp.contains('filename=')) {
        final m = RegExp(r'filename="?([^";]+)"?').firstMatch(disp);
        if (m != null && m.group(1) != null) filename = m.group(1)!;
      }
      filename = sanitizeFilename(Uri.decodeComponent(filename), fallback: 'download.bin');
      final dotIdx = filename.lastIndexOf('.');
      final ext = dotIdx > 0 ? filename.substring(dotIdx + 1).toLowerCase() : 'bin';
      final ctype = _classifyExtension(ext);

      return MobileAnalysisResult(
        originalUrl: url,
        isCollection: false,
        extractor: 'direct_http',
        platform: uri.host,
        contentType: ctype,
        title: filename,
        supportsRange: acceptRanges,
        formats: [
          MobileFormatOption(
            formatId: 'direct',
            ext: ext,
            qualityLabel: 'Original ($ext)',
            category: 'original',
            filesizeBytes: totalBytes,
            hasVideo: ctype == 'video',
            hasAudio: ctype == 'audio',
            mediaUrl: url,
          ),
        ],
      );
    } finally {
      client.close(force: true);
    }
  }

  static String _classifyExtension(String ext) {
    if (['mp4', 'mkv', 'webm', 'mov', 'avi'].contains(ext)) return 'video';
    if (['mp3', 'm4a', 'aac', 'wav', 'flac', 'ogg', 'opus'].contains(ext)) return 'audio';
    if (ext == 'gif') return 'gif';
    if (['jpg', 'jpeg', 'png', 'webp', 'bmp'].contains(ext)) return 'image';
    if (['pdf', 'doc', 'docx', 'txt', 'epub', 'csv', 'xlsx'].contains(ext)) return 'document';
    if (['zip', 'rar', '7z', 'tar', 'gz'].contains(ext)) return 'archive';
    return 'other';
  }

  Future<MobileDownloadTask> enqueue({
    required String sourceUrl,
    required String downloadUrl,
    String? audioDownloadUrl,
    String? muxFormat,
    Map<String, String> httpHeaders = const {},
    Map<String, String> audioHttpHeaders = const {},
    required String filename,
    required String contentType,
    required String platform,
    String? thumbnailUrl,
    int? totalBytes,
  }) async {
    final id = '${DateTime.now().millisecondsSinceEpoch}_${Random().nextInt(9999)}';
    final task = MobileDownloadTask(
      id: id,
      sourceUrl: sourceUrl,
      downloadUrl: downloadUrl,
      audioDownloadUrl: audioDownloadUrl,
      muxFormat: muxFormat,
      httpHeaders: httpHeaders,
      audioHttpHeaders: audioHttpHeaders,
      filename: sanitizeFilename(filename),
      subfolder: subfolderForContentType(contentType),
      platform: platform,
      thumbnailUrl: thumbnailUrl,
      totalBytes: totalBytes,
    );
    tasks.insert(0, task);
    _cancelFlags[id] = false;
    _pauseFlags[id] = false;
    _notify();
    _schedule();
    return task;
  }

  void pause(String id) {
    _pauseFlags[id] = true;
    final t = _find(id);
    if (t != null &&
        (t.status == MobileDownloadStatus.queued || t.status == MobileDownloadStatus.waitingForNetwork)) {
      t.status = MobileDownloadStatus.paused;
      t.statusNote = 'Paused';
      _notify();
    }
  }

  void resume(String id) {
    final t = _find(id);
    if (t == null) return;
    if (t.status != MobileDownloadStatus.paused &&
        t.status != MobileDownloadStatus.waitingForNetwork) {
      return;
    }
    _pauseFlags[id] = false;
    t.status = MobileDownloadStatus.queued;
    t.statusNote = 'Queued to resume';
    _notify();
    _schedule();
  }

  void retry(String id) {
    final t = _find(id);
    if (t == null || t.status != MobileDownloadStatus.failed) return;
    _cancelFlags[id] = false;
    _pauseFlags[id] = false;
    t.errorMessage = null;
    t.status = MobileDownloadStatus.queued;
    t.statusNote = 'Retrying...';
    _notify();
    _schedule();
  }

  void cancel(String id) {
    _cancelFlags[id] = true;
    final t = _find(id);
    if (t != null && t.status != MobileDownloadStatus.completed) {
      t.status = MobileDownloadStatus.cancelled;
      t.speedBps = 0;
      t.activeConnections = 0;
      t.statusNote = 'Cancelled';
      _notify();
    }
  }

  void remove(String id) {
    cancel(id);
    tasks.removeWhere((t) => t.id == id);
    _notify();
  }

  MobileDownloadTask? _find(String id) {
    for (final t in tasks) {
      if (t.id == id) return t;
    }
    return null;
  }

  void _schedule() {
    while (_runningIds.length < maxConcurrentDownloads) {
      MobileDownloadTask? next;
      for (final t in tasks.reversed) {
        if (t.status == MobileDownloadStatus.queued && !_runningIds.contains(t.id)) {
          next = t;
          break;
        }
      }
      if (next == null) break;
      _runningIds.add(next.id);
      unawaited(_runTask(next));
    }
  }

  Future<void> _runTask(MobileDownloadTask task) async {
    final tempRoot = await AndroidBridge.getTempDir();
    final taskDir = Directory('$tempRoot/ud_${task.id}');
    if (!taskDir.existsSync()) taskDir.createSync(recursive: true);

    final client = HttpClient()..connectionTimeout = const Duration(seconds: 20);
    try {
      task.status = MobileDownloadStatus.downloading;
      task.statusNote = 'Connecting...';
      _notify();

      final needsMux = task.audioDownloadUrl != null && task.audioDownloadUrl!.isNotEmpty;
      final finalTempFile = File('${taskDir.path}/${task.filename}');

      if (!needsMux) {
        await _downloadStreamToFile(
          client: client,
          uri: Uri.parse(task.downloadUrl),
          headers: task.httpHeaders,
          task: task,
          workDir: Directory('${taskDir.path}/primary'),
          outputFile: finalTempFile,
          baseDownloaded: 0,
          combinedTotalOverride: task.totalBytes,
        );
      } else {
        final vDir = Directory('${taskDir.path}/video');
        final aDir = Directory('${taskDir.path}/audio');
        final ext = task.muxFormat ?? 'mp4';
        final vFile = File('${taskDir.path}/video_track.$ext');
        final aFile = File('${taskDir.path}/audio_track.$ext');

        final vProbe = await _probeLengthAndRange(client, Uri.parse(task.downloadUrl), task.httpHeaders);
        final aProbe = await _probeLengthAndRange(client, Uri.parse(task.audioDownloadUrl!), task.audioHttpHeaders);
        final knownCombined = (vProbe.$1 != null && aProbe.$1 != null)
            ? (vProbe.$1! + aProbe.$1!)
            : task.totalBytes;
        task.totalBytes = knownCombined;

        task.statusNote = 'Downloading video stream...';
        _notify();
        await _downloadStreamToFile(
          client: client,
          uri: Uri.parse(task.downloadUrl),
          headers: task.httpHeaders,
          task: task,
          workDir: vDir,
          outputFile: vFile,
          baseDownloaded: 0,
          combinedTotalOverride: knownCombined,
        );

        final vSize = vFile.existsSync() ? vFile.lengthSync() : 0;
        task.statusNote = 'Downloading audio stream...';
        _notify();
        await _downloadStreamToFile(
          client: client,
          uri: Uri.parse(task.audioDownloadUrl!),
          headers: task.audioHttpHeaders,
          task: task,
          workDir: aDir,
          outputFile: aFile,
          baseDownloaded: vSize,
          combinedTotalOverride: knownCombined,
        );

        if (_cancelFlags[task.id] == true) throw _CancelSignal();
        task.status = MobileDownloadStatus.merging;
        task.statusNote = 'Merging video & audio...';
        task.speedBps = 0;
        task.activeConnections = 0;
        _notify();

        await AndroidBridge.muxVideoAndAudio(
          videoPath: vFile.path,
          audioPath: aFile.path,
          outputPath: finalTempFile.path,
          muxFormat: ext,
        );
      }

      if (_cancelFlags[task.id] == true) throw _CancelSignal();

      task.status = MobileDownloadStatus.merging;
      task.statusNote = 'Saving to Downloads...';
      task.speedBps = 0;
      task.activeConnections = 0;
      _notify();

      final savedPath = await AndroidBridge.saveToDownloads(
        tempPath: finalTempFile.path,
        filename: task.filename,
        subfolder: task.subfolder,
      );

      task.savedLocation = savedPath;
      task.status = MobileDownloadStatus.completed;
      task.statusNote = 'Saved to $savedPath';
      if (task.totalBytes != null) task.downloadedBytes = task.totalBytes!;
      if (taskDir.existsSync()) taskDir.deleteSync(recursive: true);
    } on _PauseSignal {
      task.status = MobileDownloadStatus.paused;
      task.speedBps = 0;
      task.activeConnections = 0;
      task.statusNote = 'Paused (partial files preserved)';
    } on _CancelSignal {
      task.status = MobileDownloadStatus.cancelled;
      task.speedBps = 0;
      task.activeConnections = 0;
      task.statusNote = 'Cancelled';
      if (taskDir.existsSync()) taskDir.deleteSync(recursive: true);
    } on SocketException catch (e) {
      task.status = MobileDownloadStatus.failed;
      task.speedBps = 0;
      task.activeConnections = 0;
      task.errorMessage = 'Network error: ${e.message}. Tap Retry when online.';
      task.statusNote = 'Network interrupted';
    } catch (e) {
      task.status = MobileDownloadStatus.failed;
      task.speedBps = 0;
      task.activeConnections = 0;
      task.errorMessage = e.toString().replaceFirst('Exception: ', '');
      task.statusNote = 'Failed';
    } finally {
      client.close(force: true);
      _runningIds.remove(task.id);
      _notify();
      _schedule();
    }
  }

  Future<void> _downloadStreamToFile({
    required HttpClient client,
    required Uri uri,
    required Map<String, String> headers,
    required MobileDownloadTask task,
    required Directory workDir,
    required File outputFile,
    required int baseDownloaded,
    required int? combinedTotalOverride,
  }) async {
    if (outputFile.existsSync() && outputFile.lengthSync() > 0) {
      return;
    }
    if (!workDir.existsSync()) workDir.createSync(recursive: true);

    final probe = await _probeLengthAndRange(client, uri, headers);
    final streamTotal = probe.$1;
    final supportsRange = probe.$2;
    if (combinedTotalOverride == null && streamTotal != null) {
      task.totalBytes = streamTotal;
    }

    final chunkCount = chunksPerDownload;
    if (supportsRange && streamTotal != null && streamTotal >= 256 * 1024 && chunkCount > 1) {
      await _downloadMultipart(
        client,
        uri,
        headers,
        task,
        workDir,
        outputFile,
        streamTotal,
        chunkCount,
        baseDownloaded,
      );
    } else {
      await _downloadSingle(
        client,
        uri,
        headers,
        task,
        workDir,
        outputFile,
        streamTotal,
        supportsRange,
        baseDownloaded,
      );
    }
  }

  static void _applyHeaders(HttpClientRequest req, Map<String, String> headers) {
    headers.forEach((k, v) {
      if (k.toLowerCase() != 'range' && k.toLowerCase() != 'host') {
        req.headers.set(k, v);
      }
    });
    if (!headers.keys.any((k) => k.toLowerCase() == 'user-agent')) {
      req.headers.set(HttpHeaders.userAgentHeader, 'UniversalDownloader/1.0');
    }
  }

  Future<(int?, bool)> _probeLengthAndRange(
    HttpClient client,
    Uri uri,
    Map<String, String> headers,
  ) async {
    try {
      var req = await client.openUrl('HEAD', uri);
      _applyHeaders(req, headers);
      var resp = await req.close();
      await resp.drain();
      if (resp.statusCode == 405 || resp.statusCode == 403 || resp.statusCode == 501) {
        req = await client.openUrl('GET', uri);
        _applyHeaders(req, headers);
        req.headers.set(HttpHeaders.rangeHeader, 'bytes=0-0');
        resp = await req.close();
        await resp.drain();
      }
      int? total;
      final cr = resp.headers.value(HttpHeaders.contentRangeHeader);
      if (cr != null && cr.contains('/')) {
        total = int.tryParse(cr.split('/').last.trim());
      }
      total ??= resp.contentLength >= 0 ? resp.contentLength : null;
      final accept =
          (resp.headers.value(HttpHeaders.acceptRangesHeader) ?? '').toLowerCase() == 'bytes' ||
              resp.statusCode == 206;
      return (total, accept);
    } catch (_) {
      return (null, false);
    }
  }

  Future<void> _downloadMultipart(
    HttpClient client,
    Uri uri,
    Map<String, String> headers,
    MobileDownloadTask task,
    Directory workDir,
    File outputFile,
    int streamTotal,
    int chunkCount,
    int baseDownloaded,
  ) async {
    final base = streamTotal ~/ chunkCount;
    final rem = streamTotal % chunkCount;
    final ranges = <(int, int, File)>[];
    var offset = 0;
    for (var i = 0; i < chunkCount; i++) {
      final span = base + (i < rem ? 1 : 0);
      final end = offset + span - 1;
      ranges.add((offset, end, File('${workDir.path}/chunk_$i.part')));
      offset = end + 1;
    }

    final chunkProgress = List<int>.filled(chunkCount, 0);
    for (var i = 0; i < chunkCount; i++) {
      final f = ranges[i].$3;
      if (f.existsSync()) {
        final expected = (ranges[i].$2 - ranges[i].$1) + 1;
        final len = f.lengthSync();
        chunkProgress[i] = len <= expected ? len : 0;
        if (len > expected) f.deleteSync();
      }
    }

    final startedAt = DateTime.now();
    final initialBytes = chunkProgress.fold(0, (a, b) => a + b);
    var activeConns = 0;
    var lastEmit = DateTime.fromMillisecondsSinceEpoch(0);

    void updateMetrics({bool force = false}) {
      final now = DateTime.now();
      if (!force && now.difference(lastEmit).inMilliseconds < 120) return;
      lastEmit = now;
      final dl = chunkProgress.fold(0, (a, b) => a + b);
      final secs = max(0.05, now.difference(startedAt).inMilliseconds / 1000.0);
      task.downloadedBytes = baseDownloaded + dl;
      task.speedBps = max(0, dl - initialBytes) / secs;
      task.activeConnections = activeConns;
      task.statusNote = 'Downloading ($activeConns connections)';
      _notify();
    }

    await Future.wait(
      List.generate(chunkCount, (idx) async {
        final (start, end, partFile) = ranges[idx];
        final expectedLen = (end - start) + 1;
        var written = chunkProgress[idx];
        if (written >= expectedLen) return;

        activeConns++;
        updateMetrics(force: true);
        IOSink? sink;
        try {
          final req = await client.openUrl('GET', uri);
          _applyHeaders(req, headers);
          req.headers.set(HttpHeaders.rangeHeader, 'bytes=${start + written}-$end');
          final resp = await req.close();
          if (resp.statusCode != 206 && resp.statusCode != 200) {
            throw Exception('Chunk $idx HTTP ${resp.statusCode}');
          }
          sink = partFile.openWrite(mode: written > 0 ? FileMode.append : FileMode.write);
          await for (final bytes in resp) {
            if (_cancelFlags[task.id] == true) throw _CancelSignal();
            if (_pauseFlags[task.id] == true) throw _PauseSignal();
            final remaining = expectedLen - written;
            final slice = bytes.length > remaining ? bytes.sublist(0, remaining) : bytes;
            sink.add(slice);
            written += slice.length;
            chunkProgress[idx] = written;
            updateMetrics();
            if (written >= expectedLen) break;
          }
          await sink.flush();
        } finally {
          await sink?.close();
          activeConns = max(0, activeConns - 1);
        }
      }),
    );

    if (_cancelFlags[task.id] == true) throw _CancelSignal();
    if (_pauseFlags[task.id] == true) throw _PauseSignal();

    final outSink = outputFile.openWrite();
    try {
      for (final (_, _, partFile) in ranges) {
        await outSink.addStream(partFile.openRead());
      }
      await outSink.flush();
    } finally {
      await outSink.close();
    }
  }

  Future<void> _downloadSingle(
    HttpClient client,
    Uri uri,
    Map<String, String> headers,
    MobileDownloadTask task,
    Directory workDir,
    File outputFile,
    int? streamTotal,
    bool supportsRange,
    int baseDownloaded,
  ) async {
    final partFile = File('${workDir.path}/single.part');
    var offset = 0;
    if (supportsRange && partFile.existsSync()) {
      offset = partFile.lengthSync();
      if (streamTotal != null && offset > streamTotal) {
        partFile.deleteSync();
        offset = 0;
      }
    }

    final req = await client.openUrl('GET', uri);
    _applyHeaders(req, headers);
    if (offset > 0 && supportsRange) {
      req.headers.set(HttpHeaders.rangeHeader, 'bytes=$offset-');
    }
    final resp = await req.close();
    if (resp.statusCode >= 400) {
      throw Exception('Server returned HTTP ${resp.statusCode}.');
    }

    final append = offset > 0 && resp.statusCode == 206;
    if (!append) offset = 0;
    var written = offset;
    final startedAt = DateTime.now();
    task.activeConnections = 1;
    var lastEmit = DateTime.fromMillisecondsSinceEpoch(0);

    final sink = partFile.openWrite(mode: append ? FileMode.append : FileMode.write);
    try {
      await for (final bytes in resp) {
        if (_cancelFlags[task.id] == true) throw _CancelSignal();
        if (_pauseFlags[task.id] == true) throw _PauseSignal();
        sink.add(bytes);
        written += bytes.length;
        final now = DateTime.now();
        if (now.difference(lastEmit).inMilliseconds >= 120) {
          lastEmit = now;
          final secs = max(0.05, now.difference(startedAt).inMilliseconds / 1000.0);
          task.downloadedBytes = baseDownloaded + written;
          task.speedBps = (written - offset) / secs;
          _notify();
        }
      }
      await sink.flush();
    } finally {
      await sink.close();
    }
    partFile.renameSync(outputFile.path);
  }
}
