import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'models/media_models.dart';
import 'services/android_bridge.dart';
import 'services/mobile_download_engine.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const UniversalDownloaderMobileApp());
}

class UniversalDownloaderMobileApp extends StatefulWidget {
  const UniversalDownloaderMobileApp({super.key});

  @override
  State<UniversalDownloaderMobileApp> createState() => _UniversalDownloaderMobileAppState();
}

class _UniversalDownloaderMobileAppState extends State<UniversalDownloaderMobileApp> {
  final MobileDownloadEngine _engine = MobileDownloadEngine();
  ThemeMode _themeMode = ThemeMode.system;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Universal Downloader',
      debugShowCheckedModeBanner: false,
      themeMode: _themeMode,
      theme: ThemeData(
        colorSchemeSeed: const Color(0xFF155EEF),
        brightness: Brightness.light,
        useMaterial3: true,
      ),
      darkTheme: ThemeData(
        colorSchemeSeed: const Color(0xFF528BFF),
        brightness: Brightness.dark,
        useMaterial3: true,
      ),
      home: MainShell(
        engine: _engine,
        themeMode: _themeMode,
        onThemeChanged: (m) => setState(() => _themeMode = m),
      ),
    );
  }
}

class MainShell extends StatefulWidget {
  final MobileDownloadEngine engine;
  final ThemeMode themeMode;
  final ValueChanged<ThemeMode> onThemeChanged;

  const MainShell({
    super.key,
    required this.engine,
    required this.themeMode,
    required this.onThemeChanged,
  });

  @override
  State<MainShell> createState() => _MainShellState();
}

class _MainShellState extends State<MainShell> {
  int _tabIndex = 0;
  final TextEditingController _urlController = TextEditingController();
  StreamSubscription<String>? _shareSub;
  StreamSubscription<void>? _engineSub;

  bool _analyzing = false;
  String? _errorText;
  MobileAnalysisResult? _analysisResult;
  String _selectedCategory = 'video_audio';
  MobileFormatOption? _selectedFormat;

  @override
  void initState() {
    super.initState();
    _urlController.addListener(() => setState(() {}));
    _engineSub = widget.engine.onChanged.listen((_) {
      if (mounted) setState(() {});
    });
    _initShareReceiver();
  }

  Future<void> _initShareReceiver() async {
    _shareSub = AndroidBridge.sharedUrlStream().listen(_handleSharedUrl);
    try {
      final initial = await AndroidBridge.getInitialSharedUrl();
      if (initial != null && initial.isNotEmpty) {
        _handleSharedUrl(initial);
      }
    } catch (_) {}
  }

  void _handleSharedUrl(String url) {
    if (!mounted) return;
    setState(() {
      _tabIndex = 0;
      _urlController.text = url;
      _errorText = null;
    });
    _analyzeUrl(url);
  }

  @override
  void dispose() {
    _shareSub?.cancel();
    _engineSub?.cancel();
    _urlController.dispose();
    super.dispose();
  }

  Future<void> _onDynamicAction() async {
    if (_analyzing) return;
    final text = _urlController.text.trim();
    if (text.isEmpty) {
      final clip = await Clipboard.getData(Clipboard.kTextPlain);
      final clipText = (clip?.text ?? '').trim();
      if (!MobileDownloadEngine.isValidHttpUrl(clipText)) {
        setState(() => _errorText = 'Clipboard does not contain a valid HTTP/HTTPS link.');
        return;
      }
      _urlController.text = clipText;
      await _analyzeUrl(clipText);
    } else {
      await _analyzeUrl(text);
    }
  }

  Future<void> _analyzeUrl(String url) async {
    if (!MobileDownloadEngine.isValidHttpUrl(url)) {
      setState(() => _errorText = 'Please enter a valid HTTP or HTTPS URL.');
      return;
    }
    setState(() {
      _analyzing = true;
      _errorText = null;
      _analysisResult = null;
      _selectedFormat = null;
    });
    try {
      final res = await widget.engine.analyzeUrl(url);
      if (!mounted) return;
      final defaultCat = _pickDefaultCategory(res.formats);
      final filtered = _formatsForCategory(res.formats, defaultCat);
      setState(() {
        _analyzing = false;
        _analysisResult = res;
        _selectedCategory = defaultCat;
        _selectedFormat = filtered.isNotEmpty
            ? filtered.first
            : (res.formats.isNotEmpty ? res.formats.first : null);
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _analyzing = false;
        _errorText = e.toString().replaceFirst('Exception: ', '');
      });
    }
  }

