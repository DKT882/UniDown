import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import '../models/media_models.dart';
import 'android_bridge.dart';

class _CancelSignal implements Exception {}

class _PauseSignal implements Exception {}

class _TokenBucket {
  final double bytesPerSecond;
  double _tokens;
  DateTime _last = DateTime.now();

  _TokenBucket(this.bytesPerSecond) : _tokens = bytesPerSecond;

  Future<void> consume(int count) async {
    if (bytesPerSecond <= 0) return;
    while (true) {
      final now = DateTime.now();
      final elapsed = now.difference(_last).inMicroseconds / 1e6;
      _last = now;
      _tokens = min(bytesPerSecond, _tokens + elapsed * bytesPerSecond);
      if (_tokens >= count) {
        _tokens -= count;
        return;
      }
      final waitMs = (((count - _tokens) / bytesPerSecond) * 1000).clamp(10, 250).toInt();
      await Future.delayed(Duration(milliseconds: waitMs));
    }
  }
}

/// Persistent multi-connection download engine with network recovery, speed limits, and MediaMuxer merging.
class MobileDownloadEngine {
  static const String appVersion = '1.0.09';
  static const String latestReleaseApiUrl =
      'https://api.github.com/repos/DKT882/UniDown/releases/latest';
  static const String releasesPageUrl = 'https://github.com/DKT882/UniDown/releases/latest';

  MobileSettings settings = MobileSettings();
  MobileUpdateInfo? latestUpdateInfo;

  final List<MobileDownloadTask> tasks = [];
  final Map<String, bool> _cancelFlags = {};
  final Map<String, bool> _pauseFlags = {};
  final Set<String> _runningIds = {};
  final StreamController<void> _changes = StreamController<void>.broadcast();
  final StreamController<String> _taskChanges = StreamController<String>.broadcast();
  String? _storageDir;
  int _nextQueueOrder = 1;

  Stream<void> get onChanged => _changes.stream;
  Stream<String> get onTaskChanged => _taskChanges.stream;

  void _notify() {
    if (!_changes.isClosed) _changes.add(null);
  }

  void _notifyTask(String id) {
    if (!_taskChanges.isClosed) _taskChanges.add(id);
  }

  Future<void> initialize() async {
    try {
      _storageDir = await AndroidBridge.getAppStorageDir();
      await _loadSettings();
      await _loadTasksAndRecover();
      _notify();
      _schedule();
      if (settings.autoCheckUpdates) {
        unawaited(
          checkForUpdates(notifyIfAvailable: true).catchError(
            (_) => const MobileUpdateInfo(
              currentVersion: appVersion,
              latestVersion: appVersion,
              releaseUrl: releasesPageUrl,
              hasUpdate: false,
            ),
          ),
        );
      }
    } catch (_) {}
  }

  static List<int> parseVersionParts(String raw) {
    final matches = RegExp(r'\d+').allMatches(raw);
    final parts = matches.map((m) => int.tryParse(m.group(0) ?? '0') ?? 0).toList();
    return parts.isEmpty ? [0] : parts;
  }

  static bool isNewerVersion(String latest, String current) {
    final l = parseVersionParts(latest);
    final c = parseVersionParts(current);
    final width = max(l.length, c.length);
    for (var i = 0; i < width; i++) {
      final lv = i < l.length ? l[i] : 0;
      final cv = i < c.length ? c[i] : 0;
      if (lv != cv) return lv > cv;
    }
    return false;
  }

