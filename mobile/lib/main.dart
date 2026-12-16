import 'dart:async';
import 'dart:io';
import 'dart:ui';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'models/media_models.dart';
import 'services/android_bridge.dart';
import 'services/mobile_download_engine.dart';
import 'widgets/download_list_item.dart';

class _GlassPanel extends StatelessWidget {
  final bool enabled;
  final Widget child;
  final double radius;
  final EdgeInsetsGeometry? padding;
  final bool isBar;

  const _GlassPanel({
    required this.enabled,
    required this.child,
    this.radius = 16,
    this.padding,
    this.isBar = false,
  });

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    if (!enabled) {
      if (isBar) return child;
      return Card(
        margin: EdgeInsets.zero,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(radius)),
        child: padding != null ? Padding(padding: padding!, child: child) : child,
      );
    }

    final Gradient fillGradient = LinearGradient(
      begin: Alignment.topLeft,
      end: Alignment.bottomRight,
      colors: isDark
          ? [
              Colors.white.withValues(alpha: isBar ? 0.14 : 0.13),
              Colors.white.withValues(alpha: isBar ? 0.08 : 0.06),
            ]
          : [
              const Color(0xFFDCE6F7).withValues(alpha: isBar ? 0.82 : 0.74),
              const Color(0xFFE9EFFA).withValues(alpha: isBar ? 0.68 : 0.58),
            ],
    );
    final borderColor = isDark
        ? Colors.white.withValues(alpha: 0.24)
        : const Color(0xFF94A3B8).withValues(alpha: 0.38);

    return ClipRRect(
      borderRadius: BorderRadius.circular(radius),
      child: BackdropFilter(
        filter: ImageFilter.blur(sigmaX: isDark ? 24 : 20, sigmaY: isDark ? 24 : 20),
        child: Container(
          padding: padding,
          decoration: BoxDecoration(
            gradient: fillGradient,
            borderRadius: BorderRadius.circular(radius),
            border: isBar
                ? Border(top: BorderSide(color: borderColor, width: 0.9))
                : Border.all(color: borderColor, width: 1),
          ),
          child: child,
        ),
      ),
    );
  }
}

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

  @override
  void initState() {
    super.initState();
    unawaited(_engine.initialize());
  }

  @override
  Widget build(BuildContext context) {
    return StreamBuilder<void>(
      stream: _engine.onChanged,
      builder: (context, _) {
        return MaterialApp(
          title: 'Universal Downloader',
          debugShowCheckedModeBanner: false,
          themeMode: _engine.settings.themeMode,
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
          home: MainShell(engine: _engine),
        );
      },
    );
  }
}

class MainShell extends StatefulWidget {
  final MobileDownloadEngine engine;

  const MainShell({super.key, required this.engine});

  @override
  State<MainShell> createState() => _MainShellState();
}

class _MainShellState extends State<MainShell> with WidgetsBindingObserver {
  int _tabIndex = 0;
  final TextEditingController _urlController = TextEditingController();
  final TextEditingController _searchController = TextEditingController();
  StreamSubscription<String>? _shareSub;
  StreamSubscription<void>? _engineSub;

  bool _analyzing = false;
  bool _showErrorDetails = false;
  String? _errorText;
  String? _errorDetails;

  MobileAnalysisResult? _analysisResult;
  String _selectedCategory = 'video_audio';
  MobileFormatOption? _selectedFormat;
  bool _dlThumbnail = false;
  bool _dlSubtitles = false;
  bool _dlAutoCaptions = false;
  String? _overrideTreeUri;
  String? _overrideFolderLabel;

  // Playlist global choices
  String _playlistGlobalCat = 'video_audio';
  String _playlistGlobalQual = 'best';

  // Download Manager filters & sorting
  String _filterKey = 'ALL';
  String _sortKey = 'queue';

  // Settings tab state
  int _settingsSubTab = 0;
  bool _checkingUpdates = false;
  String? _updateStatusError;
  Map<String, dynamic> _diagnostics = {};
  late TextEditingController _proxyController;
  late TextEditingController _templateController;
  late TextEditingController _speedLimitController;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _proxyController = TextEditingController(text: widget.engine.settings.proxyUrl);
    _templateController = TextEditingController(text: widget.engine.settings.filenameTemplate);
    _speedLimitController =
        TextEditingController(text: widget.engine.settings.speedLimitKbps.toString());

