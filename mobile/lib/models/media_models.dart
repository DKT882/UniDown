// Data models for mobile media analysis, settings, and persistent download tasks.

import 'package:flutter/material.dart';

enum MobileDownloadStatus {
  queued,
  downloading,
  paused,
  waitingForNetwork,
  retrying,
  merging,
  completed,
  cancelled,
  failed,
}

class MobileSubtitleTrack {
  final String language;
  final String languageName;
  final String ext;
  final bool isAuto;
  final String url;

  MobileSubtitleTrack({
    required this.language,
    required this.languageName,
    required this.ext,
    required this.isAuto,
    required this.url,
  });

  factory MobileSubtitleTrack.fromJson(Map<String, dynamic> json) {
    return MobileSubtitleTrack(
      language: (json['language'] ?? 'en').toString(),
      languageName: (json['language_name'] ?? 'English').toString(),
      ext: (json['ext'] ?? 'vtt').toString(),
      isAuto: json['is_auto'] == true,
      url: (json['url'] ?? '').toString(),
    );
  }
}

class MobileFormatOption {
  final String formatId;
  final String ext;
  final String qualityLabel;
  final String category; // video_audio | audio | video_only | original
  final String? resolution;
  final int? filesizeBytes;
  final bool filesizeIsEstimate;
  final bool hasVideo;
  final bool hasAudio;
  final String mediaUrl;
  final String? audioMediaUrl;
  final String? muxFormat;
  final Map<String, String> httpHeaders;
  final Map<String, String> audioHttpHeaders;

  MobileFormatOption({
    required this.formatId,
    required this.ext,
    required this.qualityLabel,
    this.category = 'video_audio',
    this.resolution,
    this.filesizeBytes,
    this.filesizeIsEstimate = false,
    this.hasVideo = false,
    this.hasAudio = false,
    required this.mediaUrl,
    this.audioMediaUrl,
    this.muxFormat,
    this.httpHeaders = const {},
    this.audioHttpHeaders = const {},
  });

  static Map<String, String> _parseHeaders(dynamic raw) {
    if (raw is! Map) return const {};
    return raw.map((k, v) => MapEntry(k.toString(), v.toString()));
  }

  factory MobileFormatOption.fromJson(Map<String, dynamic> json) {
    return MobileFormatOption(
      formatId: (json['format_id'] ?? 'default').toString(),
      ext: (json['ext'] ?? 'mp4').toString(),
      qualityLabel: (json['quality_label'] ?? 'Default').toString(),
      category: (json['category'] ?? 'video_audio').toString(),
      resolution: json['resolution']?.toString(),
      filesizeBytes: json['filesize_bytes'] is num ? (json['filesize_bytes'] as num).toInt() : null,
      filesizeIsEstimate: json['filesize_is_estimate'] == true,
      hasVideo: json['has_video'] == true,
      hasAudio: json['has_audio'] == true,
      mediaUrl: (json['media_url'] ?? '').toString(),
      audioMediaUrl: json['audio_media_url']?.toString(),
      muxFormat: json['mux_format']?.toString(),
      httpHeaders: _parseHeaders(json['http_headers']),
      audioHttpHeaders: _parseHeaders(json['audio_http_headers']),
    );
  }
}

class MobilePlaylistItem {
  final int index;
  final String url;
  final String title;
  final double? durationSeconds;
  final String? thumbnailUrl;
  final String? ext;
  final String mediaType; // video | audio | image | gif | document | archive | other
  final bool isAvailable;
  final String? unavailableReason;
  final List<MobileFormatOption> formats;
  final Map<String, String> httpHeaders;
  bool selected;
  String? overrideCategory; // null = inherit global
  String? overrideQuality; // null = inherit global

  MobilePlaylistItem({
    required this.index,
    required this.url,
    required this.title,
    this.durationSeconds,
    this.thumbnailUrl,
    this.ext,
    this.mediaType = 'video',
    this.isAvailable = true,
    this.unavailableReason,
    this.formats = const [],
    this.httpHeaders = const {},
    this.selected = true,
    this.overrideCategory,
    this.overrideQuality,
  });