  static String _pickDefaultCategory(List<MobileFormatOption> formats) {
    if (formats.any((f) => f.category == 'video_audio')) return 'video_audio';
    if (formats.any((f) => f.category == 'audio')) return 'audio';
    if (formats.any((f) => f.category == 'video_only')) return 'video_only';
    return 'original';
  }

  static List<MobileFormatOption> _formatsForCategory(
    List<MobileFormatOption> formats,
    String category,
  ) {
    if (category == 'original') return formats;
    return formats.where((f) => f.category == category).toList();
  }

  Future<void> _startSingleDownload(MobileAnalysisResult res, MobileFormatOption fmt) async {
    final safeTitle = MobileDownloadEngine.sanitizeFilename(res.title);
    final suffix = fmt.category == 'video_only' ? ' (No Audio)' : '';
    final filename = safeTitle.toLowerCase().endsWith('.${fmt.ext.toLowerCase()}')
        ? safeTitle
        : '$safeTitle$suffix.${fmt.ext}';

    final contentType = fmt.category == 'audio' ? 'audio' : res.contentType;
    await widget.engine.enqueue(
      sourceUrl: res.originalUrl,
      downloadUrl: fmt.mediaUrl,
      audioDownloadUrl: fmt.audioMediaUrl,
      muxFormat: fmt.muxFormat,
      httpHeaders: fmt.httpHeaders,
      audioHttpHeaders: fmt.audioHttpHeaders,
      filename: filename,
      contentType: contentType,
      platform: res.platform,
      thumbnailUrl: res.thumbnailUrl,
      totalBytes: fmt.filesizeBytes,
    );
    if (!mounted) return;
    setState(() {
      _analysisResult = null;
      _tabIndex = 1;
    });
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text('Started downloading $filename')),
    );
  }

  Future<void> _startCollectionDownload(MobileAnalysisResult res) async {
    final selected = res.items.where((i) => i.selected && i.isAvailable && i.url.isNotEmpty).toList();
    if (selected.isEmpty) return;

    if (res.contentType == 'gallery') {
      for (final item in selected) {
        final ext = item.ext ?? 'jpg';
        final name = '${MobileDownloadEngine.sanitizeFilename(item.title)}.$ext';
        await widget.engine.enqueue(
          sourceUrl: item.url,
          downloadUrl: item.url,
          filename: name,
          contentType: 'image',
          platform: res.platform,
          thumbnailUrl: item.thumbnailUrl,
        );
      }
    } else {
      for (final item in selected) {
        try {
          final itemRes = await widget.engine.analyzeUrl(item.url);
          final preferred = _formatsForCategory(itemRes.formats, 'video_audio');
          final fmt = preferred.isNotEmpty
              ? preferred.first
              : (itemRes.formats.isNotEmpty ? itemRes.formats.first : null);
          if (fmt != null) {
            final name = '${MobileDownloadEngine.sanitizeFilename(itemRes.title)}.${fmt.ext}';
            await widget.engine.enqueue(
              sourceUrl: item.url,
              downloadUrl: fmt.mediaUrl,
              audioDownloadUrl: fmt.audioMediaUrl,
              muxFormat: fmt.muxFormat,
              httpHeaders: fmt.httpHeaders,
              audioHttpHeaders: fmt.audioHttpHeaders,
              filename: name,
              contentType: itemRes.contentType,
              platform: itemRes.platform,
              thumbnailUrl: itemRes.thumbnailUrl,
              totalBytes: fmt.filesizeBytes,
            );
          }
        } catch (_) {}
      }
    }

    if (!mounted) return;
    setState(() {
      _analysisResult = null;
      _tabIndex = 1;
    });
  }

  @override
  Widget build(BuildContext context) {
    final activeCount = widget.engine.tasks
        .where((t) =>
            t.status == MobileDownloadStatus.downloading ||
            t.status == MobileDownloadStatus.queued ||
            t.status == MobileDownloadStatus.merging)
        .length;

    return Scaffold(
      appBar: AppBar(
        title: const Text('Universal Downloader'),
        actions: [
          if (_analysisResult != null && _tabIndex == 0)
            IconButton(
              icon: const Icon(Icons.close),
              tooltip: 'Clear preview',
              onPressed: () => setState(() => _analysisResult = null),
            ),
        ],
      ),
      body: IndexedStack(
        index: _tabIndex,
        children: [
          _buildHomeTab(),
          _buildDownloadsTab(),
          _buildSettingsTab(),
        ],
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tabIndex,
        onDestinationSelected: (i) => setState(() => _tabIndex = i),
        destinations: [
          const NavigationDestination(icon: Icon(Icons.home_outlined), label: 'Home'),
          NavigationDestination(
            icon: Badge(
              isLabelVisible: activeCount > 0,
              label: Text('$activeCount'),
              child: const Icon(Icons.download_outlined),
            ),
            label: 'Downloads',
          ),
          const NavigationDestination(icon: Icon(Icons.settings_outlined), label: 'Settings'),
        ],
      ),
    );
  }

  Widget _buildHomeTab() {
    if (_analysisResult != null) {
      return _buildPreviewView(_analysisResult!);
    }

    final hasText = _urlController.text.trim().isNotEmpty;
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(24),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 520),
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              const Icon(Icons.cloud_download_rounded, size: 56),
              const SizedBox(height: 12),
              Text(
                'Universal Downloader',
                style: Theme.of(context).textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.bold),
              ),
              const SizedBox(height: 6),
              Text(
                'Paste a link or tap Share in any Android app to send it here.',
                textAlign: TextAlign.center,
                style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                      color: Theme.of(context).colorScheme.onSurfaceVariant,
                    ),
              ),
              const SizedBox(height: 24),
              TextField(
                controller: _urlController,
                enabled: !_analyzing,
                keyboardType: TextInputType.url,
                textInputAction: TextInputAction.search,
                onSubmitted: (_) => _onDynamicAction(),
                decoration: InputDecoration(
                  hintText: 'Paste any media or file link here...',
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(14)),
                  suffixIcon: hasText
                      ? IconButton(
                          icon: const Icon(Icons.clear),
                          onPressed: () => _urlController.clear(),
                        )
                      : null,
                ),
              ),
              const SizedBox(height: 14),
              SizedBox(
                width: double.infinity,
                height: 48,
                child: FilledButton.icon(
                  onPressed: _analyzing ? null : _onDynamicAction,
                  icon: Icon(hasText ? Icons.search : Icons.content_paste),
                  label: Text(hasText ? 'Search' : 'Paste from Clipboard'),
                ),
              ),
              if (_analyzing) ...[
                const SizedBox(height: 20),
                const LinearProgressIndicator(),
                const SizedBox(height: 8),
                Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    const Text('Analyzing link...'),
                    const SizedBox(width: 12),
                    TextButton(
                      onPressed: () => setState(() => _analyzing = false),
                      child: const Text('Cancel'),
                    ),
                  ],
                ),
              ],
              if (_errorText != null) ...[
                const SizedBox(height: 14),
                Text(
                  _errorText!,
                  textAlign: TextAlign.center,
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildPreviewView(MobileAnalysisResult res) {
    if (res.isCollection) {
      final selectedCount = res.items.where((i) => i.selected && i.isAvailable).length;
      return Column(
        children: [
          ListTile(
            leading: res.thumbnailUrl != null
                ? Image.network(res.thumbnailUrl!, width: 56, height: 56, fit: BoxFit.cover)
                : const Icon(Icons.playlist_play, size: 40),
            title: Text(res.title, maxLines: 2, overflow: TextOverflow.ellipsis),
            subtitle: Text('${res.platform} • ${res.items.length} items'),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            child: Row(
              children: [
                TextButton(
                  onPressed: () => setState(() {
                    for (final i in res.items) {
                      if (i.isAvailable) i.selected = true;
                    }
                  }),
                  child: const Text('Select All'),
                ),
                TextButton(
                  onPressed: () => setState(() {
                    for (final i in res.items) {
                      i.selected = false;
                    }
                  }),
                  child: const Text('Deselect All'),
                ),
              ],
            ),
          ),
          Expanded(
            child: ListView.builder(
              itemCount: res.items.length,
              itemBuilder: (context, idx) {
                final item = res.items[idx];
                return CheckboxListTile(
                  value: item.isAvailable && item.selected,
                  onChanged: item.isAvailable
                      ? (v) => setState(() => item.selected = v ?? false)
                      : null,
                  title: Text('#${item.index} ${item.title}', maxLines: 1, overflow: TextOverflow.ellipsis),
                  subtitle: item.isAvailable
                      ? null
                      : Text(item.unavailableReason ?? 'Unavailable'),
                );
              },
            ),
          ),
          Padding(
            padding: const EdgeInsets.all(16),
            child: SizedBox(
              width: double.infinity,
              height: 48,
              child: FilledButton(
                onPressed: selectedCount > 0 ? () => _startCollectionDownload(res) : null,
                child: Text('Download Selected ($selectedCount)'),
              ),
            ),
          ),
        ],
      );
    }

    final availableCats = <(String, String)>[];
    if (res.formats.any((f) => f.category == 'video_audio')) {
      availableCats.add(('video_audio', 'Video + Audio'));
    }
    if (res.formats.any((f) => f.category == 'audio')) {
      availableCats.add(('audio', 'Audio Only'));
    }
    if (res.formats.any((f) => f.category == 'video_only')) {
      availableCats.add(('video_only', 'Video Only'));
    }

    final activeFormats = availableCats.isNotEmpty
        ? _formatsForCategory(res.formats, _selectedCategory)
        : res.formats;
    final fmt = activeFormats.contains(_selectedFormat)
        ? _selectedFormat
        : (activeFormats.isNotEmpty ? activeFormats.first : null);

    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        if (res.thumbnailUrl != null)
          ClipRRect(
            borderRadius: BorderRadius.circular(12),
            child: Image.network(
              res.thumbnailUrl!,
              height: 190,
              fit: BoxFit.cover,
              errorBuilder: (_, _, _) => const SizedBox.shrink(),
            ),
          ),
        const SizedBox(height: 14),
        Text(res.platform.toUpperCase(), style: Theme.of(context).textTheme.labelMedium),
        const SizedBox(height: 4),
        Text(
          res.title,
          style: Theme.of(context).textTheme.titleLarge?.copyWith(fontWeight: FontWeight.bold),
        ),
        if (res.uploader != null) ...[
          const SizedBox(height: 4),
          Text('Creator: ${res.uploader}'),
        ],
        const SizedBox(height: 16),
        if (availableCats.length > 1) ...[
          const Text('Download Type', style: TextStyle(fontWeight: FontWeight.w600)),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: availableCats.map((entry) {
              final key = entry.$1;
              final label = entry.$2;
              final count = _formatsForCategory(res.formats, key).length;
              return ChoiceChip(
                label: Text('$label ($count)'),
                selected: _selectedCategory == key,
                onSelected: (_) {
                  final list = _formatsForCategory(res.formats, key);
                  setState(() {
                    _selectedCategory = key;
                    _selectedFormat = list.isNotEmpty ? list.first : null;
                  });
                },
              );
            }).toList(),
          ),
          const SizedBox(height: 16),
        ],
        if (activeFormats.isNotEmpty) ...[
          const Text('Available Qualities & Formats', style: TextStyle(fontWeight: FontWeight.w600)),
          const SizedBox(height: 8),
          DropdownButtonFormField<MobileFormatOption>(
            key: ValueKey('fmt_${_selectedCategory}_${activeFormats.length}'),
            initialValue: fmt,
            isExpanded: true,
            decoration: const InputDecoration(border: OutlineInputBorder()),
            items: activeFormats
                .map((f) => DropdownMenuItem(
                      value: f,
                      child: Text(
                        f.filesizeBytes != null
                            ? '${f.qualityLabel} • ${f.filesizeIsEstimate ? "~" : ""}${_formatBytes(f.filesizeBytes!)}'
                            : f.qualityLabel,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ))
                .toList(),
            onChanged: (val) => setState(() => _selectedFormat = val),
          ),
          if (fmt?.audioMediaUrl != null) ...[
            const SizedBox(height: 8),
            Text(
              'Video and audio tracks will be downloaded and merged cleanly into ${fmt!.ext.toUpperCase()} on your device.',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
        ],
        const SizedBox(height: 22),
        SizedBox(
          height: 48,
          child: FilledButton.icon(
            onPressed: fmt != null ? () => _startSingleDownload(res, fmt) : null,
            icon: const Icon(Icons.download),
            label: const Text('Download to Device'),
          ),
        ),
      ],
    );
  }

  Widget _buildDownloadsTab() {
    if (widget.engine.tasks.isEmpty) {
      return const Center(child: Text('No downloads yet. Share or paste a link to begin.'));
    }
    return ListView.builder(
      padding: const EdgeInsets.all(12),
      itemCount: widget.engine.tasks.length,
      itemBuilder: (context, idx) {
        final t = widget.engine.tasks[idx];
        return Card(
          margin: const EdgeInsets.only(bottom: 10),
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(t.filename, style: const TextStyle(fontWeight: FontWeight.bold)),
                const SizedBox(height: 4),
                Text(
                  '${t.status.name.toUpperCase()} • ${t.statusNote ?? t.platform}',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
                const SizedBox(height: 8),
                LinearProgressIndicator(value: t.totalBytes != null ? t.progress : null),
                const SizedBox(height: 6),
                Row(
                  children: [
                    Text(
                      t.totalBytes != null
                          ? '${_formatBytes(t.downloadedBytes)} / ${_formatBytes(t.totalBytes!)}'
                          : _formatBytes(t.downloadedBytes),
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                    const Spacer(),
                    if (t.status == MobileDownloadStatus.downloading)
                      IconButton(
                        icon: const Icon(Icons.pause),
                        onPressed: () => widget.engine.pause(t.id),
                      ),
                    if (t.status == MobileDownloadStatus.paused)
                      IconButton(
                        icon: const Icon(Icons.play_arrow),
                        onPressed: () => widget.engine.resume(t.id),
                      ),
                    if (t.status == MobileDownloadStatus.failed)
                      IconButton(
                        icon: const Icon(Icons.refresh),
                        onPressed: () => widget.engine.retry(t.id),
                      ),
                    if (t.status != MobileDownloadStatus.completed &&
                        t.status != MobileDownloadStatus.cancelled)
                      IconButton(
                        icon: const Icon(Icons.cancel_outlined),
                        onPressed: () => widget.engine.cancel(t.id),
                      ),
                    if (t.status == MobileDownloadStatus.completed ||
                        t.status == MobileDownloadStatus.cancelled ||
                        t.status == MobileDownloadStatus.failed)
                      IconButton(
                        icon: const Icon(Icons.delete_outline),
                        onPressed: () => widget.engine.remove(t.id),
                      ),
                  ],
                ),
                if (t.errorMessage != null)
                  Text(
                    t.errorMessage!,
                    style: TextStyle(color: Theme.of(context).colorScheme.error, fontSize: 12),
                  ),
              ],
            ),
          ),
        );
      },
    );
  }

  Widget _buildSettingsTab() {
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        ListTile(
          title: const Text('Theme'),
          trailing: DropdownButton<ThemeMode>(
            value: widget.themeMode,
            onChanged: (m) {
              if (m != null) widget.onThemeChanged(m);
            },
            items: const [
              DropdownMenuItem(value: ThemeMode.system, child: Text('System')),
              DropdownMenuItem(value: ThemeMode.light, child: Text('Light')),
              DropdownMenuItem(value: ThemeMode.dark, child: Text('Dark')),
            ],
          ),
        ),
        ListTile(
          title: const Text('Concurrent Chunks per Download'),
          trailing: DropdownButton<int>(
            value: widget.engine.chunksPerDownload,
            onChanged: (c) {
              if (c != null) setState(() => widget.engine.chunksPerDownload = c);
            },
            items: const [1, 2, 4, 8]
                .map((c) => DropdownMenuItem(value: c, child: Text('$c chunks')))
                .toList(),
          ),
        ),
        ListTile(
          title: const Text('Max Simultaneous Downloads'),
          trailing: DropdownButton<int>(
            value: widget.engine.maxConcurrentDownloads,
            onChanged: (n) {
              if (n != null) setState(() => widget.engine.maxConcurrentDownloads = n);
            },
            items: const [1, 2, 3, 4]
                .map((n) => DropdownMenuItem(value: n, child: Text('$n tasks')))
                .toList(),
          ),
        ),
        const Divider(),
        const ListTile(
          title: Text('Android Share Sheet Integration'),
          subtitle: Text(
            'Tap the Share icon in YouTube, Chrome, Instagram, TikTok, or any app and choose Universal Downloader to analyze and download directly.',
          ),
        ),
      ],
    );
  }

  static String _formatBytes(int bytes) {
    if (bytes < 1024) return '$bytes B';
    if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
    if (bytes < 1024 * 1024 * 1024) return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
    return '${(bytes / (1024 * 1024 * 1024)).toStringAsFixed(2)} GB';
  }
}