  Future<MobileUpdateInfo> checkForUpdates({bool notifyIfAvailable = false}) async {
    final client = _buildHttpClient();
    try {
      final req = await client.getUrl(Uri.parse(latestReleaseApiUrl));
      req.headers.set(HttpHeaders.userAgentHeader, 'UniversalDownloader/$appVersion');
      req.headers.set(HttpHeaders.acceptHeader, 'application/vnd.github+json');
      final resp = await req.close();
      final body = await resp.transform(utf8.decoder).join();
      if (resp.statusCode < 200 || resp.statusCode >= 300) {
        throw Exception('GitHub returned HTTP ${resp.statusCode}');
      }
      final json = jsonDecode(body) as Map<String, dynamic>;
      final rawTag = (json['tag_name'] ?? '').toString().trim();
      final latest = rawTag.replaceFirst(RegExp(r'^[vV]'), '');
      final relUrl = (json['html_url'] ?? releasesPageUrl).toString();
      final resolvedLatest = latest.isNotEmpty ? latest : appVersion;
      final hasUpdate = isNewerVersion(resolvedLatest, appVersion);
      final info = MobileUpdateInfo(
        currentVersion: appVersion,
        latestVersion: resolvedLatest,
        releaseUrl: relUrl,
        hasUpdate: hasUpdate,
      );
      latestUpdateInfo = info;
      _notify();
      if (hasUpdate && notifyIfAvailable && settings.notificationsEnabled) {
        unawaited(
          AndroidBridge.showNotification(
            'Update Available',
            'UniDown v$resolvedLatest is ready to download in Settings.',
          ),
        );
      }
      return info;
    } finally {
      client.close(force: true);
    }
  }

  Future<void> _loadSettings() async {
    if (_storageDir == null) return;
    final file = File('$_storageDir/settings.json');
    if (!file.existsSync()) return;
    try {
      final map = jsonDecode(file.readAsStringSync()) as Map<String, dynamic>;
      settings = MobileSettings.fromJson(map);
    } catch (_) {}
  }

  Future<void> saveSettings(MobileSettings updated) async {
    settings = updated;
    if (_storageDir != null) {
      final file = File('$_storageDir/settings.json');
      file.writeAsStringSync(jsonEncode(settings.toJson()));
    }
    _notify();
    _schedule();
  }

  Future<void> _persistTasks() async {
    if (_storageDir == null) return;
    try {
      final file = File('$_storageDir/downloads.json');
      file.writeAsStringSync(jsonEncode(tasks.map((t) => t.toJson()).toList()));
    } catch (_) {}
  }

  Future<void> _loadTasksAndRecover() async {
    if (_storageDir == null) return;
    final file = File('$_storageDir/downloads.json');
    if (!file.existsSync()) return;
    try {
      final list = jsonDecode(file.readAsStringSync()) as List<dynamic>;
      tasks.clear();
      for (final raw in list.whereType<Map<String, dynamic>>()) {
        final task = MobileDownloadTask.fromJson(raw);
        if (task.queueOrder >= _nextQueueOrder) {
          _nextQueueOrder = task.queueOrder + 1;
        }
        if (task.status == MobileDownloadStatus.downloading ||
            task.status == MobileDownloadStatus.waitingForNetwork ||
            task.status == MobileDownloadStatus.retrying ||
            task.status == MobileDownloadStatus.merging) {
          if (settings.autoResumeOnStartup) {
            task.status = MobileDownloadStatus.queued;
            task.statusNote = 'Restored after restart; resuming';
          } else {
            task.status = MobileDownloadStatus.paused;
            task.statusNote = 'Interrupted before restart; tap Resume';
          }
        }
        _cancelFlags[task.id] = task.status == MobileDownloadStatus.cancelled;
        _pauseFlags[task.id] = task.status == MobileDownloadStatus.paused;
        tasks.add(task);
      }
    } catch (_) {}
  }