  factory MobilePlaylistItem.fromJson(Map<String, dynamic> json) {
    final avail = json['is_available'] != false;
    final rawFmts = (json['formats'] as List?) ?? const [];
    return MobilePlaylistItem(
      index: json['index'] is num ? (json['index'] as num).toInt() : 1,
      url: (json['url'] ?? '').toString(),
      title: (json['title'] ?? 'Item').toString(),
      durationSeconds: json['duration_seconds'] is num
          ? (json['duration_seconds'] as num).toDouble()
          : null,
      thumbnailUrl: json['thumbnail_url']?.toString(),
      ext: json['ext']?.toString(),
      mediaType: (json['media_type'] ?? 'video').toString(),
      isAvailable: avail,
      unavailableReason: json['unavailable_reason']?.toString(),
      formats: rawFmts
          .whereType<Map<String, dynamic>>()
          .map(MobileFormatOption.fromJson)
          .toList(),
      httpHeaders: MobileFormatOption._parseHeaders(json['http_headers']),
      selected: avail,
    );
  }
}

class MobileAnalysisResult {
  final String originalUrl;
  final bool isCollection;
  final String extractor;
  final String platform;
  final String contentType;
  final String title;
  final String? description;
  final String? uploader;
  final double? durationSeconds;
  final String? thumbnailUrl;
  final bool supportsRange;
  final List<MobileFormatOption> formats;
  final List<MobileSubtitleTrack> subtitles;
  final List<MobilePlaylistItem> items;

  MobileAnalysisResult({
    required this.originalUrl,
    required this.isCollection,
    required this.extractor,
    required this.platform,
    required this.contentType,
    required this.title,
    this.description,
    this.uploader,
    this.durationSeconds,
    this.thumbnailUrl,
    this.supportsRange = false,
    this.formats = const [],
    this.subtitles = const [],
    this.items = const [],
  });

  bool get hasManualSubtitles => subtitles.any((s) => !s.isAuto);
  bool get hasAutoCaptions => subtitles.any((s) => s.isAuto);
}

class MobileSettings {
  // General
  ThemeMode themeMode;
  bool glassEffect;
  bool animationsEnabled;
  String customBackgroundPath;
  String customBackgroundLabel;
  String downloadBaseFolder;
  String customDownloadTreeUri;
  String customDownloadLabel;
  bool autoCategorize;
  bool createPlaylistFolders;
  String filenameTemplate;
  String duplicatePolicy; // rename | skip | ask
  bool clipboardMonitoring;
  bool notificationsEnabled;
  bool notifyOnComplete;
  bool notifyOnFailed;
  bool autoCheckUpdates;

  // Downloads
  int maxConcurrentDownloads;
  int chunksPerDownload;
  int speedLimitKbps; // 0 = unlimited
  String defaultVideoQuality;
  String defaultAudioFormat;
  String defaultAudioBitrate;
  int maxRetries;
  int connectionTimeoutSeconds;
  bool autoResumeOnStartup;
  String qualityFallback; // closest_lower | closest_any

  // Advanced
  String proxyUrl;
  String cookiesFilePath;
  String cookiesLabel;

  MobileSettings({
    this.themeMode = ThemeMode.system,
    this.glassEffect = true,
    this.animationsEnabled = true,
    this.customBackgroundPath = '',
    this.customBackgroundLabel = '',
    this.downloadBaseFolder = 'UniversalDownloader',
    this.customDownloadTreeUri = '',
    this.customDownloadLabel = '',
    this.autoCategorize = true,
    this.createPlaylistFolders = true,
    this.filenameTemplate = '{title}',
    this.duplicatePolicy = 'rename',
    this.clipboardMonitoring = false,
    this.notificationsEnabled = true,
    this.notifyOnComplete = true,
    this.notifyOnFailed = true,
    this.autoCheckUpdates = true,
    this.maxConcurrentDownloads = 2,
    this.chunksPerDownload = 4,
    this.speedLimitKbps = 0,
    this.defaultVideoQuality = 'best',
    this.defaultAudioFormat = 'm4a',
    this.defaultAudioBitrate = 'best',
    this.maxRetries = 5,
    this.connectionTimeoutSeconds = 20,
    this.autoResumeOnStartup = true,
    this.qualityFallback = 'closest_lower',
    this.proxyUrl = '',
    this.cookiesFilePath = '',
    this.cookiesLabel = '',
  });

  String get displayDownloadLocation => customDownloadTreeUri.isNotEmpty
      ? (customDownloadLabel.isNotEmpty ? customDownloadLabel : 'Custom Folder')
      : 'Downloads/$downloadBaseFolder';

