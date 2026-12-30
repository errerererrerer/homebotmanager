package com.errerererrerer.homebotmanager.chat

import com.errerererrerer.homebotmanager.http.ApiResult
import com.errerererrerer.homebotmanager.http.SignedClient
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.io.RandomAccessFile
import kotlin.coroutines.CoroutineContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

const val MAX_FILE_BYTES = 20L * 1024 * 1024

private const val COPY_BUFFER_BYTES = 8192
private const val RETENTION_MILLIS = 30L * 24 * 60 * 60 * 1000
private val fileIdRegex = Regex("^[0-9a-f]{32}$")

interface FileSource {
    fun name(): String

    fun open(): InputStream?
}

interface OutgoingFiles {
    suspend fun add(source: FileSource): AddedFile

    suspend fun read(id: String, offset: Long, limit: Int): ByteArray?

    suspend fun delete(id: String)

    suspend fun clear()
}

sealed interface AddedFile {
    data class Ready(val file: ChatFile) : AddedFile

    data object TooLarge : AddedFile

    data object Empty : AddedFile

    data object Failed : AddedFile
}

class DiskOutgoingFiles(
    private val directory: File,
    private val dispatcher: CoroutineDispatcher,
    private val newId: () -> String,
    private val now: () -> Long
) : OutgoingFiles {
    override suspend fun add(source: FileSource): AddedFile = withContext(dispatcher) {
        val id = newId()
        if (!fileIdRegex.matches(id)) return@withContext AddedFile.Failed
        val target = File(directory, id)
        var ready = false
        try {
            if (!directory.isDirectory && !directory.mkdirs()) {
                return@withContext AddedFile.Failed
            }
            removeOldFiles()
            val result = copySource(source, target, id, coroutineContext)
            ready = result is AddedFile.Ready
            result
        } catch (e: CancellationException) {
            throw e
        } catch (_: IOException) {
            AddedFile.Failed
        } catch (_: SecurityException) {
            AddedFile.Failed
        } finally {
            if (!ready) target.delete()
        }
    }

    override suspend fun read(id: String, offset: Long, limit: Int): ByteArray? = withContext(dispatcher) {
        if (!fileIdRegex.matches(id) || offset < 0 || limit < 0) return@withContext null
        try {
            val file = File(directory, id)
            if (!file.isFile) return@withContext null
            RandomAccessFile(file, "r").use { input ->
                input.seek(offset)
                val buffer = ByteArray(limit)
                var total = 0
                while (total < limit) {
                    val count = input.read(buffer, total, limit - total)
                    if (count < 0) break
                    if (count == 0) continue
                    total += count
                }
                buffer.copyOf(total)
            }
        } catch (_: IOException) {
            null
        } catch (_: SecurityException) {
            null
        }
    }

    override suspend fun delete(id: String) = withContext(dispatcher) {
        if (fileIdRegex.matches(id)) File(directory, id).delete()
        Unit
    }

    override suspend fun clear() = withContext(dispatcher) {
        directory.listFiles()?.forEach { file ->
            if (file.isFile) file.delete()
        }
        Unit
    }

    private fun removeOldFiles() {
        val cutoff = now() - RETENTION_MILLIS
        directory.listFiles()?.forEach { file ->
            if (file.isFile && file.lastModified() < cutoff) file.delete()
        }
    }

    private fun copySource(
        source: FileSource,
        target: File,
        id: String,
        context: CoroutineContext
    ): AddedFile {
        val name = source.name().takeLast(200).ifEmpty { "file" }
        val input = source.open() ?: return AddedFile.Empty
        input.use { stream ->
            target.outputStream().use { output ->
                val size = copy(stream, output, context) ?: return AddedFile.TooLarge
                if (size == 0L) return AddedFile.Empty
                return AddedFile.Ready(ChatFile(id, name, size))
            }
        }
    }

    private fun copy(
        input: InputStream,
        output: OutputStream,
        context: CoroutineContext
    ): Long? {
        val buffer = ByteArray(COPY_BUFFER_BYTES)
        var size = 0L
        while (true) {
            context.ensureActive()
            val count = input.read(buffer)
            if (count < 0) return size
            if (count == 0) continue
            if (size + count > MAX_FILE_BYTES) return null
            output.write(buffer, 0, count)
            size += count
        }
    }
}

private const val CHUNK_BYTES = 512 * 1024

class FileSender(
    private val client: SignedClient,
    private val files: OutgoingFiles
) {
    suspend fun send(file: ChatFile): ApiResult {
        if (file.size <= 0) return ApiResult.Refused(0, "file missing")
        var offset = 0L
        var restarted = false
        var lastResult: ApiResult? = null
        while (offset < file.size) {
            val expected = minOf(CHUNK_BYTES.toLong(), file.size - offset).toInt()
            val chunk = files.read(file.id, offset, expected) ?: return ApiResult.Refused(0, "file missing")
            if (chunk.size != expected) return ApiResult.Refused(0, "file missing")
            val result = client.postBytes("/v1/files/${file.id}?offset=$offset", chunk)
            if (result is ApiResult.Success) {
                offset += chunk.size
                lastResult = result
                continue
            }
            if (result == ApiResult.Refused(409, "wrong offset") && !restarted) {
                restarted = true
                offset = 0
                lastResult = null
                continue
            }
            return result
        }
        return lastResult ?: ApiResult.Refused(0, "file missing")
    }
}