  Future<int> clearUnusedCache() async {
    final tempRoot = Directory(await AndroidBridge.getTempDir());
    if (!tempRoot.existsSync()) return 0;
    final activeIds = tasks
        .where((t) =>
            t.status != MobileDownloadStatus.completed &&
            t.status != MobileDownloadStatus.cancelled)
        .map((t) => 'ud_${t.id}')
        .toSet();
    var removed = 0;
    for (final entity in tempRoot.listSync()) {
      if (entity is Directory) {
        final name = entity.uri.pathSegments.where((s) => s.isNotEmpty).lastOrNull ?? '';
        if (name.startsWith('ud_') && !activeIds.contains(name)) {
          entity.deleteSync(recursive: true);
          removed++;
        }
      }
    }
    return removed;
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

  static String subfolderForContentType(
    String contentType, {
    required bool autoCategorize,
    String? playlistTitle,
    required bool createPlaylistFolders,
  }) {
    if (playlistTitle != null && playlistTitle.isNotEmpty && createPlaylistFolders) {
      final safePl = sanitizeFilename(playlistTitle, fallback: 'Playlist');
      return autoCategorize ? 'Playlists/$safePl' : safePl;
    }
    if (!autoCategorize) return '';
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

  HttpClient _buildHttpClient() {
    final client = HttpClient()
      ..connectionTimeout = Duration(seconds: settings.connectionTimeoutSeconds);
    final proxy = settings.proxyUrl.trim();
    if (proxy.isNotEmpty) {
      final proxyUri = Uri.tryParse(proxy);
      if (proxyUri != null && proxyUri.host.isNotEmpty) {
        final port = proxyUri.hasPort ? proxyUri.port : 8080;
        client.findProxy = (_) => 'PROXY ${proxyUri.host}:$port';
      }
    }
    return client;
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
      final pyResult = await AndroidBridge.analyzeWithPython(
        url,
        proxyUrl: settings.proxyUrl.trim(),
        timeout: settings.connectionTimeoutSeconds.toDouble(),
        cookiesPath: settings.cookiesFilePath.trim(),
      );
      if (pyResult['redirect_direct_url'] is String &&
          (pyResult['redirect_direct_url'] as String).isNotEmpty) {
        return _probeDirectHttp(pyResult['redirect_direct_url'] as String);
      }
      if (pyResult['ok'] == true && pyResult['data'] is Map<String, dynamic>) {
        return _buildAnalysisResult(url, uri, pyResult['data'] as Map<String, dynamic>);
      }

      final isInstagram = pyResult['is_instagram'] == true ||
          uri.host.toLowerCase().contains('instagram.com') ||
          uri.host.toLowerCase() == 'instagr.am';
      if (isInstagram || pyResult['needs_webview'] == true) {
        final wvUrl = (pyResult['clean_url'] as String?) ?? url;
        final wvResult = await AndroidBridge.extractInstagramWithWebView(wvUrl);
        if (wvResult['ok'] == true && wvResult['data'] is Map<String, dynamic>) {
          return _buildAnalysisResult(url, uri, wvResult['data'] as Map<String, dynamic>);
        }
      }

      if (pyResult['fallback_direct'] == false &&
          pyResult['error'] is String &&
          (pyResult['error'] as String).isNotEmpty) {
        throw Exception(pyResult['error'] as String);
      }
    }

    return _probeDirectHttp(url);
  }

  MobileAnalysisResult _buildAnalysisResult(
    String url,
    Uri uri,
    Map<String, dynamic> data,
  ) {
    final isCol = data['is_collection'] == true;
    final formatsJson = (data['formats'] as List?) ?? const [];
    final subsJson = (data['subtitles'] as List?) ?? const [];
    final itemsJson = (data['items'] as List?) ?? const [];

    return MobileAnalysisResult(
      originalUrl: url,
      isCollection: isCol,
      extractor: (data['extractor'] ?? 'yt_dlp').toString(),
      platform: (data['platform'] ?? uri.host).toString(),
      contentType: (data['content_type'] ?? 'video').toString(),
      title: (data['title'] ?? 'Untitled').toString(),
      description: data['description']?.toString(),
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
      subtitles: subsJson
          .whereType<Map<String, dynamic>>()
          .map(MobileSubtitleTrack.fromJson)
          .toList(),
      items: itemsJson
          .whereType<Map<String, dynamic>>()
          .map(MobilePlaylistItem.fromJson)
          .toList(),
    );
  }

  Future<MobileAnalysisResult> _probeDirectHttp(String url) async {
    final client = _buildHttpClient();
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
    String? playlistTitle,
    String? customTreeUri,
    int? totalBytes,
  }) async {
    final id = '${DateTime.now().millisecondsSinceEpoch}_${Random().nextInt(9999)}';
    final sub = subfolderForContentType(
      contentType,
      autoCategorize: settings.autoCategorize,
      playlistTitle: playlistTitle,
      createPlaylistFolders: settings.createPlaylistFolders,
    );
    final task = MobileDownloadTask(
      id: id,
      sourceUrl: sourceUrl,
      downloadUrl: downloadUrl,
      audioDownloadUrl: audioDownloadUrl,
      muxFormat: muxFormat,
      httpHeaders: httpHeaders,
      audioHttpHeaders: audioHttpHeaders,
      filename: sanitizeFilename(filename),
      subfolder: sub,
      customTreeUri: customTreeUri ?? settings.customDownloadTreeUri,
      platform: platform,
      thumbnailUrl: thumbnailUrl,
      totalBytes: totalBytes,
      queueOrder: _nextQueueOrder++,
    );
    tasks.insert(0, task);
    _cancelFlags[id] = false;
    _pauseFlags[id] = false;
    unawaited(_persistTasks());
    _notify();
    _schedule();
    return task;
  }