  Map<String, dynamic> toJson() => {
        'themeMode': themeMode.name,
        'glassEffect': glassEffect,
        'animationsEnabled': animationsEnabled,
        'customBackgroundPath': customBackgroundPath,
        'customBackgroundLabel': customBackgroundLabel,
        'downloadBaseFolder': downloadBaseFolder,
        'customDownloadTreeUri': customDownloadTreeUri,
        'customDownloadLabel': customDownloadLabel,
        'autoCategorize': autoCategorize,
        'createPlaylistFolders': createPlaylistFolders,
        'filenameTemplate': filenameTemplate,
        'duplicatePolicy': duplicatePolicy,
        'clipboardMonitoring': clipboardMonitoring,
        'notificationsEnabled': notificationsEnabled,
        'notifyOnComplete': notifyOnComplete,
        'notifyOnFailed': notifyOnFailed,
        'autoCheckUpdates': autoCheckUpdates,
        'maxConcurrentDownloads': maxConcurrentDownloads,
        'chunksPerDownload': chunksPerDownload,
        'speedLimitKbps': speedLimitKbps,
        'defaultVideoQuality': defaultVideoQuality,
        'defaultAudioFormat': defaultAudioFormat,
        'defaultAudioBitrate': defaultAudioBitrate,
        'maxRetries': maxRetries,
        'connectionTimeoutSeconds': connectionTimeoutSeconds,
        'autoResumeOnStartup': autoResumeOnStartup,
        'qualityFallback': qualityFallback,
        'proxyUrl': proxyUrl,
        'cookiesFilePath': cookiesFilePath,
        'cookiesLabel': cookiesLabel,
      };

  factory MobileSettings.fromJson(Map<String, dynamic> j) {
    final themeStr = (j['themeMode'] ?? 'system').toString();
    final mode = ThemeMode.values.firstWhere(
      (m) => m.name == themeStr,
      orElse: () => ThemeMode.system,
    );
    return MobileSettings(
      themeMode: mode,
      glassEffect: j['glassEffect'] != false,
      animationsEnabled: j['animationsEnabled'] != false,
      customBackgroundPath: (j['customBackgroundPath'] ?? '').toString(),
      customBackgroundLabel: (j['customBackgroundLabel'] ?? '').toString(),
      downloadBaseFolder: (j['downloadBaseFolder'] ?? 'UniversalDownloader').toString(),
      customDownloadTreeUri: (j['customDownloadTreeUri'] ?? '').toString(),
      customDownloadLabel: (j['customDownloadLabel'] ?? '').toString(),
      autoCategorize: j['autoCategorize'] != false,
      createPlaylistFolders: j['createPlaylistFolders'] != false,
      filenameTemplate: (j['filenameTemplate'] ?? '{title}').toString(),
      duplicatePolicy: (j['duplicatePolicy'] ?? 'rename').toString(),
      clipboardMonitoring: j['clipboardMonitoring'] == true,
      notificationsEnabled: j['notificationsEnabled'] != false,
      notifyOnComplete: j['notifyOnComplete'] != false,
      notifyOnFailed: j['notifyOnFailed'] != false,
      autoCheckUpdates: j['autoCheckUpdates'] != false,
      maxConcurrentDownloads: (j['maxConcurrentDownloads'] as num?)?.toInt().clamp(1, 8) ?? 2,
      chunksPerDownload: [1, 2, 4, 8, 16].contains(j['chunksPerDownload'])
          ? (j['chunksPerDownload'] as int)
          : 4,
      speedLimitKbps: (j['speedLimitKbps'] as num?)?.toInt().clamp(0, 1000000) ?? 0,
      defaultVideoQuality: (j['defaultVideoQuality'] ?? 'best').toString(),
      defaultAudioFormat: (j['defaultAudioFormat'] ?? 'm4a').toString(),
      defaultAudioBitrate: (j['defaultAudioBitrate'] ?? 'best').toString(),
      maxRetries: (j['maxRetries'] as num?)?.toInt().clamp(0, 20) ?? 5,
      connectionTimeoutSeconds:
          (j['connectionTimeoutSeconds'] as num?)?.toInt().clamp(5, 120) ?? 20,
      autoResumeOnStartup: j['autoResumeOnStartup'] != false,
      qualityFallback: (j['qualityFallback'] ?? 'closest_lower').toString(),
      proxyUrl: (j['proxyUrl'] ?? '').toString(),
      cookiesFilePath: (j['cookiesFilePath'] ?? '').toString(),
      cookiesLabel: (j['cookiesLabel'] ?? '').toString(),
    );
  }
}

class MobileDownloadTask {
  final String id;
  final String sourceUrl;
  String downloadUrl;
  String? audioDownloadUrl;
  final String? muxFormat;
  final Map<String, String> httpHeaders;
  final Map<String, String> audioHttpHeaders;
  final String filename;
  final String subfolder;
  final String customTreeUri;
  final String platform;
  final String? thumbnailUrl;
  final DateTime createdAt;
  DateTime? completedAt;
  bool isHidden;
  int queueOrder;
  MobileDownloadStatus status;
  int downloadedBytes;
  int? totalBytes;
  double speedBps;
  int? etaSeconds;
  int activeConnections;
  int retryCount;
  String? statusNote;
  String? savedLocation;
  String? openTargetUri;
  String? errorMessage;
  String? errorDetails;

