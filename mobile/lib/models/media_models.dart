// Data models for mobile media analysis and download tasks.

enum MobileDownloadStatus {
  queued,
  downloading,
  paused,
  waitingForNetwork,
  merging,
  completed,
  cancelled,
  failed,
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
  final bool isAvailable;
  final String? unavailableReason;
  bool selected;

  MobilePlaylistItem({
    required this.index,
    required this.url,
    required this.title,
    this.durationSeconds,
    this.thumbnailUrl,
    this.ext,
    this.isAvailable = true,
    this.unavailableReason,
    this.selected = true,
  });

  factory MobilePlaylistItem.fromJson(Map<String, dynamic> json) {
    final avail = json['is_available'] != false;
    return MobilePlaylistItem(
      index: json['index'] is num ? (json['index'] as num).toInt() : 1,
      url: (json['url'] ?? '').toString(),
      title: (json['title'] ?? 'Item').toString(),
      durationSeconds: json['duration_seconds'] is num
          ? (json['duration_seconds'] as num).toDouble()
          : null,
      thumbnailUrl: json['thumbnail_url']?.toString(),
      ext: json['ext']?.toString(),
      isAvailable: avail,
      unavailableReason: json['unavailable_reason']?.toString(),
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
  final String? uploader;
  final double? durationSeconds;
  final String? thumbnailUrl;
  final bool supportsRange;
  final List<MobileFormatOption> formats;
  final List<MobilePlaylistItem> items;

  MobileAnalysisResult({
    required this.originalUrl,
    required this.isCollection,
    required this.extractor,
    required this.platform,
    required this.contentType,
    required this.title,
    this.uploader,
    this.durationSeconds,
    this.thumbnailUrl,
    this.supportsRange = false,
    this.formats = const [],
    this.items = const [],
  });
}

class MobileDownloadTask {
  final String id;
  final String sourceUrl;
  final String downloadUrl;
  final String? audioDownloadUrl;
  final String? muxFormat;
  final Map<String, String> httpHeaders;
  final Map<String, String> audioHttpHeaders;
  final String filename;
  final String subfolder;
  final String platform;
  final String? thumbnailUrl;
  MobileDownloadStatus status;
  int downloadedBytes;
  int? totalBytes;
  double speedBps;
  int activeConnections;
  String? statusNote;
  String? savedLocation;
  String? errorMessage;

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
    required this.platform,
    this.thumbnailUrl,
    this.status = MobileDownloadStatus.queued,
    this.downloadedBytes = 0,
    this.totalBytes,
    this.speedBps = 0,
    this.activeConnections = 0,
    this.statusNote,
    this.savedLocation,
    this.errorMessage,
  });

  double get progress {
    final total = totalBytes;
    if (total == null || total <= 0) return 0.0;
    return (downloadedBytes / total).clamp(0.0, 1.0);
  }
}
