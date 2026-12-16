import 'dart:async';
import 'dart:collection';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../models/media_models.dart';
import '../services/android_bridge.dart';
import '../services/mobile_download_engine.dart';

/// Truncates [filename] in the middle to fit within [maxWidth] on a single line,
/// preserving the file extension whenever possible and never altering the real file name.
String truncateMiddlePreservingExt(
  String filename, {
  required double maxWidth,
  required TextStyle style,
}) {
  if (filename.isEmpty || maxWidth <= 0) return filename;

  double measure(String text) {
    final painter = TextPainter(
      text: TextSpan(text: text, style: style),
      maxLines: 1,
      textDirection: TextDirection.ltr,
    )..layout();
    return painter.width;
  }

  if (measure(filename) <= maxWidth) return filename;

  final runes = filename.runes.toList();
  final lastDot = filename.lastIndexOf('.');
  final hasValidExt = lastDot > 0 && (filename.length - lastDot) <= 11;

  if (!hasValidExt) {
    var lo = 1;
    var hi = runes.length;
    var best = '...';
    while (lo <= hi) {
      final mid = (lo + hi) >> 1;
      final candidate = '${String.fromCharCodes(runes.take(mid))}...';
      if (measure(candidate) <= maxWidth) {
        best = candidate;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    return best;
  }

  // Keep extension without duplicating the dot when rendered with "..."
  // e.g. "A.Business.Proposal.S01.1080p...zip" -> "A.Business.Proposal.S01...zip"
  final extWithoutDot = filename.substring(lastDot + 1);
  final stemRunes = filename.substring(0, lastDot).runes.toList();
  final suffix = '...$extWithoutDot';

  if (measure(suffix) > maxWidth) {
    final fallbackExt = '...${extWithoutDot.substring(0, extWithoutDot.length.clamp(0, 4))}';
    return measure(fallbackExt) <= maxWidth ? fallbackExt : '...';
  }

  var lo = 1;
  var hi = stemRunes.length;
  var best = suffix;
  while (lo <= hi) {
    final mid = (lo + hi) >> 1;
    final candidate = '${String.fromCharCodes(stemRunes.take(mid))}$suffix';
    if (measure(candidate) <= maxWidth) {
      best = candidate;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return best;
}

String formatBytesCompact(int bytes) {
  if (bytes < 1024) return '$bytes B';
  if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
  if (bytes < 1024 * 1024 * 1024) return '${(bytes / (1024 * 1024)).toStringAsFixed(2)} MB';
  return '${(bytes / (1024 * 1024 * 1024)).toStringAsFixed(2)} GB';
}

String formatEtaCompact(int seconds) {
  if (seconds <= 0) return 'Almost done';
  if (seconds < 60) return '${seconds}s left';
  final mins = seconds ~/ 60;
  if (mins < 60) return '$mins min left';
  final hrs = mins ~/ 60;
  final remMins = mins % 60;
  return remMins > 0 ? '$hrs hr $remMins min left' : '$hrs hr left';
}

String formatRelativeTime(DateTime date, {DateTime? now}) {
  final ref = now ?? DateTime.now();
  final diff = ref.difference(date);
  if (diff.inSeconds < 60) return 'Just now';
  if (diff.inMinutes < 60) {
    final m = diff.inMinutes;
    return m == 1 ? '1 min ago' : '$m min ago';
  }
  if (diff.inHours < 24) {
    final h = diff.inHours;
    return h == 1 ? '1 hour ago' : '$h hours ago';
  }
  if (diff.inDays == 1) return 'Yesterday';
  if (diff.inDays < 7) return '${diff.inDays} days ago';
  const months = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
  ];
  final mLabel = months[(date.month - 1).clamp(0, 11)];
  return date.year == ref.year
      ? '${date.day} $mLabel'
      : '${date.day} $mLabel ${date.year}';
}

/// Bounded in-memory thumbnail path cache preventing duplicate native work.
class ThumbnailMemoryCache {
  static const int _maxEntries = 100;
  static final LinkedHashMap<String, String?> _cache = LinkedHashMap();
  static final Map<String, Future<String?>> _inflight = {};
  static final Set<String> _animatedOnce = {};

  static String _key(String target, String filename) => '$target|$filename';

  static bool hasCached(String target, String filename) =>
      _cache.containsKey(_key(target, filename));

  static String? getCached(String target, String filename) {
    final key = _key(target, filename);
    if (!_cache.containsKey(key)) return null;
    final val = _cache.remove(key);
    _cache[key] = val;
    return val;
  }

  static bool consumeFirstAnimation(String id) => _animatedOnce.add(id);

  static void evict(String target, String filename) {
    final key = _key(target, filename);
    _cache.remove(key);
  }

  static Future<String?> load(String target, String filename) {
    final key = _key(target, filename);
    if (_cache.containsKey(key)) {
      return Future.value(getCached(target, filename));
    }
    final pending = _inflight[key];
    if (pending != null) return pending;

    final future = AndroidBridge.getFileThumbnail(target, filename).then((path) {
      _inflight.remove(key);
      _cache[key] = path;
      while (_cache.length > _maxEntries) {
        _cache.remove(_cache.keys.first);
      }
      return path;
    }).catchError((_) {
      _inflight.remove(key);
      return null;
    });
    _inflight[key] = future;
    return future;
  }
}

class DownloadListItem extends StatefulWidget {
  final MobileDownloadTask task;
  final MobileDownloadEngine engine;
  final VoidCallback? onListChanged;

  const DownloadListItem({
    super.key,
    required this.task,
    required this.engine,
    this.onListChanged,
  });

  @override
  State<DownloadListItem> createState() => _DownloadListItemState();
}

class _DownloadListItemState extends State<DownloadListItem> {
  static bool _swipeDialogOpen = false;
  static final Set<String> _enteredIds = {};

  StreamSubscription<String>? _taskSub;
  String? _thumbPath;
  bool _hadCachedThumb = false;
  bool _thresholdHapticSent = false;
  double _entryOpacity = 1.0;

  @override
  void initState() {
    super.initState();
    _taskSub = widget.engine.onTaskChanged
        .where((id) => id == widget.task.id)
        .listen((_) {
      if (mounted) setState(() {});
    });

    if (_enteredIds.add(widget.task.id) && widget.engine.settings.animationsEnabled) {
      _entryOpacity = 0.0;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) setState(() => _entryOpacity = 1.0);
      });
    }

    _resolveThumbnailIfNeeded();
  }

  @override
  void didUpdateWidget(covariant DownloadListItem oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.task.id != widget.task.id ||
        oldWidget.task.status != widget.task.status ||
        oldWidget.task.openTargetUri != widget.task.openTargetUri) {
      _resolveThumbnailIfNeeded();
    }
  }

  @override
  void dispose() {
    _taskSub?.cancel();
    super.dispose();
  }

  bool get _supportsNativeThumbnail {
    final ext = _extOf(widget.task.filename);
    const eligible = {
      'jpg', 'jpeg', 'png', 'webp', 'gif', 'bmp',
      'mp4', 'mkv', 'webm', 'mov', 'avi', 'm4v', '3gp', 'ts',
      'mp3', 'm4a', 'flac', 'aac', 'ogg', 'opus', 'wav',
      'pdf', 'apk',
    };
    return widget.task.status == MobileDownloadStatus.completed &&
        (widget.task.openTargetUri ?? '').isNotEmpty &&
        eligible.contains(ext);
  }

  void _resolveThumbnailIfNeeded() {
    if (!_supportsNativeThumbnail) return;
    final target = widget.task.openTargetUri!;
    final filename = widget.task.filename;
    if (ThumbnailMemoryCache.hasCached(target, filename)) {
      _hadCachedThumb = true;
      _thumbPath = ThumbnailMemoryCache.getCached(target, filename);
      return;
    }
    _hadCachedThumb = false;
    unawaited(
      ThumbnailMemoryCache.load(target, filename).then((path) {
        if (mounted && path != _thumbPath) {
          setState(() => _thumbPath = path);
        }
      }),
    );
  }

  static String _extOf(String filename) {
    final idx = filename.lastIndexOf('.');
    if (idx <= 0 || idx == filename.length - 1) return '';
    return filename.substring(idx + 1).toLowerCase();
  }

  static (IconData, Color) _iconForExtension(String ext, ColorScheme cs) {
    if (const {'jpg', 'jpeg', 'png', 'webp', 'gif', 'bmp', 'svg'}.contains(ext)) {
      return (Icons.image_outlined, cs.primary);
    }
    if (const {'mp4', 'mkv', 'webm', 'mov', 'avi', 'm4v', '3gp', 'ts'}.contains(ext)) {
      return (Icons.movie_outlined, cs.tertiary);
    }
    if (const {'mp3', 'm4a', 'flac', 'aac', 'ogg', 'opus', 'wav'}.contains(ext)) {
      return (Icons.audiotrack_rounded, cs.secondary);
    }
    if (ext == 'pdf') {
      return (Icons.picture_as_pdf_outlined, const Color(0xFFD93025));
    }
    if (ext == 'apk') {
      return (Icons.android_rounded, const Color(0xFF1E8E3E));
    }
    if (const {'zip', 'rar', '7z', 'tar', 'gz', 'bz2', 'xz'}.contains(ext)) {
      return (Icons.folder_zip_outlined, const Color(0xFFE37400));
    }
    if (const {'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'txt', 'csv', 'epub'}.contains(ext)) {
      return (Icons.description_outlined, cs.primary);
    }
    return (Icons.insert_drive_file_outlined, cs.onSurfaceVariant);
  }

  bool _reduceMotion(BuildContext context) =>
      (MediaQuery.maybeOf(context)?.disableAnimations ?? false) ||
      !widget.engine.settings.animationsEnabled;

  Future<void> _handleHide() async {
    final t = widget.task;
    widget.engine.hideTask(t.id);
    if (!mounted) return;
    final messenger = ScaffoldMessenger.of(context);
    messenger.clearSnackBars();
    messenger.showSnackBar(
      SnackBar(
        content: const Text('Removed from downloads'),
        behavior: SnackBarBehavior.floating,
        action: SnackBarAction(
          label: 'Undo',
          onPressed: () => widget.engine.unhideTask(t.id),
        ),
      ),
    );
  }

  Future<bool> _confirmAndDeleteFile({bool notifyImmediately = true}) async {
    if (_swipeDialogOpen) return false;
    _swipeDialogOpen = true;
    try {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Delete file?'),
          content: Text(
            'This will permanently delete "${widget.task.filename}" from your device storage.',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              style: FilledButton.styleFrom(
                backgroundColor: Theme.of(ctx).colorScheme.error,
                foregroundColor: Theme.of(ctx).colorScheme.onError,
              ),
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Delete'),
            ),
          ],
        ),
      );
      if (confirmed != true || !mounted) return false;

      final res = await widget.engine.deleteTaskWithFile(
        widget.task,
        notify: notifyImmediately,
      );
      if (res.deleted) {
        final target = widget.task.openTargetUri;
        if (target != null && target.isNotEmpty) {
          ThumbnailMemoryCache.evict(target, widget.task.filename);
        }
        return true;
      }

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(res.error ?? 'Could not delete file from storage.'),
            backgroundColor: Theme.of(context).colorScheme.error,
          ),
        );
      }
      return false;
    } finally {
      _swipeDialogOpen = false;
    }
  }

  void _showDetailsDialog() {
    final t = widget.task;
    final total = t.totalBytes;
    final sizeLabel = total != null
        ? formatBytesCompact(total)
        : (t.downloadedBytes > 0 ? formatBytesCompact(t.downloadedBytes) : 'Unknown');
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(t.status == MobileDownloadStatus.completed ? 'File Details' : 'Download Details'),
        content: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              _detailRow('File name', t.filename),
              _detailRow('Size', sizeLabel),
              if (t.savedLocation != null && t.savedLocation!.isNotEmpty)
                _detailRow('Location', t.savedLocation!),
              _detailRow('Source', t.platform),
              _detailRow(
                t.status == MobileDownloadStatus.completed ? 'Completed' : 'Status',
                t.status == MobileDownloadStatus.completed
                    ? formatRelativeTime(t.completedAt ?? t.createdAt)
                    : '${t.status.name.toUpperCase()}${t.statusNote != null ? ' • ${t.statusNote}' : ''}',
              ),
              if (t.errorMessage != null) _detailRow('Error', t.errorMessage!),
              if (t.errorDetails != null && t.errorDetails != t.errorMessage)
                _detailRow('Diagnostics', t.errorDetails!),
              const SizedBox(height: 6),
              const Text('Source URL', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
              const SizedBox(height: 2),
              SelectableText(t.sourceUrl, style: const TextStyle(fontSize: 12)),
            ],
          ),
        ),
        actions: [
          TextButton(
            onPressed: () {
              Clipboard.setData(ClipboardData(text: t.sourceUrl));
              Navigator.pop(ctx);
              ScaffoldMessenger.of(context).showSnackBar(
                const SnackBar(content: Text('Download link copied')),
              );
            },
            child: const Text('Copy Link'),
          ),
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('Close'),
          ),
        ],
      ),
    );
  }

  static Widget _detailRow(String label, String value) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w600)),
          const SizedBox(height: 1),
          SelectableText(value, style: const TextStyle(fontSize: 13)),
        ],
      ),
    );
  }

  Widget _buildThumbnail(BuildContext context, bool reduceMotion) {
    final cs = Theme.of(context).colorScheme;
    final ext = _extOf(widget.task.filename);
    final (icon, accent) = _iconForExtension(ext, cs);

    final Widget fallbackPlaceholder = Container(
      width: 48,
      height: 48,
      decoration: BoxDecoration(
        color: accent.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Icon(icon, color: accent, size: 24),
    );

    final path = _thumbPath;
    if (path == null || path.isEmpty) {
      return fallbackPlaceholder;
    }

    final file = File(path);
    final Widget thumbImg = ClipRRect(
      key: ValueKey('thumb_$path'),
      borderRadius: BorderRadius.circular(10),
      child: Image.file(
        file,
        width: 48,
        height: 48,
        fit: BoxFit.cover,
        cacheWidth: 144,
        gaplessPlayback: true,
        errorBuilder: (_, _, _) => fallbackPlaceholder,
      ),
    );

    if (reduceMotion || _hadCachedThumb) {
      return thumbImg;
    }

    return AnimatedSwitcher(
      duration: const Duration(milliseconds: 160),
      child: thumbImg,
    );
  }

  Widget _buildSubtitle(BuildContext context, bool reduceMotion) {
    final t = widget.task;
    final cs = Theme.of(context).colorScheme;
    final subStyle = Theme.of(context).textTheme.bodySmall?.copyWith(
          color: cs.onSurfaceVariant,
          fontSize: 12,
        );

    if (t.status == MobileDownloadStatus.completed) {
      final finalBytes = t.totalBytes ?? t.downloadedBytes;
      final sizeStr = finalBytes > 0 ? formatBytesCompact(finalBytes) : 'Unknown size';
      final whenStr = formatRelativeTime(t.completedAt ?? t.createdAt);
      return Text(
        '$sizeStr • $whenStr',
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: subStyle,
      );
    }

    if (t.status == MobileDownloadStatus.downloading) {
      final total = t.totalBytes;
      final hasTotal = total != null && total > 0;
      final line1 = hasTotal
          ? '${(t.progress * 100).toStringAsFixed(0)}% • ${formatBytesCompact(t.downloadedBytes)} / ${formatBytesCompact(total)}'
          : 'Downloading • ${formatBytesCompact(t.downloadedBytes)} / Unknown size';
      final speed = t.speedBps;
      final line2 = speed > 0
          ? '${formatBytesCompact(speed.round())}/s • ${t.etaSeconds != null ? formatEtaCompact(t.etaSeconds!) : 'ETA unknown'}'
          : (t.statusNote ?? 'Connecting...');

      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          const SizedBox(height: 5),
          ClipRRect(
            borderRadius: BorderRadius.circular(4),
            child: (hasTotal && !reduceMotion)
                ? TweenAnimationBuilder<double>(
                    tween: Tween<double>(end: t.progress.clamp(0.0, 1.0)),
                    duration: const Duration(milliseconds: 180),
                    curve: Curves.easeOut,
                    builder: (_, val, _) => LinearProgressIndicator(value: val, minHeight: 4),
                  )
                : LinearProgressIndicator(
                    value: hasTotal ? t.progress : null,
                    minHeight: 4,
                  ),
          ),
          const SizedBox(height: 5),
          Text(line1, maxLines: 1, overflow: TextOverflow.ellipsis, style: subStyle),
          Text(line2, maxLines: 1, overflow: TextOverflow.ellipsis, style: subStyle),
        ],
      );
    }

    if (t.status == MobileDownloadStatus.paused) {
      final total = t.totalBytes;
      final hasTotal = total != null && total > 0;
      final text = hasTotal
          ? 'Paused • ${formatBytesCompact(t.downloadedBytes)} / ${formatBytesCompact(total)} (${(t.progress * 100).toStringAsFixed(0)}%)'
          : (t.downloadedBytes > 0
              ? 'Paused • ${formatBytesCompact(t.downloadedBytes)}'
              : 'Paused');
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          if (hasTotal) ...[
            const SizedBox(height: 5),
            ClipRRect(
              borderRadius: BorderRadius.circular(4),
              child: LinearProgressIndicator(
                value: t.progress,
                minHeight: 4,
                color: cs.outline,
              ),
            ),
          ],
          const SizedBox(height: 4),
          Text(text, maxLines: 1, overflow: TextOverflow.ellipsis, style: subStyle),
        ],
      );
    }

    if (t.status == MobileDownloadStatus.merging || t.status == MobileDownloadStatus.retrying) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          const SizedBox(height: 5),
          ClipRRect(
            borderRadius: BorderRadius.circular(4),
            child: const LinearProgressIndicator(minHeight: 4),
          ),
          const SizedBox(height: 4),
          Text(
            t.statusNote ?? (t.status == MobileDownloadStatus.merging ? 'Processing...' : 'Retrying...'),
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: subStyle,
          ),
        ],
      );
    }

    if (t.status == MobileDownloadStatus.failed) {
      return Text(
        t.errorMessage ?? 'Download failed',
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: subStyle?.copyWith(color: cs.error),
      );
    }

    if (t.status == MobileDownloadStatus.waitingForNetwork) {
      return Text(
        t.downloadedBytes > 0
            ? 'Waiting for network • ${formatBytesCompact(t.downloadedBytes)}'
            : 'Waiting for network...',
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: subStyle,
      );
    }

    if (t.status == MobileDownloadStatus.queued) {
      return Text(
        t.totalBytes != null ? 'Queued • ${formatBytesCompact(t.totalBytes!)}' : 'Queued',
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: subStyle,
      );
    }

    return Text('Cancelled', maxLines: 1, overflow: TextOverflow.ellipsis, style: subStyle);
  }

  Widget _buildContextMenu(BuildContext context) {
    final t = widget.task;
    final cs = Theme.of(context).colorScheme;
    final isCompleted = t.status == MobileDownloadStatus.completed;

    return PopupMenuButton<String>(
      icon: Icon(Icons.more_vert, size: 20, color: cs.onSurfaceVariant),
      padding: EdgeInsets.zero,
      constraints: const BoxConstraints(minWidth: 36, minHeight: 36),
      tooltip: 'More options',
      position: PopupMenuPosition.under,
      onSelected: (action) async {
        switch (action) {
          case 'open':
            final uri = t.openTargetUri;
            if (uri == null || uri.isEmpty) return;
            final ok = await AndroidBridge.openFile(uri, t.filename);
            if (!ok && context.mounted) {
              ScaffoldMessenger.of(context).showSnackBar(
                const SnackBar(content: Text('File could not be opened or was moved.')),
              );
            }
          case 'share':
            final uri = t.openTargetUri;
            if (uri == null || uri.isEmpty) return;
            final ok = await AndroidBridge.shareFile(uri, t.filename);
            if (!ok && context.mounted) {
              ScaffoldMessenger.of(context).showSnackBar(
                const SnackBar(content: Text('Unable to share this file.')),
              );
            }
          case 'copy':
            await Clipboard.setData(ClipboardData(text: t.sourceUrl));
            if (context.mounted) {
              ScaffoldMessenger.of(context).showSnackBar(
                const SnackBar(content: Text('Download link copied')),
              );
            }
          case 'details':
            _showDetailsDialog();
          case 'hide':
            await _handleHide();
          case 'delete':
            await _confirmAndDeleteFile();
          case 'pause':
            widget.engine.pause(t.id);
          case 'resume':
            widget.engine.resume(t.id);
          case 'retry':
            widget.engine.retry(t.id);
          case 'cancel':
            widget.engine.cancel(t.id);
          case 'remove':
            widget.engine.remove(t.id);
        }
      },
      itemBuilder: (_) {
        if (isCompleted) {
          return [
            if ((t.openTargetUri ?? '').isNotEmpty)
              const PopupMenuItem(
                value: 'open',
                child: _MenuRow(icon: Icons.open_in_new, label: 'Open file'),
              ),
            if ((t.openTargetUri ?? '').isNotEmpty)
              const PopupMenuItem(
                value: 'share',
                child: _MenuRow(icon: Icons.share_outlined, label: 'Share file'),
              ),
            const PopupMenuItem(
              value: 'copy',
              child: _MenuRow(icon: Icons.link, label: 'Copy download link'),
            ),
            const PopupMenuItem(
              value: 'details',
              child: _MenuRow(icon: Icons.info_outline, label: 'File details'),
            ),
            const PopupMenuItem(
              value: 'hide',
              child: _MenuRow(icon: Icons.visibility_off_outlined, label: 'Hide from downloads'),
            ),
            PopupMenuItem(
              value: 'delete',
              child: _MenuRow(
                icon: Icons.delete_outline,
                label: 'Delete file',
                color: cs.error,
              ),
            ),
          ];
        }

        return [
          if (t.status == MobileDownloadStatus.downloading ||
              t.status == MobileDownloadStatus.queued ||
              t.status == MobileDownloadStatus.waitingForNetwork)
            const PopupMenuItem(
              value: 'pause',
              child: _MenuRow(icon: Icons.pause, label: 'Pause'),
            ),
          if (t.status == MobileDownloadStatus.paused ||
              t.status == MobileDownloadStatus.waitingForNetwork)
            const PopupMenuItem(
              value: 'resume',
              child: _MenuRow(icon: Icons.play_arrow, label: 'Resume'),
            ),
          if (t.status == MobileDownloadStatus.failed)
            const PopupMenuItem(
              value: 'retry',
              child: _MenuRow(icon: Icons.refresh, label: 'Retry'),
            ),
          if (t.status != MobileDownloadStatus.cancelled)
            const PopupMenuItem(
              value: 'cancel',
              child: _MenuRow(icon: Icons.cancel_outlined, label: 'Cancel download'),
            ),
          const PopupMenuItem(
            value: 'copy',
            child: _MenuRow(icon: Icons.link, label: 'Copy download link'),
          ),
          const PopupMenuItem(
            value: 'details',
            child: _MenuRow(icon: Icons.info_outline, label: 'Download details'),
          ),
          if (t.status == MobileDownloadStatus.failed ||
              t.status == MobileDownloadStatus.cancelled)
            const PopupMenuItem(
              value: 'remove',
              child: _MenuRow(icon: Icons.visibility_off_outlined, label: 'Remove from list'),
            ),
        ];
      },
    );
  }

  Widget _buildSwipeBg({
    required Color color,
    required Alignment alignment,
    required IconData icon,
    required String label,
  }) {
    return Container(
      decoration: BoxDecoration(
        color: color,
        borderRadius: BorderRadius.circular(14),
      ),
      alignment: alignment,
      padding: const EdgeInsets.symmetric(horizontal: 20),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: alignment == Alignment.centerLeft
            ? [
                Icon(icon, color: Colors.white, size: 22),
                const SizedBox(width: 8),
                Text(
                  label,
                  style: const TextStyle(
                    color: Colors.white,
                    fontWeight: FontWeight.w600,
                    fontSize: 14,
                  ),
                ),
              ]
            : [
                Text(
                  label,
                  style: const TextStyle(
                    color: Colors.white,
                    fontWeight: FontWeight.w600,
                    fontSize: 14,
                  ),
                ),
                const SizedBox(width: 8),
                Icon(icon, color: Colors.white, size: 22),
              ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final t = widget.task;
    final s = widget.engine.settings;
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final reduceMotion = _reduceMotion(context);
    final animDur = reduceMotion ? Duration.zero : const Duration(milliseconds: 220);

    final titleStyle = Theme.of(context).textTheme.bodyMedium?.copyWith(
          fontWeight: FontWeight.w600,
          fontSize: 14,
        ) ??
        const TextStyle(fontWeight: FontWeight.w600, fontSize: 14);

    final bgColor = s.glassEffect
        ? (isDark
            ? Colors.white.withValues(alpha: 0.11)
            : const Color(0xFFDCE6F7).withValues(alpha: 0.72))
        : cs.surfaceContainerLow;
    final borderColor = s.glassEffect
        ? (isDark
            ? Colors.white.withValues(alpha: 0.22)
            : const Color(0xFF94A3B8).withValues(alpha: 0.36))
        : cs.outlineVariant.withValues(alpha: 0.35);

    Widget tile = Material(
      color: bgColor,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(color: borderColor, width: 0.9),
      ),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () async {
          if (t.status == MobileDownloadStatus.completed && (t.openTargetUri ?? '').isNotEmpty) {
            final ok = await AndroidBridge.openFile(t.openTargetUri!, t.filename);
            if (!ok && context.mounted) {
              ScaffoldMessenger.of(context).showSnackBar(
                const SnackBar(content: Text('File could not be opened or was deleted.')),
              );
            }
          } else {
            _showDetailsDialog();
          }
        },
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              _buildThumbnail(context, reduceMotion),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    LayoutBuilder(
                      builder: (_, constraints) => Text(
                        truncateMiddlePreservingExt(
                          t.filename,
                          maxWidth: constraints.maxWidth,
                          style: titleStyle,
                        ),
                        maxLines: 1,
                        softWrap: false,
                        overflow: TextOverflow.ellipsis,
                        style: titleStyle,
                      ),
                    ),
                    const SizedBox(height: 3),
                    if (reduceMotion)
                      _buildSubtitle(context, reduceMotion)
                    else
                      AnimatedSize(
                        duration: animDur,
                        curve: Curves.easeOutCubic,
                        alignment: Alignment.topLeft,
                        child: _buildSubtitle(context, reduceMotion),
                      ),
                  ],
                ),
              ),
              const SizedBox(width: 4),
              _buildContextMenu(context),
            ],
          ),
        ),
      ),
    );

    if (t.status == MobileDownloadStatus.completed) {
      tile = Dismissible(
        key: ValueKey('dismiss_${t.id}'),
        direction: DismissDirection.horizontal,
        dismissThresholds: const {
          DismissDirection.startToEnd: 0.36,
          DismissDirection.endToStart: 0.36,
        },
        movementDuration: reduceMotion ? Duration.zero : const Duration(milliseconds: 220),
        resizeDuration: reduceMotion ? null : const Duration(milliseconds: 220),
        background: _buildSwipeBg(
          color: const Color(0xFF1E8E3E),
          alignment: Alignment.centerLeft,
          icon: Icons.visibility_off_outlined,
          label: 'Hide',
        ),
        secondaryBackground: _buildSwipeBg(
          color: const Color(0xFFD93025),
          alignment: Alignment.centerRight,
          icon: Icons.delete_outline,
          label: 'Delete',
        ),
        onUpdate: (details) {
          if (details.reached && !_thresholdHapticSent) {
            _thresholdHapticSent = true;
            unawaited(HapticFeedback.lightImpact());
          } else if (!details.reached && _thresholdHapticSent) {
            _thresholdHapticSent = false;
          }
        },
        confirmDismiss: (direction) async {
          _thresholdHapticSent = false;
          if (direction == DismissDirection.startToEnd) {
            return true;
          }
          return await _confirmAndDeleteFile(notifyImmediately: false);
        },
        onDismissed: (direction) {
          if (direction == DismissDirection.startToEnd) {
            unawaited(_handleHide());
          } else if (direction == DismissDirection.endToStart) {
            widget.engine.finalizeTaskRemoval(t.id);
          }
          widget.onListChanged?.call();
        },
        child: tile,
      );
    }

    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: RepaintBoundary(
        child: AnimatedOpacity(
          opacity: _entryOpacity,
          duration: reduceMotion ? Duration.zero : const Duration(milliseconds: 180),
          curve: Curves.easeOut,
          child: tile,
        ),
      ),
    );
  }
}

class _MenuRow extends StatelessWidget {
  final IconData icon;
  final String label;
  final Color? color;

  const _MenuRow({required this.icon, required this.label, this.color});

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        Icon(icon, size: 18, color: color),
        const SizedBox(width: 10),
        Text(label, style: color != null ? TextStyle(color: color) : null),
      ],
    );
  }
}
