package com.universaldownloader.universal_downloader_mobile

import android.Manifest
import android.app.Activity
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.pdf.PdfRenderer
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMetadataRetriever
import android.media.MediaMuxer
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.provider.MediaStore
import android.webkit.MimeTypeMap
import androidx.core.app.NotificationCompat
import androidx.core.content.FileProvider
import androidx.documentfile.provider.DocumentFile
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodChannel
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.util.concurrent.Executors
import java.util.regex.Pattern

class MainActivity : FlutterActivity() {
    companion object {
        private const val METHOD_CHANNEL = "com.universaldownloader/bridge"
        private const val EVENT_CHANNEL = "com.universaldownloader/shared_urls"
        private const val NOTIF_CHANNEL_ID = "unidown_downloads"
        private const val PICK_FOLDER_REQUEST = 4091
        private const val PICK_COOKIES_REQUEST = 4092
        private const val PICK_BACKGROUND_REQUEST = 4093
        private val URL_PATTERN = Pattern.compile("https?://[^\\s<>\"'()]+", Pattern.CASE_INSENSITIVE)
    }

    private var initialSharedUrl: String? = null
    private var shareEventSink: EventChannel.EventSink? = null
    private var pendingFolderResult: MethodChannel.Result? = null
    private var pendingCookiesResult: MethodChannel.Result? = null
    private var pendingBackgroundResult: MethodChannel.Result? = null
    private val mainHandler = Handler(Looper.getMainLooper())
    private val executor = Executors.newCachedThreadPool()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(applicationContext))
        }
        ensureNotificationChannel()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 4094)
            }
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

                    "getAppStorageDir" -> {
                        result.success(applicationContext.filesDir.absolutePath)
                    }

                    "analyzeMedia" -> {
                        val url = call.argument<String>("url") ?: ""
                        val proxyUrl = call.argument<String>("proxyUrl") ?: ""
                        val timeout = call.argument<Double>("timeout") ?: 20.0
                        val cookiesPath = call.argument<String>("cookiesPath") ?: ""
                        executor.execute {
                            try {
                                val py = Python.getInstance()
                                val mod = py.getModule("android_extractor")
                                val jsonStr = mod.callAttr("analyze_url_json", url, proxyUrl, timeout, cookiesPath).toString()
                                mainHandler.post { result.success(jsonStr) }
                            } catch (e: Exception) {
                                mainHandler.post {
                                    result.error("EXTRACTOR_ERROR", e.message, null)
                                }
                            }
                        }
                    }

                    "getDiagnostics" -> {
                        executor.execute {
                            try {
                                val py = Python.getInstance()
                                val mod = py.getModule("android_extractor")
                                val pyJson = JSONObject(mod.callAttr("get_diagnostics_json").toString())
                                pyJson.put("android_sdk", Build.VERSION.SDK_INT)
                                pyJson.put("android_release", Build.VERSION.RELEASE)
                                pyJson.put("abi", Build.SUPPORTED_ABIS.firstOrNull() ?: "unknown")
                                pyJson.put("media_muxer", "Android MediaMuxer (H.264/HEVC+AAC, VP9+Opus)")
                                mainHandler.post { result.success(pyJson.toString()) }
                            } catch (e: Exception) {
                                mainHandler.post { result.error("DIAG_ERROR", e.message, null) }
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
                        val baseFolder = call.argument<String>("baseFolder") ?: "UniversalDownloader"
                        val customTreeUri = call.argument<String>("customTreeUri") ?: ""
                        executor.execute {
                            try {
                                val saved = copyToPublicDownloads(
                                    tempPath,
                                    filename,
                                    subfolder,
                                    baseFolder,
                                    customTreeUri
                                )
                                mainHandler.post { result.success(saved) }
                            } catch (e: Exception) {
                                mainHandler.post {
                                    result.error("SAVE_ERROR", e.message, null)
                                }
                            }
                        }
                    }

                    "pickDownloadFolder" -> {
                        if (pendingFolderResult != null) {
                            result.error("BUSY", "Folder picker already open", null)
                            return@setMethodCallHandler
                        }
                        pendingFolderResult = result
                        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
                            addFlags(
                                Intent.FLAG_GRANT_READ_URI_PERMISSION or
                                    Intent.FLAG_GRANT_WRITE_URI_PERMISSION or
                                    Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
                            )
                        }
                        @Suppress("DEPRECATION")
                        startActivityForResult(intent, PICK_FOLDER_REQUEST)
                    }

                    "pickCookiesFile" -> {
                        if (pendingCookiesResult != null) {
                            result.error("BUSY", "File picker already open", null)
                            return@setMethodCallHandler
                        }
                        pendingCookiesResult = result
                        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                            addCategory(Intent.CATEGORY_OPENABLE)
                            type = "*/*"
                            putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("text/plain", "*/*"))
                        }
                        @Suppress("DEPRECATION")
                        startActivityForResult(intent, PICK_COOKIES_REQUEST)
                    }

                    "clearCookiesFile" -> {
                        try {
                            val target = File(applicationContext.filesDir, "cookies.txt")
                            if (target.exists()) target.delete()
                        } catch (_: Exception) {
                        }
                        result.success(true)
                    }

                    "pickBackgroundImage" -> {
                        if (pendingBackgroundResult != null) {
                            result.error("BUSY", "Image picker already open", null)
                            return@setMethodCallHandler
                        }
                        pendingBackgroundResult = result
                        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                            addCategory(Intent.CATEGORY_OPENABLE)
                            type = "image/*"
                        }
                        @Suppress("DEPRECATION")
                        startActivityForResult(intent, PICK_BACKGROUND_REQUEST)
                    }

                    "clearBackgroundImage" -> {
                        try {
                            applicationContext.filesDir.listFiles()?.forEach { f ->
                                if (f.name.startsWith("custom_background.")) {
                                    f.delete()
                                }
                            }
                        } catch (_: Exception) {
                        }
                        result.success(true)
                    }

                    "openFile" -> {
                        val uriOrPath = call.argument<String>("target") ?: ""
                        val filename = call.argument<String>("filename") ?: ""
                        val opened = openDownloadedFile(uriOrPath, filename)
                        result.success(opened)
                    }

                    "openUrl" -> {
                        val url = call.argument<String>("url") ?: ""
                        val ok = try {
                            val viewIntent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
                                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            }
                            startActivity(viewIntent)
                            true
                        } catch (_: Exception) {
                            false
                        }
                        result.success(ok)
                    }

                    "shareFile" -> {
                        val uriOrPath = call.argument<String>("target") ?: ""
                        val filename = call.argument<String>("filename") ?: ""
                        val ok = shareDownloadedFile(uriOrPath, filename)
                        result.success(ok)
                    }

                    "deleteDownloadedFile" -> {
                        val uriOrPath = call.argument<String>("target") ?: ""
                        val filename = call.argument<String>("filename") ?: ""
                        executor.execute {
                            val res = deleteDownloadedTarget(uriOrPath, filename)
                            mainHandler.post { result.success(res) }
                        }
                    }

                    "getFileThumbnail" -> {
                        val uriOrPath = call.argument<String>("target") ?: ""
                        val filename = call.argument<String>("filename") ?: ""
                        executor.execute {
                            val thumbPath = getOrCreateThumbnail(uriOrPath, filename)
                            mainHandler.post { result.success(thumbPath) }
                        }
                    }

                    "deleteFileThumbnail" -> {
                        val uriOrPath = call.argument<String>("target") ?: ""
                        val filename = call.argument<String>("filename") ?: ""
                        executor.execute {
                            deleteCachedThumbnail(uriOrPath, filename)
                            mainHandler.post { result.success(true) }
                        }
                    }

                    "showNotification" -> {
                        val title = call.argument<String>("title") ?: "Universal Downloader"
                        val message = call.argument<String>("message") ?: ""
                        showDownloadNotification(title, message)
                        result.success(true)
                    }

                    else -> result.notImplemented()
                }
            }
    }

    @Suppress("DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == PICK_FOLDER_REQUEST) {
            val cb = pendingFolderResult
            pendingFolderResult = null
            if (resultCode == Activity.RESULT_OK && data?.data != null) {
                val treeUri = data.data!!
                try {
                    contentResolver.takePersistableUriPermission(
                        treeUri,
                        Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                    )
                } catch (_: Exception) {
                }
                val doc = DocumentFile.fromTreeUri(this, treeUri)
                val label = doc?.name ?: treeUri.lastPathSegment ?: "Selected Folder"
                cb?.success(mapOf("uri" to treeUri.toString(), "label" to label))
            } else {
                cb?.success(null)
            }
        } else if (requestCode == PICK_COOKIES_REQUEST) {
            val cb = pendingCookiesResult
            pendingCookiesResult = null
            if (resultCode == Activity.RESULT_OK && data?.data != null) {
                val uri = data.data!!
                executor.execute {
                    try {
                        val destFile = File(applicationContext.filesDir, "cookies.txt")
                        contentResolver.openInputStream(uri)?.use { input ->
                            destFile.outputStream().use { output ->
                                input.copyTo(output)
                            }
                        }
                        val label = DocumentFile.fromSingleUri(this, uri)?.name ?: "cookies.txt"
                        mainHandler.post {
                            cb?.success(mapOf("path" to destFile.absolutePath, "label" to label))
                        }
                    } catch (e: Exception) {
                        mainHandler.post { cb?.error("COOKIES_ERROR", e.message, null) }
                    }
                }
            } else {
                cb?.success(null)
            }
        } else if (requestCode == PICK_BACKGROUND_REQUEST) {
            val cb = pendingBackgroundResult
            pendingBackgroundResult = null
            if (resultCode == Activity.RESULT_OK && data?.data != null) {
                val uri = data.data!!
                executor.execute {
                    try {
                        applicationContext.filesDir.listFiles()?.forEach { f ->
                            if (f.name.startsWith("custom_background.")) {
                                f.delete()
                            }
                        }
                        val label = DocumentFile.fromSingleUri(this, uri)?.name ?: "background.jpg"
                        val rawExt = label.substringAfterLast('.', "jpg").lowercase()
                        val safeExt = if (rawExt in setOf("jpg", "jpeg", "png", "webp", "bmp")) rawExt else "jpg"
                        val destFile = File(applicationContext.filesDir, "custom_background.$safeExt")
                        contentResolver.openInputStream(uri)?.use { input ->
                            destFile.outputStream().use { output ->
                                input.copyTo(output)
                            }
                        }
                        mainHandler.post {
                            cb?.success(mapOf("path" to destFile.absolutePath, "label" to label))
                        }
                    } catch (e: Exception) {
                        mainHandler.post { cb?.error("BACKGROUND_ERROR", e.message, null) }
                    }
                }
            } else {
                cb?.success(null)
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

    private fun ensureNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val mgr = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val ch = NotificationChannel(
                NOTIF_CHANNEL_ID,
                "Downloads",
                NotificationManager.IMPORTANCE_DEFAULT
            )
            mgr.createNotificationChannel(ch)
        }
    }

    private fun showDownloadNotification(title: String, message: String) {
        try {
            val mgr = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val notif = NotificationCompat.Builder(this, NOTIF_CHANNEL_ID)
                .setSmallIcon(R.mipmap.ic_launcher)
                .setContentTitle(title)
                .setContentText(message)
                .setAutoCancel(true)
                .build()
            mgr.notify((System.currentTimeMillis() % 100000).toInt(), notif)
        } catch (_: Exception) {
        }
    }

    private fun openDownloadedFile(uriOrPath: String, filename: String): Boolean {
        return try {
            val ext = filename.substringAfterLast('.', "").lowercase()
            val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) ?: "*/*"
            val targetUri = if (uriOrPath.startsWith("content://")) {
                Uri.parse(uriOrPath)
            } else {
                FileProvider.getUriForFile(
                    this,
                    "${applicationContext.packageName}.fileprovider",
                    File(uriOrPath)
                )
            }
            val viewIntent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(targetUri, mime)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            startActivity(viewIntent)
            true
        } catch (_: Exception) {
            false
        }
    }

    private fun resolveShareUri(uriOrPath: String): Uri? {
        if (uriOrPath.isEmpty()) return null
        return if (uriOrPath.startsWith("content://")) {
            Uri.parse(uriOrPath)
        } else {
            val file = File(uriOrPath)
            if (!file.exists()) return null
            FileProvider.getUriForFile(
                this,
                "${applicationContext.packageName}.fileprovider",
                file
            )
        }
    }

    private fun shareDownloadedFile(uriOrPath: String, filename: String): Boolean {
        return try {
            val ext = filename.substringAfterLast('.', "").lowercase()
            val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) ?: "*/*"
            val targetUri = resolveShareUri(uriOrPath) ?: return false
            val sendIntent = Intent(Intent.ACTION_SEND).apply {
                type = mime
                putExtra(Intent.EXTRA_STREAM, targetUri)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            val chooser = Intent.createChooser(sendIntent, "Share file").apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            startActivity(chooser)
            true
        } catch (_: Exception) {
            false
        }
    }

    private fun deleteDownloadedTarget(uriOrPath: String, filename: String): Map<String, Any?> {
        deleteCachedThumbnail(uriOrPath, filename)
        if (uriOrPath.isEmpty()) {
            return mapOf("deleted" to true, "missing" to true)
        }
        return try {
            if (uriOrPath.startsWith("content://")) {
                val uri = Uri.parse(uriOrPath)
                val doc = DocumentFile.fromSingleUri(applicationContext, uri)
                if (doc != null && !uri.authority.orEmpty().contains("media")) {
                    if (!doc.exists()) {
                        return mapOf("deleted" to true, "missing" to true)
                    }
                    val ok = doc.delete()
                    return if (ok) {
                        mapOf("deleted" to true)
                    } else {
                        mapOf("deleted" to false, "error" to "Permission denied while deleting file.")
                    }
                }
                val rows = contentResolver.delete(uri, null, null)
                if (rows > 0) {
                    mapOf("deleted" to true)
                } else {
                    val exists = contentResolver.query(uri, arrayOf(MediaStore.MediaColumns._ID), null, null, null)?.use {
                        it.moveToFirst()
                    } ?: false
                    if (!exists) {
                        mapOf("deleted" to true, "missing" to true)
                    } else {
                        mapOf("deleted" to false, "error" to "Could not remove file from MediaStore.")
                    }
                }
            } else {
                val f = File(uriOrPath)
                if (!f.exists()) {
                    mapOf("deleted" to true, "missing" to true)
                } else if (f.delete()) {
                    mapOf("deleted" to true)
                } else {
                    mapOf("deleted" to false, "error" to "Permission denied or file is in use.")
                }
            }
        } catch (se: SecurityException) {
            mapOf("deleted" to false, "error" to (se.message ?: "Storage permission denied."))
        } catch (e: Exception) {
            mapOf("deleted" to false, "error" to (e.message ?: "Unable to delete file."))
        }
    }

    private fun thumbCacheKey(uriOrPath: String, filename: String): String {
        val md = MessageDigest.getInstance("SHA-1")
        val bytes = md.digest("$uriOrPath|$filename".toByteArray(Charsets.UTF_8))
        return bytes.joinToString("") { "%02x".format(it) }
    }

    private fun deleteCachedThumbnail(uriOrPath: String, filename: String) {
        try {
            val dir = File(applicationContext.cacheDir, "ud_thumbs")
            if (!dir.exists()) return
            val key = thumbCacheKey(uriOrPath, filename)
            File(dir, "$key.jpg").delete()
            File(dir, "$key.png").delete()
        } catch (_: Exception) {
        }
    }

    private fun pruneThumbCache(dir: File) {
        try {
            val files = dir.listFiles() ?: return
            if (files.size <= 240) return
            files.sortBy { it.lastModified() }
            val excess = files.size - 200
            for (i in 0 until excess) {
                files[i].delete()
            }
        } catch (_: Exception) {
        }
    }

    private fun saveScaledThumb(bmp: Bitmap?, outFile: File, format: Bitmap.CompressFormat): String? {
        if (bmp == null) return null
        try {
            val maxDim = 160
            val w = bmp.width
            val h = bmp.height
            val targetBmp = if (w > maxDim || h > maxDim) {
                val scale = maxDim.toFloat() / maxOf(w, h).toFloat()
                Bitmap.createScaledBitmap(
                    bmp,
                    maxOf(1, (w * scale).toInt()),
                    maxOf(1, (h * scale).toInt()),
                    true
                )
            } else {
                bmp
            }
            FileOutputStream(outFile).use { fos ->
                targetBmp.compress(format, 82, fos)
            }
            if (targetBmp !== bmp) {
                targetBmp.recycle()
            }
            bmp.recycle()
            return if (outFile.exists() && outFile.length() > 0) outFile.absolutePath else null
        } catch (_: Exception) {
            return null
        }
    }

    private fun decodeBoundedImage(uriOrPath: String, ext: String): Bitmap? {
        val maxDim = 160
        fun openPfd(): ParcelFileDescriptor? = if (uriOrPath.startsWith("content://")) {
            contentResolver.openFileDescriptor(Uri.parse(uriOrPath), "r")
        } else {
            val f = File(uriOrPath)
            if (f.exists()) ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY) else null
        }

        val boundsOpts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        openPfd()?.use { pfd ->
            BitmapFactory.decodeFileDescriptor(pfd.fileDescriptor, null, boundsOpts)
        } ?: return null
        if (boundsOpts.outWidth <= 0 || boundsOpts.outHeight <= 0) return null

        var sampleSize = 1
        while ((boundsOpts.outWidth / sampleSize) > maxDim * 2 ||
            (boundsOpts.outHeight / sampleSize) > maxDim * 2
        ) {
            sampleSize *= 2
        }
        val decodeOpts = BitmapFactory.Options().apply {
            inSampleSize = sampleSize
            inPreferredConfig = Bitmap.Config.RGB_565
        }
        return openPfd()?.use { pfd ->
            BitmapFactory.decodeFileDescriptor(pfd.fileDescriptor, null, decodeOpts)
        }
    }

    private fun getOrCreateThumbnail(uriOrPath: String, filename: String): String? {
        if (uriOrPath.isEmpty()) return null
        val ext = filename.substringAfterLast('.', "").lowercase()
        val imgExts = setOf("jpg", "jpeg", "png", "webp", "gif", "bmp")
        val vidExts = setOf("mp4", "mkv", "webm", "mov", "avi", "m4v", "3gp", "ts")
        val audExts = setOf("mp3", "m4a", "flac", "aac", "ogg", "opus", "wav")
        if (ext !in imgExts && ext !in vidExts && ext !in audExts && ext != "pdf" && ext != "apk") {
            return null
        }

        val dir = File(applicationContext.cacheDir, "ud_thumbs")
        if (!dir.exists()) dir.mkdirs()
        val key = thumbCacheKey(uriOrPath, filename)
        val outExt = if (ext == "apk") "png" else "jpg"
        val outFile = File(dir, "$key.$outExt")
        if (outFile.exists() && outFile.length() > 0) {
            outFile.setLastModified(System.currentTimeMillis())
            return outFile.absolutePath
        }

        val producedPath: String? = try {
            when {
                ext in imgExts -> {
                    val bmp = decodeBoundedImage(uriOrPath, ext)
                    saveScaledThumb(bmp, outFile, Bitmap.CompressFormat.JPEG)
                }

                ext in vidExts -> {
                    val mmr = MediaMetadataRetriever()
                    try {
                        if (uriOrPath.startsWith("content://")) {
                            mmr.setDataSource(applicationContext, Uri.parse(uriOrPath))
                        } else {
                            mmr.setDataSource(uriOrPath)
                        }
                        val frame = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
                            mmr.getScaledFrameAtTime(-1, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, 160, 160)
                        } else {
                            mmr.getFrameAtTime(-1, MediaMetadataRetriever.OPTION_CLOSEST_SYNC)
                        }
                        saveScaledThumb(frame, outFile, Bitmap.CompressFormat.JPEG)
                    } finally {
                        try {
                            mmr.release()
                        } catch (_: Exception) {
                        }
                    }
                }

                ext in audExts -> {
                    val mmr = MediaMetadataRetriever()
                    try {
                        if (uriOrPath.startsWith("content://")) {
                            mmr.setDataSource(applicationContext, Uri.parse(uriOrPath))
                        } else {
                            mmr.setDataSource(uriOrPath)
                        }
                        val art = mmr.embeddedPicture
                        if (art != null && art.isNotEmpty()) {
                            val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                            BitmapFactory.decodeByteArray(art, 0, art.size, opts)
                            var ss = 1
                            while ((opts.outWidth / ss) > 320 || (opts.outHeight / ss) > 320) ss *= 2
                            val dOpts = BitmapFactory.Options().apply { inSampleSize = ss }
                            val bmp = BitmapFactory.decodeByteArray(art, 0, art.size, dOpts)
                            saveScaledThumb(bmp, outFile, Bitmap.CompressFormat.JPEG)
                        } else {
                            null
                        }
                    } finally {
                        try {
                            mmr.release()
                        } catch (_: Exception) {
                        }
                    }
                }

                ext == "pdf" -> {
                    val pfd = if (uriOrPath.startsWith("content://")) {
                        contentResolver.openFileDescriptor(Uri.parse(uriOrPath), "r")
                    } else {
                        val f = File(uriOrPath)
                        if (f.exists()) ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY) else null
                    }
                    pfd?.use { descriptor ->
                        val renderer = PdfRenderer(descriptor)
                        try {
                            if (renderer.pageCount <= 0) return@use null
                            val page = renderer.openPage(0)
                            try {
                                val targetW = 140
                                val targetH = maxOf(1, (page.height * targetW / maxOf(1, page.width)))
                                val bmp = Bitmap.createBitmap(targetW, targetH, Bitmap.Config.ARGB_8888)
                                Canvas(bmp).drawColor(Color.WHITE)
                                page.render(bmp, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                                saveScaledThumb(bmp, outFile, Bitmap.CompressFormat.JPEG)
                            } finally {
                                page.close()
                            }
                        } finally {
                            renderer.close()
                        }
                    }
                }

                ext == "apk" -> {
                    val path = if (uriOrPath.startsWith("content://")) null else uriOrPath
                    if (path != null && File(path).exists()) {
                        val pkgInfo = packageManager.getPackageArchiveInfo(path, 0)
                        val appInfo = pkgInfo?.applicationInfo
                        if (appInfo != null) {
                            appInfo.sourceDir = path
                            appInfo.publicSourceDir = path
                            val drawable = appInfo.loadIcon(packageManager)
                            val bmp = Bitmap.createBitmap(96, 96, Bitmap.Config.ARGB_8888)
                            val canvas = Canvas(bmp)
                            drawable.setBounds(0, 0, 96, 96)
                            drawable.draw(canvas)
                            saveScaledThumb(bmp, outFile, Bitmap.CompressFormat.PNG)
                        } else {
                            null
                        }
                    } else {
                        null
                    }
                }

                else -> null
            }
        } catch (_: Exception) {
            null
        }

        if (producedPath != null) {
            pruneThumbCache(dir)
        }
        return producedPath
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
        subfolder: String,
        baseFolder: String,
        customTreeUri: String
    ): Map<String, String> {
        val srcFile = File(tempPath)
        if (!srcFile.exists()) {
            throw IllegalStateException("Temporary file not found: $tempPath")
        }

        if (customTreeUri.isNotEmpty()) {
            val rootDoc = DocumentFile.fromTreeUri(applicationContext, Uri.parse(customTreeUri))
                ?: throw IllegalStateException("Selected download folder is no longer accessible.")
            var targetDoc = rootDoc
            for (seg in subfolder.split('/').filter { it.isNotBlank() }) {
                val existing = targetDoc.findFile(seg)
                targetDoc = if (existing != null && existing.isDirectory) {
                    existing
                } else {
                    targetDoc.createDirectory(seg) ?: targetDoc
                }
            }
            val ext = filename.substringAfterLast('.', "").lowercase()
            val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) ?: "application/octet-stream"
            var finalName = filename
            var counter = 1
            val dotIdx = filename.lastIndexOf('.')
            val stem = if (dotIdx > 0) filename.substring(0, dotIdx) else filename
            val extPart = if (dotIdx > 0) filename.substring(dotIdx) else ""
            while (targetDoc.findFile(finalName) != null && counter < 500) {
                finalName = "$stem ($counter)$extPart"
                counter++
            }
            val outDoc = targetDoc.createFile(mime, finalName)
                ?: throw IllegalStateException("Could not create file in selected folder.")
            contentResolver.openOutputStream(outDoc.uri)?.use { outStream ->
                FileInputStream(srcFile).use { inStream ->
                    inStream.copyTo(outStream, 65536)
                }
            } ?: throw IllegalStateException("Could not write to selected folder.")
            srcFile.delete()
            val rootLabel = rootDoc.name ?: "Custom Folder"
            val subSuffix = if (subfolder.isNotEmpty()) "/$subfolder" else ""
            return mapOf(
                "displayPath" to "$rootLabel$subSuffix/$finalName",
                "uri" to outDoc.uri.toString()
            )
        }

        val safeBase = baseFolder.replace(Regex("[<>:\"/\\\\|?*\\x00-\\x1f]"), "_").trim().ifEmpty {
            "UniversalDownloader"
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val relativePath = if (subfolder.isNotEmpty()) {
                "${Environment.DIRECTORY_DOWNLOADS}/$safeBase/$subfolder"
            } else {
                "${Environment.DIRECTORY_DOWNLOADS}/$safeBase"
            }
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
            return mapOf(
                "displayPath" to "$relativePath/$filename",
                "uri" to uri.toString()
            )
        } else {
            @Suppress("DEPRECATION")
            val downloadsDir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)
            val sub = if (subfolder.isNotEmpty()) "$safeBase/$subfolder" else safeBase
            val targetDir = File(downloadsDir, sub)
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
            return mapOf(
                "displayPath" to destFile.absolutePath,
                "uri" to destFile.absolutePath
            )
        }
    }
}