  MobileDownloadTask({
    required this.id,
    required this.sourceUrl,
    required this.downloadUrl,
    this.audioDownloadUrl,
    this.muxFormat,
    this.httpHeaders = const {},
    this.audioHttpHeaders = const {},
    required this.filename,
    required this.subfolder,
    this.customTreeUri = '',
    required this.platform,
    this.thumbnailUrl,
    DateTime? createdAt,
    this.completedAt,
    this.isHidden = false,
    this.queueOrder = 0,
    this.status = MobileDownloadStatus.queued,
    this.downloadedBytes = 0,
    this.totalBytes,
    this.speedBps = 0,
    this.etaSeconds,
    this.activeConnections = 0,
    this.retryCount = 0,
    this.statusNote,
    this.savedLocation,
    this.openTargetUri,
    this.errorMessage,
    this.errorDetails,
  }) : createdAt = createdAt ?? DateTime.now();

  double get progress {
    final total = totalBytes;
    if (total == null || total <= 0) return 0.0;
    return (downloadedBytes / total).clamp(0.0, 1.0);
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'sourceUrl': sourceUrl,
        'downloadUrl': downloadUrl,
        'audioDownloadUrl': audioDownloadUrl,
        'muxFormat': muxFormat,
        'httpHeaders': httpHeaders,
        'audioHttpHeaders': audioHttpHeaders,
        'filename': filename,
        'subfolder': subfolder,
        'customTreeUri': customTreeUri,
        'platform': platform,
        'thumbnailUrl': thumbnailUrl,
        'createdAt': createdAt.toIso8601String(),
        'completedAt': completedAt?.toIso8601String(),
        'isHidden': isHidden,
        'queueOrder': queueOrder,
        'status': status.name,
        'downloadedBytes': downloadedBytes,
        'totalBytes': totalBytes,
        'statusNote': statusNote,
        'savedLocation': savedLocation,
        'openTargetUri': openTargetUri,
        'errorMessage': errorMessage,
        'errorDetails': errorDetails,
      };

  factory MobileDownloadTask.fromJson(Map<String, dynamic> j) {
    final stName = (j['status'] ?? 'queued').toString();
    final parsedStatus = MobileDownloadStatus.values.firstWhere(
      (s) => s.name == stName,
      orElse: () => MobileDownloadStatus.paused,
    );
    return MobileDownloadTask(
      id: (j['id'] ?? '').toString(),
      sourceUrl: (j['sourceUrl'] ?? '').toString(),
      downloadUrl: (j['downloadUrl'] ?? '').toString(),
      audioDownloadUrl: j['audioDownloadUrl']?.toString(),
      muxFormat: j['muxFormat']?.toString(),
      httpHeaders: MobileFormatOption._parseHeaders(j['httpHeaders']),
      audioHttpHeaders: MobileFormatOption._parseHeaders(j['audioHttpHeaders']),
      filename: (j['filename'] ?? 'download.bin').toString(),
      subfolder: (j['subfolder'] ?? 'Others').toString(),
      customTreeUri: (j['customTreeUri'] ?? '').toString(),
      platform: (j['platform'] ?? '').toString(),
      thumbnailUrl: j['thumbnailUrl']?.toString(),
      createdAt: DateTime.tryParse((j['createdAt'] ?? '').toString()) ?? DateTime.now(),
      completedAt: j['completedAt'] != null
          ? DateTime.tryParse(j['completedAt'].toString())
          : null,
      isHidden: j['isHidden'] == true,
      queueOrder: (j['queueOrder'] as num?)?.toInt() ?? 0,
      status: parsedStatus,
      downloadedBytes: (j['downloadedBytes'] as num?)?.toInt() ?? 0,
      totalBytes: (j['totalBytes'] as num?)?.toInt(),
      statusNote: j['statusNote']?.toString(),
      savedLocation: j['savedLocation']?.toString(),
      openTargetUri: j['openTargetUri']?.toString(),
      errorMessage: j['errorMessage']?.toString(),
      errorDetails: j['errorDetails']?.toString(),
    );
  }
}

class MobileUpdateInfo {
  final String currentVersion;
  final String latestVersion;
  final String releaseUrl;
  final bool hasUpdate;

  const MobileUpdateInfo({
    required this.currentVersion,
    required this.latestVersion,
    required this.releaseUrl,
    required this.hasUpdate,
  });
}
