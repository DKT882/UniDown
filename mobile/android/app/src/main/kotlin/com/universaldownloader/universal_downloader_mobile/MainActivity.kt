package com.universaldownloader.universal_downloader_mobile

import android.content.ContentValues
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.provider.MediaStore
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodChannel
import java.io.File
import java.io.FileInputStream
import java.util.concurrent.Executors
import java.util.regex.Pattern

class MainActivity : FlutterActivity() {
    companion object {
        private const val METHOD_CHANNEL = "com.universaldownloader/bridge"
        private const val EVENT_CHANNEL = "com.universaldownloader/shared_urls"
        private val URL_PATTERN = Pattern.compile("https?://[^\\s<>\"'()]+", Pattern.CASE_INSENSITIVE)
    }

    private var initialSharedUrl: String? = null
    private var shareEventSink: EventChannel.EventSink? = null
    private val mainHandler = Handler(Looper.getMainLooper())
    private val executor = Executors.newCachedThreadPool()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(applicationContext))
        }
        initialSharedUrl = extractUrlFromIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        val url = extractUrlFromIntent(intent)
        if (url != null) {
            if (shareEventSink != null) {
                mainHandler.post { shareEventSink?.success(url) }
            } else {
                initialSharedUrl = url
            }
        }
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)

        EventChannel(flutterEngine.dartExecutor.binaryMessenger, EVENT_CHANNEL)
            .setStreamHandler(object : EventChannel.StreamHandler {
                override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
                    shareEventSink = events
                }

                override fun onCancel(arguments: Any?) {
                    shareEventSink = null
                }
            })

        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, METHOD_CHANNEL)
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "getInitialSharedUrl" -> {
                        val url = initialSharedUrl
                        initialSharedUrl = null
                        result.success(url)
                    }

                    "getTempDir" -> {
                        result.success(applicationContext.cacheDir.absolutePath)
                    }

                    "analyzeMedia" -> {
                        val url = call.argument<String>("url") ?: ""
                        executor.execute {
                            try {
                                val py = Python.getInstance()
                                val mod = py.getModule("android_extractor")
                                val jsonStr = mod.callAttr("analyze_url_json", url).toString()
                                mainHandler.post { result.success(jsonStr) }
                            } catch (e: Exception) {
                                mainHandler.post {
                                    result.error("EXTRACTOR_ERROR", e.message, null)
                                }
                            }
                        }
                    }

                    "saveToDownloads" -> {
                        val tempPath = call.argument<String>("tempPath") ?: ""
                        val filename = call.argument<String>("filename") ?: "download.bin"
                        val subfolder = call.argument<String>("subfolder") ?: "Others"
                        executor.execute {
                            try {
                                val savedPath = copyToPublicDownloads(tempPath, filename, subfolder)
                                mainHandler.post { result.success(savedPath) }
                            } catch (e: Exception) {
                                mainHandler.post {
                                    result.error("SAVE_ERROR", e.message, null)
                                }
                            }
                        }
                    }

                    else -> result.notImplemented()
                }
            }
    }

    private fun extractUrlFromIntent(intent: Intent?): String? {
        if (intent == null) return null
        val action = intent.action ?: return null
        if (action == Intent.ACTION_SEND && intent.type == "text/plain") {
            val sharedText = intent.getStringExtra(Intent.EXTRA_TEXT) ?: return null
            val matcher = URL_PATTERN.matcher(sharedText)
            if (matcher.find()) {
                return matcher.group()
            }
        }
        return null
    }

    private fun copyToPublicDownloads(
        tempPath: String,
        filename: String,
        subfolder: String
    ): String {
        val srcFile = File(tempPath)
        if (!srcFile.exists()) {
            throw IllegalStateException("Temporary file not found: $tempPath")
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val relativePath = "${Environment.DIRECTORY_DOWNLOADS}/UniversalDownloader/$subfolder"
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, filename)
                put(MediaStore.Downloads.RELATIVE_PATH, relativePath)
                put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val resolver = applicationContext.contentResolver
            val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: throw IllegalStateException("Could not create MediaStore entry")

            resolver.openOutputStream(uri)?.use { outStream ->
                FileInputStream(srcFile).use { inStream ->
                    inStream.copyTo(outStream, 65536)
                }
            } ?: throw IllegalStateException("Could not open MediaStore output stream")

            values.clear()
            values.put(MediaStore.Downloads.IS_PENDING, 0)
            resolver.update(uri, values, null, null)
            srcFile.delete()
            return "Downloads/UniversalDownloader/$subfolder/$filename"
        } else {
            @Suppress("DEPRECATION")
            val downloadsDir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)
            val targetDir = File(downloadsDir, "UniversalDownloader/$subfolder")
            if (!targetDir.exists()) targetDir.mkdirs()

            var destFile = File(targetDir, filename)
            var counter = 1
            val dotIdx = filename.lastIndexOf('.')
            val stem = if (dotIdx > 0) filename.substring(0, dotIdx) else filename
            val ext = if (dotIdx > 0) filename.substring(dotIdx) else ""
            while (destFile.exists()) {
                destFile = File(targetDir, "$stem ($counter)$ext")
                counter++
            }
            srcFile.copyTo(destFile, overwrite = false)
            srcFile.delete()
            return destFile.absolutePath
        }
    }
}
