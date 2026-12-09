package com.universaldownloader.universal_downloader_mobile

import android.content.ContentValues
import android.content.Intent
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMuxer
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
import java.nio.ByteBuffer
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

                    "muxVideoAndAudio" -> {
                        val videoPath = call.argument<String>("videoPath") ?: ""
                        val audioPath = call.argument<String>("audioPath") ?: ""
                        val outputPath = call.argument<String>("outputPath") ?: ""
                        val muxFormat = call.argument<String>("muxFormat") ?: "mp4"
                        executor.execute {
                            try {
                                muxStreams(videoPath, audioPath, outputPath, muxFormat)
                                mainHandler.post { result.success(outputPath) }
                            } catch (e: Exception) {
                                mainHandler.post {
                                    result.error("MUX_ERROR", e.message ?: "Failed merging video and audio", null)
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

    private fun muxStreams(
        videoPath: String,
        audioPath: String,
        outputPath: String,
        muxFormat: String
    ) {
        val outputContainer = if (muxFormat.equals("webm", ignoreCase = true)) {
            MediaMuxer.OutputFormat.MUXER_OUTPUT_WEBM
        } else {
            MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4
        }

        val videoExtractor = MediaExtractor()
        val audioExtractor = MediaExtractor()
        var muxer: MediaMuxer? = null

        try {
            videoExtractor.setDataSource(videoPath)
            audioExtractor.setDataSource(audioPath)

            var srcVideoTrack = -1
            var videoFormat: MediaFormat? = null
            for (i in 0 until videoExtractor.trackCount) {
                val fmt = videoExtractor.getTrackFormat(i)
                val mime = fmt.getString(MediaFormat.KEY_MIME) ?: ""
                if (mime.startsWith("video/")) {
                    srcVideoTrack = i
                    videoFormat = fmt
                    break
                }
            }

            var srcAudioTrack = -1
            var audioFormat: MediaFormat? = null
            for (i in 0 until audioExtractor.trackCount) {
                val fmt = audioExtractor.getTrackFormat(i)
                val mime = fmt.getString(MediaFormat.KEY_MIME) ?: ""
                if (mime.startsWith("audio/")) {
                    srcAudioTrack = i
                    audioFormat = fmt
                    break
                }
            }

            if (srcVideoTrack < 0 || videoFormat == null) {
                throw IllegalStateException("No video track found to merge.")
            }
            if (srcAudioTrack < 0 || audioFormat == null) {
                throw IllegalStateException("No audio track found to merge.")
            }

            videoExtractor.selectTrack(srcVideoTrack)
            audioExtractor.selectTrack(srcAudioTrack)

            muxer = MediaMuxer(outputPath, outputContainer)
            val dstVideoTrack = muxer.addTrack(videoFormat)
            val dstAudioTrack = muxer.addTrack(audioFormat)
            muxer.start()

            val maxV = if (videoFormat.containsKey(MediaFormat.KEY_MAX_INPUT_SIZE)) {
                videoFormat.getInteger(MediaFormat.KEY_MAX_INPUT_SIZE)
            } else {
                2 * 1024 * 1024
            }
            val maxA = if (audioFormat.containsKey(MediaFormat.KEY_MAX_INPUT_SIZE)) {
                audioFormat.getInteger(MediaFormat.KEY_MAX_INPUT_SIZE)
            } else {
                512 * 1024
            }
            val buffer = ByteBuffer.allocate(maxOf(maxV, maxA, 2 * 1024 * 1024))
            val info = MediaCodec.BufferInfo()

            // Copy video samples losslessly
            while (true) {
                buffer.clear()
                val sampleSize = videoExtractor.readSampleData(buffer, 0)
                if (sampleSize < 0) break
                info.offset = 0
                info.size = sampleSize
                info.presentationTimeUs = videoExtractor.sampleTime
                val flags = videoExtractor.sampleFlags
                info.flags = if ((flags and MediaExtractor.SAMPLE_FLAG_SYNC) != 0) {
                    MediaCodec.BUFFER_FLAG_KEY_FRAME
                } else {
                    0
                }
                muxer.writeSampleData(dstVideoTrack, buffer, info)
                videoExtractor.advance()
            }

            // Copy audio samples losslessly
            while (true) {
                buffer.clear()
                val sampleSize = audioExtractor.readSampleData(buffer, 0)
                if (sampleSize < 0) break
                info.offset = 0
                info.size = sampleSize
                info.presentationTimeUs = audioExtractor.sampleTime
                val flags = audioExtractor.sampleFlags
                info.flags = if ((flags and MediaExtractor.SAMPLE_FLAG_SYNC) != 0) {
                    MediaCodec.BUFFER_FLAG_KEY_FRAME
                } else {
                    0
                }
                muxer.writeSampleData(dstAudioTrack, buffer, info)
                audioExtractor.advance()
            }

            muxer.stop()
        } finally {
            try {
                muxer?.release()
            } catch (_: Exception) {
            }
            try {
                videoExtractor.release()
            } catch (_: Exception) {
            }
            try {
                audioExtractor.release()
            } catch (_: Exception) {
            }
        }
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