    _urlController.addListener(() => setState(() {}));
    _searchController.addListener(() => setState(() {}));
    _engineSub = widget.engine.onChanged.listen((_) {
      if (mounted) {
        _syncSettingsControllers();
        setState(() {});
      }
    });
    _initShareReceiver();
    unawaited(_refreshDiagnostics());
  }

  void _syncSettingsControllers() {
    final s = widget.engine.settings;
    if (_proxyController.text != s.proxyUrl) _proxyController.text = s.proxyUrl;
    if (_templateController.text != s.filenameTemplate) {
      _templateController.text = s.filenameTemplate;
    }
    final spdStr = s.speedLimitKbps.toString();
    if (_speedLimitController.text != spdStr) _speedLimitController.text = spdStr;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && widget.engine.settings.clipboardMonitoring) {
      unawaited(_checkClipboardOnResume());
    }
  }

  Future<void> _checkClipboardOnResume() async {
    if (_analyzing) return;
    final clip = await Clipboard.getData(Clipboard.kTextPlain);
    final text = (clip?.text ?? '').trim();
    if (MobileDownloadEngine.isValidHttpUrl(text) && text != _urlController.text.trim()) {
      setState(() => _urlController.text = text);
    }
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
      _errorDetails = null;
    });
    unawaited(_analyzeUrl(url));
  }

  Future<void> _refreshDiagnostics() async {
    try {
      final diag = await AndroidBridge.getDiagnostics();
      if (mounted) setState(() => _diagnostics = diag);
    } catch (_) {}
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _shareSub?.cancel();
    _engineSub?.cancel();
    _urlController.dispose();
    _searchController.dispose();
    _proxyController.dispose();
    _templateController.dispose();
    _speedLimitController.dispose();
    super.dispose();
  }

  Future<void> _onDynamicAction() async {
    if (_analyzing) return;
    final text = _urlController.text.trim();
    if (text.isEmpty) {
      final clip = await Clipboard.getData(Clipboard.kTextPlain);
      final clipText = (clip?.text ?? '').trim();
      if (!MobileDownloadEngine.isValidHttpUrl(clipText)) {
        setState(() {
          _errorText = 'Clipboard does not contain a valid HTTP or HTTPS link.';
          _errorDetails = null;
        });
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
      setState(() {
        _errorText = 'Please enter a valid HTTP or HTTPS URL.';
        _errorDetails = null;
      });
      return;
    }
    setState(() {
      _analyzing = true;
      _errorText = null;
      _errorDetails = null;
      _showErrorDetails = false;
      _analysisResult = null;
      _selectedFormat = null;
      _dlThumbnail = false;
      _dlSubtitles = false;
      _dlAutoCaptions = false;
      _overrideTreeUri = null;
      _overrideFolderLabel = null;
    });
    try {
      final res = await widget.engine.analyzeUrl(url);
      if (!mounted) return;
      final defaultCat = _pickDefaultCategory(res.formats);
      final filtered = _formatsForCategory(res.formats, defaultCat);
      final preferredFmt = _pickDefaultFormat(filtered, defaultCat);
      setState(() {
        _analyzing = false;
        _analysisResult = res;
        _selectedCategory = defaultCat;
        _selectedFormat = preferredFmt;
        _playlistGlobalCat = res.contentType == 'audio_playlist'
            ? 'audio'
            : (res.contentType == 'mixed_carousel' ? 'auto' : 'video_audio');
        _playlistGlobalQual = widget.engine.settings.defaultVideoQuality;
      });
    } catch (e) {
      if (!mounted) return;
      final msg = e.toString().replaceFirst('Exception: ', '');
      setState(() {
        _analyzing = false;
        _errorText = msg;
        _errorDetails = e.toString();
      });
    }
  }

  static String _pickDefaultCategory(List<MobileFormatOption> formats) {
    if (formats.any((f) => f.category == 'video_audio')) return 'video_audio';
    if (formats.any((f) => f.category == 'audio')) return 'audio';
    if (formats.any((f) => f.category == 'video_only')) return 'video_only';
    return 'original';
  }

  MobileFormatOption? _pickDefaultFormat(List<MobileFormatOption> filtered, String cat) {
    if (filtered.isEmpty) return null;
    if (cat == 'video_audio' || cat == 'video_only') {
      final pref = widget.engine.settings.defaultVideoQuality;
      if (pref != 'best') {
        final targetH = int.tryParse(pref.replaceAll('p', ''));
        if (targetH != null) {
          for (final f in filtered) {
            final h = int.tryParse((f.resolution ?? '').replaceAll('p', ''));
            if (h != null && h <= targetH) return f;
          }
        }
      }
    }
    return filtered.first;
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
      customTreeUri: _overrideTreeUri,
      totalBytes: fmt.filesizeBytes,
    );

    if (_dlThumbnail && res.thumbnailUrl != null) {
      await widget.engine.enqueue(
        sourceUrl: res.thumbnailUrl!,
        downloadUrl: res.thumbnailUrl!,
        filename: '${safeTitle}_thumb.jpg',
        contentType: 'image',
        platform: res.platform,
      );
    }

    if (_dlSubtitles) {
      final manual = res.subtitles.where((s) => !s.isAuto).take(1);
      for (final sub in manual) {
        await widget.engine.enqueue(
          sourceUrl: sub.url,
          downloadUrl: sub.url,
          filename: '$safeTitle.${sub.language}.${sub.ext}',
          contentType: 'document',
          platform: res.platform,
        );
      }
    }

    if (_dlAutoCaptions) {
      final auto = res.subtitles.where((s) => s.isAuto).take(1);
      for (final sub in auto) {
        await widget.engine.enqueue(
          sourceUrl: sub.url,
          downloadUrl: sub.url,
          filename: '$safeTitle.${sub.language}.auto.${sub.ext}',
          contentType: 'document',
          platform: res.platform,
        );
      }
    }

    if (!mounted) return;
    setState(() {
      _analysisResult = null;
      _tabIndex = 1;
    });
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text('Added $filename to download queue')),
    );
  }

  Future<void> _startCollectionDownload(MobileAnalysisResult res) async {
    final selected = res.items.where((i) => i.selected && i.isAvailable && i.url.isNotEmpty).toList();
    if (selected.isEmpty) return;

    if (res.contentType == 'gallery' || res.contentType == 'files') {
      for (final item in selected) {
        final ext = item.ext ?? (res.contentType == 'gallery' ? 'jpg' : 'bin');
        final name = MobileDownloadEngine.sanitizeFilename(item.title).toLowerCase().endsWith('.$ext')
            ? MobileDownloadEngine.sanitizeFilename(item.title)
            : '${MobileDownloadEngine.sanitizeFilename(item.title)}.$ext';
        await widget.engine.enqueue(
          sourceUrl: item.url,
          downloadUrl: item.url,
          httpHeaders: item.httpHeaders,
          filename: name,
          contentType: item.mediaType,
          platform: res.platform,
          thumbnailUrl: item.thumbnailUrl,
          playlistTitle: res.title,
          customTreeUri: _overrideTreeUri,
        );
      }
    } else {
      for (final item in selected) {
        try {
          if (item.mediaType == 'image' ||
              item.mediaType == 'gif' ||
              item.mediaType == 'document' ||
              item.mediaType == 'archive' ||
              item.mediaType == 'other') {
            final ext = item.ext ?? 'jpg';
            final name =
                MobileDownloadEngine.sanitizeFilename(item.title).toLowerCase().endsWith('.$ext')
                    ? MobileDownloadEngine.sanitizeFilename(item.title)
                    : '${MobileDownloadEngine.sanitizeFilename(item.title)}.$ext';
            await widget.engine.enqueue(
              sourceUrl: item.url,
              downloadUrl: item.url,
              httpHeaders: item.httpHeaders,
              filename: name,
              contentType: item.mediaType,
              platform: res.platform,
              thumbnailUrl: item.thumbnailUrl,
              playlistTitle: res.title,
              customTreeUri: _overrideTreeUri,
            );
            continue;
          }
          final List<MobileFormatOption> availableFormats;
          final String itemTitle;
          final String itemContentType;
          final String itemPlatform;
          final String? itemThumb;
          if (item.formats.isNotEmpty) {
            availableFormats = item.formats;
            itemTitle = item.title;
            itemContentType = item.mediaType;
            itemPlatform = res.platform;
            itemThumb = item.thumbnailUrl;
          } else {
            final itemRes = await widget.engine.analyzeUrl(item.url);
            availableFormats = itemRes.formats;
            itemTitle = itemRes.title;
            itemContentType = itemRes.contentType;
            itemPlatform = itemRes.platform;
            itemThumb = itemRes.thumbnailUrl;
          }
          final cat = item.overrideCategory ?? _playlistGlobalCat;
          final effectiveCat = cat == 'auto' ? 'video_audio' : cat;
          final qual = item.overrideQuality ?? _playlistGlobalQual;
          var list = _formatsForCategory(availableFormats, effectiveCat);
          if (list.isEmpty) list = availableFormats;
          MobileFormatOption? chosen;
          if (qual != 'best') {
            final targetH = int.tryParse(qual.replaceAll('p', ''));
            if (targetH != null) {
              for (final f in list) {
                final h = int.tryParse((f.resolution ?? '').replaceAll('p', ''));
                if (h != null && h <= targetH) {
                  chosen = f;
                  break;
                }
              }
            }
          }
          chosen ??= list.isNotEmpty ? list.first : null;
          if (chosen != null) {
            final name = '${MobileDownloadEngine.sanitizeFilename(itemTitle)}.${chosen.ext}';
            await widget.engine.enqueue(
              sourceUrl: item.url,
              downloadUrl: chosen.mediaUrl,
              audioDownloadUrl: chosen.audioMediaUrl,
              muxFormat: chosen.muxFormat,
              httpHeaders: chosen.httpHeaders,
              audioHttpHeaders: chosen.audioHttpHeaders,
              filename: name,
              contentType: chosen.category == 'audio' ? 'audio' : itemContentType,
              platform: itemPlatform,
              thumbnailUrl: itemThumb,
              playlistTitle: res.title,
              customTreeUri: _overrideTreeUri,
              totalBytes: chosen.filesizeBytes,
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
            t.status == MobileDownloadStatus.retrying ||
            t.status == MobileDownloadStatus.waitingForNetwork ||
            t.status == MobileDownloadStatus.merging)
        .length;

    final s = widget.engine.settings;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final glass = s.glassEffect;
    final animDur =
        s.animationsEnabled ? const Duration(milliseconds: 240) : Duration.zero;
    final hasCustomBg =
        s.customBackgroundPath.isNotEmpty && File(s.customBackgroundPath).existsSync();
    final useBackdrop = glass || hasCustomBg;

    final Widget activeTab = _tabIndex == 0
        ? KeyedSubtree(key: const ValueKey('tab_0'), child: _buildHomeTab())
        : (_tabIndex == 1
            ? KeyedSubtree(key: const ValueKey('tab_1'), child: _buildDownloadsTab())
            : KeyedSubtree(key: const ValueKey('tab_2'), child: _buildSettingsTab()));

    final scaffold = Scaffold(
      backgroundColor: useBackdrop ? Colors.transparent : null,
      appBar: AppBar(
        backgroundColor: glass
            ? (isDark
                ? Colors.black.withValues(alpha: 0.25)
                : Colors.white.withValues(alpha: 0.45))
            : null,
        elevation: 0,
        flexibleSpace: glass
            ? ClipRect(
                child: BackdropFilter(
                  filter: ImageFilter.blur(sigmaX: 14, sigmaY: 14),
                  child: const SizedBox.expand(),
                ),
              )
            : null,
        title: const Text('Universal Downloader'),
        actions: [
          if (widget.engine.latestUpdateInfo?.hasUpdate == true)
            IconButton(
              icon: Badge(
                backgroundColor: Theme.of(context).colorScheme.primary,
                child: const Icon(Icons.system_update),
              ),
              tooltip: 'Update v${widget.engine.latestUpdateInfo!.latestVersion} available',
              onPressed: () => setState(() {
                _tabIndex = 2;
                _settingsSubTab = 0;
              }),
            ),
          if (_analysisResult != null && _tabIndex == 0)
            IconButton(
              icon: const Icon(Icons.close),
              tooltip: 'Clear preview',
              onPressed: () => setState(() => _analysisResult = null),
            ),
        ],
      ),
      body: AnimatedSwitcher(
        duration: animDur,
        switchInCurve: Curves.easeOutCubic,
        switchOutCurve: Curves.easeInCubic,
        transitionBuilder: (child, animation) {
          if (!s.animationsEnabled) return child;
          return FadeTransition(
            opacity: animation,
            child: SlideTransition(
              position: Tween<Offset>(
                begin: const Offset(0, 0.025),
                end: Offset.zero,
              ).animate(animation),
              child: child,
            ),
          );
        },
        child: activeTab,
      ),
      bottomNavigationBar: _GlassPanel(
        enabled: glass,
        radius: 0,
        isBar: true,
        child: NavigationBar(
          backgroundColor: glass ? Colors.transparent : null,
          elevation: glass ? 0 : null,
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
      ),
    );

    if (!useBackdrop) return scaffold;

    return Stack(
      children: [
        Positioned.fill(
          child: hasCustomBg
              ? Stack(
                  fit: StackFit.expand,
                  children: [
                    Image.file(
                      File(s.customBackgroundPath),
                      fit: BoxFit.cover,
                    ),
                    Container(
                      color: isDark
                          ? Colors.black.withValues(alpha: 0.46)
                          : Colors.white.withValues(alpha: 0.24),
                    ),
                  ],
                )
              : Container(
                  decoration: BoxDecoration(
                    gradient: LinearGradient(
                      begin: Alignment.topLeft,
                      end: Alignment.bottomRight,
                      colors: isDark
                          ? const [Color(0xFF0A101E), Color(0xFF121A30), Color(0xFF19152E)]
                          : const [Color(0xFFD6E2F7), Color(0xFFEAF0FB), Color(0xFFE3DDF6)],
                    ),
                  ),
                  child: Stack(
                    children: [
                      Positioned(
                        top: -90,
                        left: -70,
                        child: Container(
                          width: 280,
                          height: 280,
                          decoration: BoxDecoration(
                            shape: BoxShape.circle,
                            gradient: RadialGradient(
                              colors: [
                                const Color(0xFF3B82F6).withValues(alpha: isDark ? 0.28 : 0.22),
                                const Color(0xFF3B82F6).withValues(alpha: 0),
                              ],
                            ),
                          ),
                        ),
                      ),
                      Positioned(
                        bottom: -100,
                        right: -70,
                        child: Container(
                          width: 300,
                          height: 300,
                          decoration: BoxDecoration(
                            shape: BoxShape.circle,
                            gradient: RadialGradient(
                              colors: [
                                const Color(0xFF8B5CF6).withValues(alpha: isDark ? 0.26 : 0.18),
                                const Color(0xFF8B5CF6).withValues(alpha: 0),
                              ],
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
        ),
        scaffold,
      ],
    );
  }

  Widget _buildHomeTab() {
    final s = widget.engine.settings;
    final animDur =
        s.animationsEnabled ? const Duration(milliseconds: 220) : Duration.zero;
    final hasText = _urlController.text.trim().isNotEmpty;

    final Widget homeContent = _analysisResult != null
        ? KeyedSubtree(
            key: ValueKey('preview_${_analysisResult!.originalUrl}'),
            child: _buildPreviewView(_analysisResult!),
          )
        : KeyedSubtree(
            key: const ValueKey('home_landing'),
            child: Center(
              child: SingleChildScrollView(
                padding: const EdgeInsets.all(20),
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 520),
                  child: _GlassPanel(
                    enabled: s.glassEffect,
                    radius: 22,
                    padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 26),
                    child: Column(
                      mainAxisAlignment: MainAxisAlignment.center,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        const Icon(Icons.cloud_download_rounded, size: 56),
                        const SizedBox(height: 12),
                        Text(
                          'Universal Downloader',
                          style: Theme.of(context)
                              .textTheme
                              .headlineSmall
                              ?.copyWith(fontWeight: FontWeight.bold),
                        ),
                        const SizedBox(height: 6),
                        Text(
                          'Paste a link or tap Share in any Android app to analyze & download.',
                          textAlign: TextAlign.center,
                          style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                                color: Theme.of(context).colorScheme.onSurfaceVariant,
                              ),
                        ),
                        const SizedBox(height: 22),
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
                            icon: AnimatedSwitcher(
                              duration: animDur,
                              child: Icon(
                                hasText ? Icons.search : Icons.content_paste,
                                key: ValueKey('btn_icon_$hasText'),
                              ),
                            ),
                            label: AnimatedSwitcher(
                              duration: animDur,
                              child: Text(
                                hasText ? 'Search' : 'Paste from Clipboard',
                                key: ValueKey('btn_lbl_$hasText'),
                              ),
                            ),
                          ),
                        ),
                        AnimatedSize(
                          duration: animDur,
                          curve: Curves.easeOutCubic,
                          child: Column(
                            children: [
                              if (_analyzing) ...[
                                const SizedBox(height: 20),
                                const LinearProgressIndicator(),
                                const SizedBox(height: 8),
                                Row(
                                  mainAxisAlignment: MainAxisAlignment.center,
                                  children: [
                                    const Text('Analyzing link & discovering formats...'),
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
                                if (_urlController.text.toLowerCase().contains('instagram.com') ||
                                    _errorText!.toLowerCase().contains('instagram')) ...[
                                  const SizedBox(height: 8),
                                  OutlinedButton.icon(
                                    onPressed: _analyzing
                                        ? null
                                        : () async {
                                            final signedIn =
                                                await AndroidBridge.signInInstagramWebView();
                                            if (signedIn != null && mounted) {
                                              widget.engine.settings.cookiesFilePath =
                                                  signedIn.path;
                                              widget.engine.settings.cookiesLabel =
                                                  signedIn.label;
                                              await widget.engine.saveSettings(
                                                widget.engine.settings,
                                              );
                                              await _analyzeUrl(_urlController.text.trim());
                                            }
                                          },
                                    icon: const Icon(Icons.login_rounded, size: 18),
                                    label: const Text('Sign in to Instagram (Browser)'),
                                  ),
                                ],
                                if (_errorDetails != null && _errorDetails != _errorText) ...[
                                  TextButton(
                                    onPressed: () =>
                                        setState(() => _showErrorDetails = !_showErrorDetails),
                                    child: Text(_showErrorDetails ? 'Hide details' : 'Show details'),
                                  ),
                                  if (_showErrorDetails)
                                    Container(
                                      padding: const EdgeInsets.all(10),
                                      decoration: BoxDecoration(
                                        color: Theme.of(context).colorScheme.surfaceContainerHighest,
                                        borderRadius: BorderRadius.circular(8),
                                      ),
                                      child: SelectableText(
                                        _errorDetails!,
                                        style:
                                            const TextStyle(fontSize: 11, fontFamily: 'monospace'),
                                      ),
                                    ),
                                ],
                              ],
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          );

    return AnimatedSwitcher(
      duration: animDur,
      switchInCurve: Curves.easeOutCubic,
      switchOutCurve: Curves.easeInCubic,
      child: homeContent,
    );
  }

  Widget _buildPreviewView(MobileAnalysisResult res) {
    if (res.isCollection) {
      final selectedCount = res.items.where((i) => i.selected && i.isAvailable).length;
      final isGallery = res.contentType == 'gallery';
      final isFiles = res.contentType == 'files';
      final isAudioPlaylist = res.contentType == 'audio_playlist';
      final isMixed = res.contentType == 'mixed_carousel';
      final showGlobalBar = !isGallery && !isFiles;
      final showQuality = showGlobalBar && !isAudioPlaylist;

      final typeChoices = isAudioPlaylist
          ? const [DropdownMenuItem(value: 'audio', child: Text('Audio Only'))]
          : (isMixed
              ? const [
                  DropdownMenuItem(value: 'auto', child: Text('Original (Photo + Video)')),
                  DropdownMenuItem(value: 'video_audio', child: Text('Video + Audio')),
                  DropdownMenuItem(value: 'audio', child: Text('Audio Only')),
                ]
              : const [
                  DropdownMenuItem(value: 'video_audio', child: Text('Video + Audio')),
                  DropdownMenuItem(value: 'audio', child: Text('Audio Only')),
                  DropdownMenuItem(value: 'video_only', child: Text('Video Only')),
                ]);
      final validCat = typeChoices.any((c) => c.value == _playlistGlobalCat)
          ? _playlistGlobalCat
          : typeChoices.first.value!;

      return Column(
        children: [
          ListTile(
            leading: res.thumbnailUrl != null
                ? Image.network(
                    res.thumbnailUrl!,
                    width: 56,
                    height: 56,
                    fit: BoxFit.cover,
                    errorBuilder: (_, _, _) => const Icon(Icons.collections, size: 40),
                  )
                : Icon(
                    isGallery
                        ? Icons.photo_library
                        : (isFiles ? Icons.folder_copy : Icons.playlist_play),
                    size: 40,
                  ),
            title: Text(res.title, maxLines: 2, overflow: TextOverflow.ellipsis),
            subtitle: Text('${res.platform} • ${res.items.length} items'),
          ),
          if (!showGlobalBar)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
              child: Align(
                alignment: Alignment.centerLeft,
                child: Chip(
                  avatar: Icon(isGallery ? Icons.image : Icons.insert_drive_file, size: 18),
                  label: Text(
                    isGallery
                        ? 'Image Gallery • Original quality preserved'
                        : 'Files Collection • Original formats preserved',
                  ),
                ),
              ),
            ),
          if (showGlobalBar)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
              child: Row(
                children: [
                  Expanded(
                    child: DropdownButtonFormField<String>(
                      initialValue: validCat,
                      decoration: const InputDecoration(
                        labelText: 'Global Type',
                        isDense: true,
                        border: OutlineInputBorder(),
                      ),
                      items: typeChoices,
                      onChanged: (v) {
                        if (v != null) setState(() => _playlistGlobalCat = v);
                      },
                    ),
                  ),
                  if (showQuality) ...[
                    const SizedBox(width: 8),
                    Expanded(
                      child: DropdownButtonFormField<String>(
                        initialValue: _playlistGlobalQual,
                        decoration: const InputDecoration(
                          labelText: 'Quality',
                          isDense: true,
                          border: OutlineInputBorder(),
                        ),
                        items: const ['best', '2160p', '1440p', '1080p', '720p', '480p', '360p']
                            .map((q) => DropdownMenuItem(value: q, child: Text(q)))
                            .toList(),
                        onChanged: (v) {
                          if (v != null) setState(() => _playlistGlobalQual = v);
                        },
                      ),
                    ),
                  ],
                ],
              ),
            ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12),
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
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
              itemCount: res.items.length,
              itemBuilder: (context, idx) {
                final item = res.items[idx];
                final canOverride = item.isAvailable && item.mediaType == 'video' && !isGallery && !isFiles;
                final overrideTxt = (item.overrideCategory != null || item.overrideQuality != null)
                    ? ' [Override: ${item.overrideQuality ?? _playlistGlobalQual}]'
                    : '';
                final IconData fallbackIcon = item.mediaType == 'video'
                    ? Icons.movie_outlined
                    : (item.mediaType == 'audio'
                        ? Icons.audiotrack_rounded
                        : (item.mediaType == 'image' || item.mediaType == 'gif'
                            ? Icons.image_outlined
                            : Icons.insert_drive_file_outlined));
                final thumbUrl = item.thumbnailUrl;
                return Padding(
                  padding: const EdgeInsets.only(bottom: 6),
                  child: Material(
                    color: Colors.transparent,
                    child: InkWell(
                      borderRadius: BorderRadius.circular(12),
                      onTap: item.isAvailable
                          ? () => setState(() => item.selected = !item.selected)
                          : null,
                      child: Padding(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
                        child: Row(
                          children: [
                            ClipRRect(
                              borderRadius: BorderRadius.circular(8),
                              child: Container(
                                width: 48,
                                height: 48,
                                color: Theme.of(context).colorScheme.surfaceContainerHighest,
                                child: (thumbUrl != null && thumbUrl.isNotEmpty)
                                    ? Image.network(
                                        thumbUrl,
                                        width: 48,
                                        height: 48,
                                        fit: BoxFit.cover,
                                        cacheWidth: 144,
                                        cacheHeight: 144,
                                        errorBuilder: (_, _, _) => Icon(fallbackIcon, size: 22),
                                      )
                                    : Icon(fallbackIcon, size: 22),
                              ),
                            ),
                            const SizedBox(width: 12),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    '#${item.index} ${item.title}$overrideTxt',
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(fontWeight: FontWeight.w500),
                                  ),
                                  const SizedBox(height: 2),
                                  Text(
                                    item.isAvailable
                                        ? [
                                            if (item.ext != null) item.ext!.toUpperCase(),
                                            if (item.durationSeconds != null)
                                              _formatDuration(item.durationSeconds!),
                                          ].join(' • ')
                                        : (item.unavailableReason ?? 'Unavailable'),
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: Theme.of(context).textTheme.bodySmall?.copyWith(
                                          color: Theme.of(context).colorScheme.onSurfaceVariant,
                                        ),
                                  ),
                                ],
                              ),
                            ),
                            if (canOverride)
                              IconButton(
                                icon: const Icon(Icons.tune, size: 20),
                                tooltip: 'Override quality/type',
                                onPressed: () => _openItemOverrideDialog(item),
                              ),
                            Checkbox(
                              value: item.isAvailable && item.selected,
                              onChanged: item.isAvailable
                                  ? (v) => setState(() => item.selected = v ?? false)
                                  : null,
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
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
    final destSub = MobileDownloadEngine.subfolderForContentType(
      fmt?.category == 'audio' ? 'audio' : res.contentType,
      autoCategorize: widget.engine.settings.autoCategorize,
      createPlaylistFolders: widget.engine.settings.createPlaylistFolders,
    );

    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        _GlassPanel(
          enabled: widget.engine.settings.glassEffect,
          radius: 16,
          padding: const EdgeInsets.all(12),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              ClipRRect(
                borderRadius: BorderRadius.circular(10),
                child: Container(
                  width: 96,
                  height: 76,
                  color: Theme.of(context).colorScheme.surfaceContainerHighest,
                  child: (res.thumbnailUrl != null && res.thumbnailUrl!.isNotEmpty)
                      ? Image.network(
                          res.thumbnailUrl!,
                          width: 96,
                          height: 76,
                          fit: BoxFit.cover,
                          cacheWidth: 288,
                          cacheHeight: 228,
                          errorBuilder: (_, _, _) => const Icon(Icons.perm_media_outlined, size: 32),
                        )
                      : Icon(
                          res.contentType == 'audio'
                              ? Icons.audiotrack_rounded
                              : (res.contentType == 'video'
                                  ? Icons.movie_outlined
                                  : Icons.insert_drive_file_outlined),
                          size: 32,
                        ),
                ),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(res.platform.toUpperCase(), style: Theme.of(context).textTheme.labelMedium),
                    const SizedBox(height: 4),
                    Text(
                      res.title,
                      maxLines: 3,
                      overflow: TextOverflow.ellipsis,
                      style: Theme.of(context).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold),
                    ),
                    if (res.uploader != null || res.durationSeconds != null) ...[
                      const SizedBox(height: 4),
                      Text(
                        [
                          if (res.uploader != null) res.uploader!,
                          if (res.durationSeconds != null) _formatDuration(res.durationSeconds!),
                        ].join(' • '),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: Theme.of(context).textTheme.bodySmall?.copyWith(
                              color: Theme.of(context).colorScheme.onSurfaceVariant,
                            ),
                      ),
                    ],
                  ],
                ),
              ),
            ],
          ),
        ),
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
                    _selectedFormat = _pickDefaultFormat(list, key);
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
          if (_selectedCategory == 'audio') ...[
            const SizedBox(height: 8),
            Text(
              'Note: Original source bitrate is preserved; converting to a higher bitrate does not increase original quality.',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
        ],
        if (res.thumbnailUrl != null || res.hasManualSubtitles || res.hasAutoCaptions) ...[
          const SizedBox(height: 14),
          const Text('Additional Options', style: TextStyle(fontWeight: FontWeight.w600)),
          if (res.thumbnailUrl != null)
            CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('Download thumbnail'),
              value: _dlThumbnail,
              onChanged: (v) => setState(() => _dlThumbnail = v ?? false),
            ),
          if (res.hasManualSubtitles)
            CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('Download subtitles'),
              value: _dlSubtitles,
              onChanged: (v) => setState(() => _dlSubtitles = v ?? false),
            ),
          if (res.hasAutoCaptions)
            CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('Download automatic captions'),
              value: _dlAutoCaptions,
              onChanged: (v) => setState(() => _dlAutoCaptions = v ?? false),
            ),
        ],
        const SizedBox(height: 10),
        Row(
          children: [
            Expanded(
              child: Text(
                'Save to: ${_overrideFolderLabel ?? widget.engine.settings.displayDownloadLocation}${destSub.isNotEmpty ? "/$destSub" : ""}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
            TextButton(
              onPressed: () async {
                final picked = await AndroidBridge.pickDownloadFolder();
                if (picked != null && mounted) {
                  setState(() {
                    _overrideTreeUri = picked.uri;
                    _overrideFolderLabel = picked.label;
                  });
                }
              },
              child: const Text('Change'),
            ),
          ],
        ),
        const SizedBox(height: 18),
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

  Future<void> _openItemOverrideDialog(MobilePlaylistItem item) async {
    var cat = item.overrideCategory ?? _playlistGlobalCat;
    var qual = item.overrideQuality ?? _playlistGlobalQual;
    await showDialog<void>(
      context: context,
      builder: (ctx) {
        return StatefulBuilder(
          builder: (ctx, setDlg) => AlertDialog(
            title: Text('Override #${item.index}'),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                DropdownButtonFormField<String>(
                  initialValue: cat,
                  decoration: const InputDecoration(labelText: 'Type'),
                  items: const [
                    DropdownMenuItem(value: 'video_audio', child: Text('Video + Audio')),
                    DropdownMenuItem(value: 'audio', child: Text('Audio Only')),
                    DropdownMenuItem(value: 'video_only', child: Text('Video Only')),
                  ],
                  onChanged: (v) => setDlg(() => cat = v ?? cat),
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  initialValue: qual,
                  decoration: const InputDecoration(labelText: 'Quality'),
                  items: const ['best', '2160p', '1440p', '1080p', '720p', '480p', '360p']
                      .map((q) => DropdownMenuItem(value: q, child: Text(q)))
                      .toList(),
                  onChanged: (v) => setDlg(() => qual = v ?? qual),
                ),
              ],
            ),
            actions: [
              TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
              FilledButton(
                onPressed: () {
                  setState(() {
                    item.overrideCategory = cat;
                    item.overrideQuality = qual;
                  });
                  Navigator.pop(ctx);
                },
                child: const Text('Apply'),
              ),
            ],
          ),
        );
      },
    );
  }

  Widget _buildDownloadsTab() {
    final q = _searchController.text.trim().toLowerCase();
    final filtered = widget.engine.tasks.where((t) {
      if (t.isHidden) return false;
      final matchesFilter = _filterKey == 'ALL' ||
          (_filterKey == 'PROCESSING' &&
              (t.status == MobileDownloadStatus.merging ||
                  t.status == MobileDownloadStatus.retrying)) ||
          t.status.name.toUpperCase() == _filterKey;
      final matchesQuery = q.isEmpty ||
          t.filename.toLowerCase().contains(q) ||
          t.platform.toLowerCase().contains(q) ||
          t.sourceUrl.toLowerCase().contains(q);
      return matchesFilter && matchesQuery;
    }).toList();

    if (_sortKey == 'newest') {
      filtered.sort((a, b) => b.createdAt.compareTo(a.createdAt));
    } else if (_sortKey == 'title') {
      filtered.sort((a, b) => a.filename.toLowerCase().compareTo(b.filename.toLowerCase()));
    } else if (_sortKey == 'status') {
      filtered.sort((a, b) => a.status.name.compareTo(b.status.name));
    } else {
      filtered.sort((a, b) => a.queueOrder.compareTo(b.queueOrder));
    }

    const filters = [
      ('ALL', 'All'),
      ('DOWNLOADING', 'Downloading'),
      ('QUEUED', 'Queued'),
      ('PAUSED', 'Paused'),
      ('WAITINGFORNETWORK', 'Waiting'),
      ('PROCESSING', 'Processing'),
      ('COMPLETED', 'Completed'),
      ('FAILED', 'Failed'),
      ('CANCELLED', 'Cancelled'),
    ];

    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 6),
          child: Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _searchController,
                  decoration: InputDecoration(
                    hintText: 'Search downloads...',
                    prefixIcon: const Icon(Icons.search),
                    isDense: true,
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              PopupMenuButton<String>(
                icon: const Icon(Icons.sort),
                tooltip: 'Sort',
                onSelected: (v) => setState(() => _sortKey = v),
                itemBuilder: (_) => const [
                  PopupMenuItem(value: 'queue', child: Text('Queue Order')),
                  PopupMenuItem(value: 'newest', child: Text('Newest First')),
                  PopupMenuItem(value: 'title', child: Text('Title A-Z')),
                  PopupMenuItem(value: 'status', child: Text('Status')),
                ],
              ),
              PopupMenuButton<String>(
                icon: const Icon(Icons.more_vert),
                tooltip: 'Batch Actions',
                onSelected: (act) {
                  if (act == 'pause_all') widget.engine.pauseAll();
                  if (act == 'resume_all') widget.engine.resumeAll();
                  if (act == 'cancel_all') widget.engine.cancelAll();
                  if (act == 'clear_done') widget.engine.clearFinished();
                },
                itemBuilder: (_) => const [
                  PopupMenuItem(value: 'pause_all', child: Text('Pause All')),
                  PopupMenuItem(value: 'resume_all', child: Text('Resume All')),
                  PopupMenuItem(value: 'cancel_all', child: Text('Cancel All')),
                  PopupMenuItem(value: 'clear_done', child: Text('Clear Finished')),
                ],
              ),
            ],
          ),
        ),
        SizedBox(
          height: 42,
          child: ListView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.symmetric(horizontal: 12),
            children: filters.map((f) {
              return Padding(
                padding: const EdgeInsets.only(right: 6),
                child: FilterChip(
                  label: Text(f.$2),
                  selected: _filterKey == f.$1,
                  onSelected: (_) => setState(() => _filterKey = f.$1),
                ),
              );
            }).toList(),
          ),
        ),
        Expanded(
          child: filtered.isEmpty
              ? const Center(child: Text('No downloads match the current filter.'))
              : ListView.builder(
                  padding: const EdgeInsets.all(12),
                  itemCount: filtered.length,
                  itemBuilder: (context, idx) => DownloadListItem(
                    key: ValueKey(filtered[idx].id),
                    task: filtered[idx],
                    engine: widget.engine,
                    onListChanged: () {
                      if (mounted) setState(() {});
                    },
                  ),
                ),
        ),
      ],
    );
  }

  Widget _buildSettingsTab() {
    final s = widget.engine.settings;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 6),
          child: SegmentedButton<int>(
            segments: const [
              ButtonSegment(value: 0, label: Text('General')),
              ButtonSegment(value: 1, label: Text('Downloads')),
              ButtonSegment(value: 2, label: Text('Advanced')),
            ],
            selected: {_settingsSubTab},
            onSelectionChanged: (sel) => setState(() => _settingsSubTab = sel.first),
          ),
        ),
        Expanded(
          child: ListView(
            padding: const EdgeInsets.all(14),
            children: [
              if (_settingsSubTab == 0) ...[
                ListTile(
                  title: const Text('Theme'),
                  trailing: DropdownButton<ThemeMode>(
                    value: s.themeMode,
                    onChanged: (m) {
                      if (m != null) {
                        s.themeMode = m;
                        unawaited(widget.engine.saveSettings(s));
                      }
                    },
                    items: const [
                      DropdownMenuItem(value: ThemeMode.system, child: Text('System')),
                      DropdownMenuItem(value: ThemeMode.light, child: Text('Light')),
                      DropdownMenuItem(value: ThemeMode.dark, child: Text('Dark')),
                    ],
                  ),
                ),
                SwitchListTile(
                  title: const Text('Glass effect'),
                  subtitle: const Text('Translucent frosted panels and navigation bars'),
                  value: s.glassEffect,
                  onChanged: (v) {
                    s.glassEffect = v;
                    unawaited(widget.engine.saveSettings(s));
                  },
                ),
                SwitchListTile(
                  title: const Text('Animations'),
                  subtitle: const Text('Smooth transitions and progress animations'),
                  value: s.animationsEnabled,
                  onChanged: (v) {
                    s.animationsEnabled = v;
                    unawaited(widget.engine.saveSettings(s));
                  },
                ),
                ListTile(
                  title: const Text('Custom background'),
                  subtitle: Text(
                    s.customBackgroundPath.isNotEmpty
                        ? (s.customBackgroundLabel.isNotEmpty
                            ? s.customBackgroundLabel
                            : 'Custom image selected')
                        : 'Default ambient backdrop',
                  ),
                  trailing: Wrap(
                    spacing: 4,
                    children: [
                      OutlinedButton(
                        onPressed: () async {
                          final picked = await AndroidBridge.pickBackgroundImage();
                          if (picked != null) {
                            s.customBackgroundPath = picked.path;
                            s.customBackgroundLabel = picked.label;
                            await widget.engine.saveSettings(s);
                          }
                        },
                        child: const Text('Choose'),
                      ),
                      if (s.customBackgroundPath.isNotEmpty)
                        IconButton(
                          icon: const Icon(Icons.clear),
                          tooltip: 'Reset background',
                          onPressed: () async {
                            await AndroidBridge.clearBackgroundImage();
                            s.customBackgroundPath = '';
                            s.customBackgroundLabel = '';
                            await widget.engine.saveSettings(s);
                          },
                        ),
                    ],
                  ),
                ),
                ListTile(
                  title: const Text('Download location'),
                  subtitle: Text(s.displayDownloadLocation),
                  trailing: Wrap(
                    spacing: 4,
                    children: [
                      OutlinedButton(
                        onPressed: () async {
                          final picked = await AndroidBridge.pickDownloadFolder();
                          if (picked != null) {
                            s.customDownloadTreeUri = picked.uri;
                            s.customDownloadLabel = picked.label;
                            await widget.engine.saveSettings(s);
                          }
                        },
                        child: const Text('Choose'),
                      ),
                      if (s.customDownloadTreeUri.isNotEmpty)
                        IconButton(
                          icon: const Icon(Icons.restore),
                          tooltip: 'Reset to Downloads/UniversalDownloader',
                          onPressed: () async {
                            s.customDownloadTreeUri = '';
                            s.customDownloadLabel = '';
                            s.downloadBaseFolder = 'UniversalDownloader';
                            await widget.engine.saveSettings(s);
                          },
                        ),
                    ],
                  ),
                ),
                SwitchListTile(
                  title: const Text('Auto-categorize downloads'),
                  subtitle: const Text('Organize into Videos, Audio, Images, Documents, Archives'),
                  value: s.autoCategorize,
                  onChanged: (v) {
                    s.autoCategorize = v;
                    unawaited(widget.engine.saveSettings(s));
                  },
                ),
                SwitchListTile(
                  title: const Text('Playlist & gallery subfolders'),
                  value: s.createPlaylistFolders,
                  onChanged: (v) {
                    s.createPlaylistFolders = v;
                    unawaited(widget.engine.saveSettings(s));
                  },
                ),
                ListTile(
                  title: const Text('Duplicate filenames'),
                  trailing: DropdownButton<String>(
                    value: s.duplicatePolicy,
                    onChanged: (v) {
                      if (v != null) {
                        s.duplicatePolicy = v;
                        unawaited(widget.engine.saveSettings(s));
                      }
                    },
                    items: const [
                      DropdownMenuItem(value: 'rename', child: Text('Rename auto')),
                      DropdownMenuItem(value: 'skip', child: Text('Skip existing')),
                      DropdownMenuItem(value: 'ask', child: Text('Ask')),
                    ],
                  ),
                ),
                SwitchListTile(
                  title: const Text('Clipboard monitoring'),
                  subtitle: const Text('Auto-fill URL when returning to app (off by default)'),
                  value: s.clipboardMonitoring,
                  onChanged: (v) {
                    s.clipboardMonitoring = v;
                    unawaited(widget.engine.saveSettings(s));
                  },
                ),
                SwitchListTile(
                  title: const Text('Download notifications'),
                  value: s.notificationsEnabled,
                  onChanged: (v) {
                    s.notificationsEnabled = v;
                    unawaited(widget.engine.saveSettings(s));
                  },
                ),
                Padding(
                  padding: const EdgeInsets.only(left: 16),
                  child: Column(
                    children: [
                      SwitchListTile(
                        title: const Text('Notify on completed downloads'),
                        value: s.notifyOnComplete,
                        onChanged: s.notificationsEnabled
                            ? (v) {
                                s.notifyOnComplete = v;
                                unawaited(widget.engine.saveSettings(s));
                              }
                            : null,
                      ),
                      SwitchListTile(
                        title: const Text('Notify on failed downloads'),
                        value: s.notifyOnFailed,
                        onChanged: s.notificationsEnabled
                            ? (v) {
                                s.notifyOnFailed = v;
                                unawaited(widget.engine.saveSettings(s));
                              }
                            : null,
                      ),
                    ],
                  ),
                ),
                SwitchListTile(
                  title: const Text('Check for updates on startup'),
                  subtitle: const Text('Notify when a new GitHub Release is available'),
                  value: s.autoCheckUpdates,
                  onChanged: (v) {
                    s.autoCheckUpdates = v;
                    unawaited(widget.engine.saveSettings(s));
                  },
                ),
                Builder(
                  builder: (context) {
                    final upd = widget.engine.latestUpdateInfo;
                    final hasUpdate = upd?.hasUpdate == true;
                    final releaseUrl = upd?.releaseUrl ?? MobileDownloadEngine.releasesPageUrl;
                    final String statusText;
                    if (_checkingUpdates) {
                      statusText = 'Checking GitHub Releases...';
                    } else if (_updateStatusError != null) {
                      statusText = _updateStatusError!;
                    } else if (hasUpdate) {
                      statusText =
                          'Update available: v${upd!.latestVersion} (installed v${MobileDownloadEngine.appVersion})';
                    } else if (upd != null) {
                      statusText = 'Up to date (v${MobileDownloadEngine.appVersion})';
                    } else {
                      statusText = 'Installed version: v${MobileDownloadEngine.appVersion}';
                    }
                    return ListTile(
                      title: const Text('App Updates'),
                      subtitle: Text(statusText),
                      trailing: Wrap(
                        spacing: 6,
                        children: [
                          OutlinedButton(
                            onPressed: _checkingUpdates
                                ? null
                                : () async {
                                    setState(() {
                                      _checkingUpdates = true;
                                      _updateStatusError = null;
                                    });
                                    try {
                                      await widget.engine.checkForUpdates(notifyIfAvailable: false);
                                    } catch (e) {
                                      if (mounted) {
                                        _updateStatusError = 'Update check failed: $e';
                                      }
                                    } finally {
                                      if (mounted) setState(() => _checkingUpdates = false);
                                    }
                                  },
                            child: const Text('Check'),
                          ),
                          if (hasUpdate)
                            FilledButton.icon(
                              onPressed: () => AndroidBridge.openUrl(releaseUrl),
                              icon: const Icon(Icons.open_in_new, size: 16),
                              label: Text('Update v${upd!.latestVersion}'),
                            )
                          else
                            OutlinedButton(
                              onPressed: () => AndroidBridge.openUrl(releaseUrl),
                              child: const Text('Releases'),
                            ),
                        ],
                      ),
                    );
                  },
                ),
              ],
              if (_settingsSubTab == 1) ...[
                ListTile(
                  title: const Text('Max simultaneous downloads'),
                  trailing: DropdownButton<int>(
                    value: s.maxConcurrentDownloads,
                    onChanged: (n) {
                      if (n != null) {
                        s.maxConcurrentDownloads = n;
                        unawaited(widget.engine.saveSettings(s));
                      }
                    },
                    items: List.generate(8, (i) => i + 1)
                        .map((n) => DropdownMenuItem(value: n, child: Text('$n tasks')))
                        .toList(),
                  ),
                ),
                ListTile(
                  title: const Text('Concurrent chunks per download'),
                  trailing: DropdownButton<int>(
                    value: s.chunksPerDownload,
                    onChanged: (c) {
                      if (c != null) {
                        s.chunksPerDownload = c;
                        unawaited(widget.engine.saveSettings(s));
                      }
                    },
                    items: const [1, 2, 4, 8, 16]
                        .map((c) => DropdownMenuItem(value: c, child: Text('$c chunks')))
                        .toList(),
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
                  child: TextField(
                    controller: _speedLimitController,
                    keyboardType: TextInputType.number,
                    decoration: const InputDecoration(
                      labelText: 'Speed limit (KB/s, 0 = unlimited)',
                      border: OutlineInputBorder(),
                    ),
                    onSubmitted: (val) {
                      s.speedLimitKbps = int.tryParse(val.trim()) ?? 0;
                      unawaited(widget.engine.saveSettings(s));
                    },
                  ),
                ),
                ListTile(
                  title: const Text('Default video quality'),
                  trailing: DropdownButton<String>(
                    value: s.defaultVideoQuality,
                    onChanged: (q) {
                      if (q != null) {
                        s.defaultVideoQuality = q;
                        unawaited(widget.engine.saveSettings(s));
                      }
                    },
                    items: const ['best', '4320p', '2160p', '1440p', '1080p', '720p', '480p', '360p', '240p', '144p']
                        .map((q) => DropdownMenuItem(value: q, child: Text(q)))
                        .toList(),
                  ),
                ),
                ListTile(
                  title: const Text('Default audio format'),
                  trailing: DropdownButton<String>(
                    value: s.defaultAudioFormat,
                    onChanged: (f) {
                      if (f != null) {
                        s.defaultAudioFormat = f;
                        unawaited(widget.engine.saveSettings(s));
                      }
                    },
                    items: const ['original', 'mp3', 'm4a', 'aac', 'wav', 'flac', 'ogg', 'opus']
                        .map((f) => DropdownMenuItem(value: f, child: Text(f.toUpperCase())))
                        .toList(),
                  ),
                ),
                ListTile(
                  title: const Text('Max retry attempts'),
                  trailing: DropdownButton<int>(
                    value: s.maxRetries,
                    onChanged: (r) {
                      if (r != null) {
                        s.maxRetries = r;
                        unawaited(widget.engine.saveSettings(s));
                      }
                    },
                    items: const [0, 1, 3, 5, 10, 15, 20]
                        .map((r) => DropdownMenuItem(value: r, child: Text('$r')))
                        .toList(),
                  ),
                ),
                ListTile(
                  title: const Text('Connection timeout'),
                  trailing: DropdownButton<int>(
                    value: s.connectionTimeoutSeconds,
                    onChanged: (t) {
                      if (t != null) {
                        s.connectionTimeoutSeconds = t;
                        unawaited(widget.engine.saveSettings(s));
                      }
                    },
                    items: const [10, 20, 30, 60, 90]
                        .map((t) => DropdownMenuItem(value: t, child: Text('${t}s')))
                        .toList(),
                  ),
                ),
                SwitchListTile(
                  title: const Text('Auto-resume on startup'),
                  value: s.autoResumeOnStartup,
                  onChanged: (v) {
                    s.autoResumeOnStartup = v;
                    unawaited(widget.engine.saveSettings(s));
                  },
                ),
                ListTile(
                  title: const Text('Quality fallback'),
                  trailing: DropdownButton<String>(
                    value: s.qualityFallback,
                    onChanged: (f) {
                      if (f != null) {
                        s.qualityFallback = f;
                        unawaited(widget.engine.saveSettings(s));
                      }
                    },
                    items: const [
                      DropdownMenuItem(value: 'closest_lower', child: Text('Closest lower')),
                      DropdownMenuItem(value: 'closest_any', child: Text('Closest available')),
                    ],
                  ),
                ),
              ],
              if (_settingsSubTab == 2) ...[
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 6),
                  child: TextField(
                    controller: _proxyController,
                    decoration: const InputDecoration(
                      labelText: 'HTTP Proxy URL (optional)',
                      hintText: 'http://127.0.0.1:8080',
                      border: OutlineInputBorder(),
                    ),
                    onSubmitted: (val) {
                      s.proxyUrl = val.trim();
                      unawaited(widget.engine.saveSettings(s));
                    },
                  ),
                ),
                ListTile(
                  contentPadding: const EdgeInsets.symmetric(horizontal: 4),
                  title: const Text('Cookies file (cookies.txt)'),
                  subtitle: Text(
                    s.cookiesFilePath.isNotEmpty
                        ? 'Loaded: ${s.cookiesLabel.isNotEmpty ? s.cookiesLabel : "cookies.txt"}'
                        : 'Optional Netscape cookies for login-protected or rate-limited posts',
                  ),
                  trailing: Wrap(
                    spacing: 4,
                    children: [
                      OutlinedButton(
                        onPressed: () async {
                          final signedIn = await AndroidBridge.signInInstagramWebView();
                          if (signedIn != null) {
                            s.cookiesFilePath = signedIn.path;
                            s.cookiesLabel = signedIn.label;
                            await widget.engine.saveSettings(s);
                          }
                        },
                        child: const Text('Instagram'),
                      ),
                      OutlinedButton(
                        onPressed: () async {
                          final picked = await AndroidBridge.pickCookiesFile();
                          if (picked != null) {
                            s.cookiesFilePath = picked.path;
                            s.cookiesLabel = picked.label;
                            await widget.engine.saveSettings(s);
                          }
                        },
                        child: const Text('Import'),
                      ),
                      if (s.cookiesFilePath.isNotEmpty)
                        IconButton(
                          icon: const Icon(Icons.clear),
                          tooltip: 'Remove cookies',
                          onPressed: () async {
                            await AndroidBridge.clearCookiesFile();
                            s.cookiesFilePath = '';
                            s.cookiesLabel = '';
                            await widget.engine.saveSettings(s);
                          },
                        ),
                    ],
                  ),
                ),
                const SizedBox(height: 8),
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () async {
                          final count = await widget.engine.clearUnusedCache();
                          if (!mounted) return;
                          ScaffoldMessenger.of(context).showSnackBar(
                            SnackBar(content: Text('Cleared $count unused cache folder(s)')),
                          );
                        },
                        child: const Text('Clear Unused Cache'),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () async {
                          await widget.engine.saveSettings(MobileSettings());
                          await _refreshDiagnostics();
                        },
                        child: const Text('Reset Defaults'),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 14),
                const Text('Diagnostics', style: TextStyle(fontWeight: FontWeight.bold)),
                const SizedBox(height: 6),
                Container(
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: Theme.of(context).colorScheme.surfaceContainerHighest,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Text(
                    [
                      'App Version: ${MobileDownloadEngine.appVersion}',
                      'Android: ${_diagnostics['android_release'] ?? 'Android'} (SDK ${_diagnostics['android_sdk'] ?? '?'})',
                      'CPU ABI: ${_diagnostics['abi'] ?? 'arm64-v8a'}',
                      'Python: ${_diagnostics['python'] ?? '3.12'}',
                      'yt-dlp: ${_diagnostics['yt_dlp'] ?? 'bundled'}',
                      'gallery-dl: ${_diagnostics['gallery_dl'] ?? 'bundled'}',
                      'Muxer: ${_diagnostics['media_muxer'] ?? 'Android MediaMuxer'}',
                    ].join('\n'),
                    style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                  ),
                ),
                const SizedBox(height: 12),
                FilledButton(
                  onPressed: () {
                    s.proxyUrl = _proxyController.text.trim();
                    s.speedLimitKbps = int.tryParse(_speedLimitController.text.trim()) ?? 0;
                    unawaited(widget.engine.saveSettings(s));
                    ScaffoldMessenger.of(context).showSnackBar(
                      const SnackBar(content: Text('Settings saved')),
                    );
                  },
                  child: const Text('Save Advanced Settings'),
                ),
              ],
            ],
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

  static String _formatDuration(double seconds) {
    final total = seconds.round();
    final h = total ~/ 3600;
    final m = (total % 3600) ~/ 60;
    final s = total % 60;
    if (h > 0) return '$h:${m.toString().padLeft(2, '0')}:${s.toString().padLeft(2, '0')}';
    return '${m.toString().padLeft(2, '0')}:${s.toString().padLeft(2, '0')}';
  }
}