  void pause(String id) {
    _pauseFlags[id] = true;
    final t = _find(id);
    if (t != null &&
        (t.status == MobileDownloadStatus.queued ||
            t.status == MobileDownloadStatus.waitingForNetwork ||
            t.status == MobileDownloadStatus.retrying)) {
      t.status = MobileDownloadStatus.paused;
      t.statusNote = 'Paused';
      unawaited(_persistTasks());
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
    unawaited(_persistTasks());
    _notify();
    _schedule();
  }

  void retry(String id) {
    final t = _find(id);
    if (t == null || t.status != MobileDownloadStatus.failed) return;
    _cancelFlags[id] = false;
    _pauseFlags[id] = false;
    t.retryCount = 0;
    t.errorMessage = null;
    t.errorDetails = null;
    t.status = MobileDownloadStatus.queued;
    t.statusNote = 'Retrying...';
    unawaited(_persistTasks());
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
      t.etaSeconds = null;
      t.statusNote = 'Cancelled';
      unawaited(_persistTasks());
      _notify();
    }
  }

  void pauseAll() {
    for (final t in tasks) {
      if (t.status == MobileDownloadStatus.queued ||
          t.status == MobileDownloadStatus.downloading ||
          t.status == MobileDownloadStatus.waitingForNetwork) {
        pause(t.id);
      }
    }
  }

  void resumeAll() {
    for (final t in tasks) {
      if (t.status == MobileDownloadStatus.paused) {
        resume(t.id);
      }
    }
  }

  void cancelAll() {
    for (final t in tasks) {
      if (t.status != MobileDownloadStatus.completed &&
          t.status != MobileDownloadStatus.cancelled) {
        cancel(t.id);
      }
    }
  }

  void clearFinished() {
    final removedIds = tasks
        .where((t) =>
            !t.isHidden &&
            (t.status == MobileDownloadStatus.completed ||
                t.status == MobileDownloadStatus.cancelled ||
                t.status == MobileDownloadStatus.failed))
        .map((t) => t.id)
        .toList();
    tasks.removeWhere((t) => removedIds.contains(t.id));
    for (final id in removedIds) {
      _cancelFlags.remove(id);
      _pauseFlags.remove(id);
    }
    unawaited(_persistTasks());
    _notify();
  }

  void hideTask(String id) {
    final t = _find(id);
    if (t == null) return;
    t.isHidden = true;
    unawaited(_persistTasks());
    _notify();
  }

  void unhideTask(String id) {
    final t = _find(id);
    if (t == null) return;
    t.isHidden = false;
    unawaited(_persistTasks());
    _notify();
  }

  Future<({bool deleted, String? error})> deleteTaskWithFile(
    MobileDownloadTask task, {
    bool notify = true,
  }) async {
    final target = task.openTargetUri ?? task.savedLocation ?? '';
    final res = await AndroidBridge.deleteDownloadedFile(target, task.filename);
    if (!res.deleted) {
      return res;
    }
    if (notify) {
      finalizeTaskRemoval(task.id);
    }
    return (deleted: true, error: null);
  }

  void finalizeTaskRemoval(String taskId) {
    tasks.removeWhere((t) => t.id == taskId);
    _cancelFlags.remove(taskId);
    _pauseFlags.remove(taskId);
    unawaited(_persistTasks());
    _notify();
  }

  void remove(String id) {
    cancel(id);
    tasks.removeWhere((t) => t.id == id);
    _cancelFlags.remove(id);
    _pauseFlags.remove(id);
    unawaited(_persistTasks());
    _notify();
  }

  MobileDownloadTask? _find(String id) {
    for (final t in tasks) {
      if (t.id == id) return t;
    }
    return null;
  }

  void _schedule() {
    while (_runningIds.length < settings.maxConcurrentDownloads) {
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

    while (_cancelFlags[task.id] != true && _pauseFlags[task.id] != true) {
      final client = _buildHttpClient();
      try {
        task.status = MobileDownloadStatus.downloading;
        task.statusNote = 'Connecting...';
        _notify();

        final limiter = settings.speedLimitKbps > 0
            ? _TokenBucket(settings.speedLimitKbps * 1024.0)
            : null;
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
            limiter: limiter,
          );
        } else {
          final vDir = Directory('${taskDir.path}/video');
          final aDir = Directory('${taskDir.path}/audio');
          final ext = task.muxFormat ?? 'mp4';
          final vFile = File('${taskDir.path}/video_track.$ext');
          final aFile = File('${taskDir.path}/audio_track.$ext');

          final probes = await Future.wait([
            _probeLengthAndRange(client, Uri.parse(task.downloadUrl), task.httpHeaders),
            _probeLengthAndRange(
                client, Uri.parse(task.audioDownloadUrl!), task.audioHttpHeaders),
          ]);
          final vProbe = probes[0];
          final aProbe = probes[1];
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
            limiter: limiter,
            preProbed: vProbe,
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
            limiter: limiter,
            preProbed: aProbe,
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

        if (finalTempFile.existsSync()) {
          final actualSize = finalTempFile.lengthSync();
          if (actualSize > 0) task.totalBytes ??= actualSize;
        }
        final saved = await AndroidBridge.saveToDownloads(
          tempPath: finalTempFile.path,
          filename: task.filename,
          subfolder: task.subfolder,
          baseFolder: settings.downloadBaseFolder,
          customTreeUri: task.customTreeUri,
        );

        task.savedLocation = saved.displayPath;
        task.openTargetUri = saved.uri;
        task.status = MobileDownloadStatus.completed;
        task.completedAt = DateTime.now();
        task.statusNote = 'Saved to ${saved.displayPath}';
        task.etaSeconds = 0;
        if (task.totalBytes != null) task.downloadedBytes = task.totalBytes!;
        if (taskDir.existsSync()) taskDir.deleteSync(recursive: true);
        if (settings.notificationsEnabled && settings.notifyOnComplete) {
          unawaited(AndroidBridge.showNotification('Download Complete', task.filename));
        }
        break;
      } on _PauseSignal {
        task.status = MobileDownloadStatus.paused;
        task.speedBps = 0;
        task.activeConnections = 0;
        task.etaSeconds = null;
        task.statusNote = 'Paused (partial files preserved)';
        break;
      } on _CancelSignal {
        task.status = MobileDownloadStatus.cancelled;
        task.speedBps = 0;
        task.activeConnections = 0;
        task.etaSeconds = null;
        task.statusNote = 'Cancelled';
        if (taskDir.existsSync()) taskDir.deleteSync(recursive: true);
        break;
      } on SocketException catch (e) {
        if (task.retryCount >= settings.maxRetries) {
          task.status = MobileDownloadStatus.failed;
          task.speedBps = 0;
          task.activeConnections = 0;
          task.errorMessage = 'Network connection lost.';
          task.errorDetails = e.toString();
          task.statusNote = 'Network error';
          if (settings.notificationsEnabled && settings.notifyOnFailed) {
            unawaited(AndroidBridge.showNotification('Download Failed', task.filename));
          }
          break;
        }
        task.status = MobileDownloadStatus.waitingForNetwork;
        task.speedBps = 0;
        task.activeConnections = 0;
        task.statusNote = 'Waiting for network...';
        unawaited(_persistTasks());
        _notify();

        final backOnline = await _waitForConnectivity(task);
        if (!backOnline) continue;
        task.retryCount++;
        task.status = MobileDownloadStatus.retrying;
        task.statusNote = 'Network restored; resuming (${task.retryCount}/${settings.maxRetries})';
        _notify();
      } catch (e) {
        if (task.retryCount < settings.maxRetries &&
            (e.toString().contains('HTTP 5') ||
                e.toString().contains('HTTP 429') ||
                e.toString().contains('timed out'))) {
          task.retryCount++;
          final delaySec = min(60, pow(2, task.retryCount).toInt());
          task.status = MobileDownloadStatus.retrying;
          task.speedBps = 0;
          task.activeConnections = 0;
          task.statusNote = 'Retrying in ${delaySec}s (${task.retryCount}/${settings.maxRetries})...';
          _notify();
          await Future.delayed(Duration(seconds: delaySec));
          continue;
        }
        task.status = MobileDownloadStatus.failed;
        task.speedBps = 0;
        task.activeConnections = 0;
        task.etaSeconds = null;
        task.errorMessage = e.toString().replaceFirst('Exception: ', '');
        task.errorDetails = e.toString();
        task.statusNote = 'Failed';
        if (settings.notificationsEnabled && settings.notifyOnFailed) {
          unawaited(AndroidBridge.showNotification('Download Failed', task.filename));
        }
        break;
      } finally {
        client.close(force: true);
      }
    }

    _runningIds.remove(task.id);
    unawaited(_persistTasks());
    _notify();
    _schedule();
  }

  Future<bool> _waitForConnectivity(MobileDownloadTask task) async {
    final targetHost = Uri.tryParse(task.downloadUrl)?.host ?? '1.1.1.1';
    while (_cancelFlags[task.id] != true && _pauseFlags[task.id] != true) {
      await Future.delayed(const Duration(seconds: 4));
      if (_cancelFlags[task.id] == true || _pauseFlags[task.id] == true) return false;
      try {
        final lookup = await InternetAddress.lookup(targetHost);
        if (lookup.isNotEmpty) return true;
      } catch (_) {}
    }
    return false;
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
    required _TokenBucket? limiter,
    (int?, bool)? preProbed,
  }) async {
    if (outputFile.existsSync() && outputFile.lengthSync() > 0) {
      return;
    }
    if (!workDir.existsSync()) workDir.createSync(recursive: true);

    final probe = preProbed ?? await _probeLengthAndRange(client, uri, headers);
    final streamTotal = probe.$1;
    final supportsRange = probe.$2;
    if (combinedTotalOverride == null && streamTotal != null) {
      task.totalBytes = streamTotal;
    }

    final chunkCount = settings.chunksPerDownload;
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
        limiter,
      );
    } else {
      if (!supportsRange) {
        task.statusNote = 'Single-connection (server does not support Range)';
      }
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
        limiter,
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
    _TokenBucket? limiter,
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
      if (!force && now.difference(lastEmit).inMilliseconds < 200) return;
      lastEmit = now;
      final dl = chunkProgress.fold(0, (a, b) => a + b);
      final secs = max(0.05, now.difference(startedAt).inMilliseconds / 1000.0);
      final speed = max(0, dl - initialBytes) / secs;
      task.downloadedBytes = baseDownloaded + dl;
      task.speedBps = speed;
      if (task.totalBytes != null && speed > 1.0) {
        task.etaSeconds = ((task.totalBytes! - task.downloadedBytes) / speed).round();
      }
      task.activeConnections = activeConns;
      task.statusNote = 'Downloading ($activeConns connections)';
      _notifyTask(task.id);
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
            if (limiter != null) await limiter.consume(bytes.length);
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
    _TokenBucket? limiter,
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
        if (limiter != null) await limiter.consume(bytes.length);
        sink.add(bytes);
        written += bytes.length;
        final now = DateTime.now();
        if (now.difference(lastEmit).inMilliseconds >= 200) {
          lastEmit = now;
          final secs = max(0.05, now.difference(startedAt).inMilliseconds / 1000.0);
          final speed = (written - offset) / secs;
          task.downloadedBytes = baseDownloaded + written;
          task.speedBps = speed;
          if (task.totalBytes != null && speed > 1.0) {
            task.etaSeconds = ((task.totalBytes! - task.downloadedBytes) / speed).round();
          }
          _notifyTask(task.id);
        }
      }
      await sink.flush();
    } finally {
      await sink.close();
    }
    partFile.renameSync(outputFile.path);
  }
}
