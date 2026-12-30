package com.errerererrerer.homebotmanager.chat

import com.errerererrerer.homebotmanager.http.ApiResult
import com.errerererrerer.homebotmanager.http.SignedClient
import com.errerererrerer.homebotmanager.http.Transport
import com.errerererrerer.homebotmanager.security.FakeSigningKeys
import com.errerererrerer.homebotmanager.security.KeyRole
import com.errerererrerer.homebotmanager.security.RequestSigner
import java.io.File
import java.io.IOException
import java.io.InputStream
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

private class CountingInputStream(private val total: Long) : InputStream() {
    private var remaining = total
    var bytesRead = 0L

    override fun read(): Int = throw UnsupportedOperationException()

    override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
        if (remaining <= 0) return -1
        val count = minOf(length.toLong(), remaining).toInt()
        buffer.fill(120.toByte(), offset, offset + count)
        remaining -= count
        bytesRead += count
        return count
    }
}
private class FailingInputStream(private val failure: Throwable) : InputStream() {
    private var readOnce = false

    override fun read(): Int = throw failure

    override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
        if (readOnce) throw failure
        readOnce = true
        buffer[offset] = 65
        return 1
    }
}
private class FailingSource(
    private val nameFailure: Throwable? = null,
    private val openFailure: Throwable? = null,
    private val stream: InputStream? = null
) : FileSource {
    override fun name(): String = nameFailure?.let { throw it } ?: "failure.txt"

    override fun open(): InputStream? = openFailure?.let { throw it } ?: stream
}
private data class OutgoingRequest(val path: String, val body: ByteArray)
private class OutgoingTransport : Transport {
    val requests = mutableListOf<OutgoingRequest>()
    val responses = ArrayDeque<ApiResult>()

    override suspend fun send(
        method: String, path: String, headers: Map<String, String>, body: ByteArray
    ): ApiResult {
        requests += OutgoingRequest(path, body.copyOf())
        return if (responses.isEmpty()) ApiResult.Success("ok") else responses.removeFirst()
    }
}
class OutgoingFilesTest {
    @get:Rule
    val temporaryFolder = TemporaryFolder()

    private fun fileSource(name: String, content: String): FileSource = object : FileSource {
        override fun name(): String = name
        override fun open(): InputStream = content.toByteArray(Charsets.UTF_8).inputStream()
    }

    private fun TestScope.diskFiles(
        directory: File,
        id: String,
        now: () -> Long = { 1_700_000_000_000L }
    ) = DiskOutgoingFiles(directory, StandardTestDispatcher(testScheduler), { id }, now)

    private suspend fun TestScope.fileSender(
        transport: OutgoingTransport,
        files: OutgoingFiles
    ): FileSender {
        val keys = FakeSigningKeys()
        keys.create(KeyRole.DEVICE)
        val client = SignedClient(
            transport, RequestSigner("device-id", { 1700000000L }, { "0123456789abcdef" }),
            keys, StandardTestDispatcher(testScheduler)
        )
        return FileSender(client, files)
    }
    @Test
    fun addCopiesContentAndKeepsLastTwoHundredNameCharacters() = runTest {
        val directory = temporaryFolder.newFolder()
        val id = "a".repeat(32)
        val files = diskFiles(directory, id)
        val result = files.add(fileSource("b" + "a".repeat(199) + "c", "hello"))
        assertEquals(AddedFile.Ready(ChatFile(id, "a".repeat(199) + "c", 5L)), result)
        assertEquals("hello", File(directory, id).readText())
        assertEquals(5L, File(directory, id).length())
        assertEquals(listOf(id), directory.listFiles()?.map { it.name })
    }
    @Test
    fun addUsesFallbackNameForEmptySourceName() = runTest {
        val directory = temporaryFolder.newFolder()
        val id = "b".repeat(32)
        val files = diskFiles(directory, id)
        assertEquals(AddedFile.Ready(ChatFile(id, "file", 5L)), files.add(fileSource("", "hello")))
    }
    @Test
    fun addRejectsEmptyAndMissingStreamsWithoutLeavingFiles() = runTest {
        val emptyDirectory = temporaryFolder.newFolder()
        val emptyFiles = diskFiles(emptyDirectory, "b".repeat(32))
        assertEquals(AddedFile.Empty, emptyFiles.add(fileSource("empty.txt", "")))
        assertEquals(0, emptyDirectory.listFiles()?.size)
        val missingDirectory = temporaryFolder.newFolder()
        val missingFiles = diskFiles(missingDirectory, "c".repeat(32))
        val missingSource = object : FileSource {
            override fun name(): String = "missing.txt"
            override fun open(): InputStream? = null
        }
        assertEquals(AddedFile.Empty, missingFiles.add(missingSource))
        assertEquals(0, missingDirectory.listFiles()?.size)
    }
    @Test
    fun addMapsSourceFailuresAndRemovesPartialCopies() = runTest {
        val sources = listOf(
            FailingSource(nameFailure = IOException("name")),
            FailingSource(nameFailure = SecurityException("name")),
            FailingSource(openFailure = IOException("open")),
            FailingSource(openFailure = SecurityException("open")),
            FailingSource(stream = FailingInputStream(IOException("read"))),
            FailingSource(stream = FailingInputStream(SecurityException("read")))
        )
        sources.forEach { source ->
            val directory = temporaryFolder.newFolder()
            val files = diskFiles(directory, "d".repeat(32))
            assertEquals(AddedFile.Failed, files.add(source))
            assertEquals(0, directory.listFiles()?.size)
        }
    }
    @Test
    fun addStopsAboveLimitWithoutLoadingWholeFile() = runTest {
        val directory = temporaryFolder.newFolder()
        val files = diskFiles(directory, "e".repeat(32))
        val stream = CountingInputStream(MAX_FILE_BYTES + 1)
        val source = object : FileSource {
            override fun name(): String = "large.bin"
            override fun open(): InputStream = stream
        }
        assertEquals(AddedFile.TooLarge, files.add(source))
        assertEquals(MAX_FILE_BYTES + 1, stream.bytesRead)
        assertEquals(0, directory.listFiles()?.size)
    }
    @Test
    fun addRethrowsCancellationAndRemovesPartialCopy() = runTest {
        val directory = temporaryFolder.newFolder()
        val files = diskFiles(directory, "f".repeat(32))
        val source = FailingSource(
            stream = FailingInputStream(CancellationException("cancelled"))
        )
        val failure = try {
            files.add(source)
            null
        } catch (e: CancellationException) {
            e
        }
        assertEquals("cancelled", failure?.message)
        assertEquals(0, directory.listFiles()?.size)
    }
    @Test
    fun readReturnsBoundedChunksAndNullForUnavailableFiles() = runTest {
        val directory = temporaryFolder.newFolder()
        val id = "1".repeat(32)
        File(directory, id).writeText("0123456789")
        val files = diskFiles(directory, "2".repeat(32))
        val chunk = requireNotNull(files.read(id, 2, 4))
        assertEquals("2345", chunk.decodeToString())
        assertEquals(0, requireNotNull(files.read(id, 10, 4)).size)
        assertEquals(null, files.read("3".repeat(32), 0, 4))
        assertEquals(null, files.read("../secret", 0, 4))
        assertEquals(null, files.read(id, -1, 4))
        assertEquals(null, files.read(id, 0, -1))
    }
    @Test
    fun addRemovesOnlyFilesOlderThanThirtyDays() = runTest {
        val directory = temporaryFolder.newFolder()
        val now = 1_700_000_000_000L
        val old = File(directory, "old")
        val recent = File(directory, "recent")
        old.writeText("old")
        recent.writeText("recent")
        assertEquals(true, old.setLastModified(now - 31L * 24 * 60 * 60 * 1000))
        assertEquals(true, recent.setLastModified(now))
        val id = "4".repeat(32)
        val files = diskFiles(directory, id, { now })
        assertEquals(AddedFile.Ready(ChatFile(id, "new.txt", 3L)), files.add(fileSource("new.txt", "new")))
        assertEquals(false, old.exists())
        assertEquals(true, recent.exists())
        assertEquals(true, File(directory, id).exists())
    }
    @Test
    fun deleteAndClearRemoveOwnedCopies() = runTest {
        val directory = temporaryFolder.newFolder()
        val first = File(directory, "5".repeat(32))
        val second = File(directory, "6".repeat(32))
        first.writeText("first")
        second.writeText("second")
        val files = diskFiles(directory, "7".repeat(32))
        files.delete(first.name)
        assertEquals(false, first.exists())
        assertEquals(true, second.exists())
        files.clear()
        assertEquals(0, directory.listFiles()?.size)
    }
    @Test
    fun senderUploadsOneChunk() = runTest {
        val id = "a".repeat(32)
        val content = "hello".toByteArray()
        val directory = temporaryFolder.newFolder()
        File(directory, id).writeBytes(content)
        val files = diskFiles(directory, id)
        val transport = OutgoingTransport()
        val sender = fileSender(transport, files)
        val result = sender.send(ChatFile(id, "hello.txt", content.size.toLong()))
        assertEquals(ApiResult.Success("ok"), result)
        assertEquals(listOf("/v1/files/$id?offset=0"), transport.requests.map { it.path })
        assertEquals("hello", transport.requests.single().body.decodeToString())
    }
    @Test
    fun senderUploadsMultipleChunksWithExactOffsetsAndContent() = runTest {
        val id = "b".repeat(32)
        val content = ByteArray(512 * 1024 + 10) { (it % 251).toByte() }
        val directory = temporaryFolder.newFolder()
        File(directory, id).writeBytes(content)
        val files = diskFiles(directory, id)
        val transport = OutgoingTransport()
        val sender = fileSender(transport, files)
        val result = sender.send(ChatFile(id, "large.bin", content.size.toLong()))
        assertEquals(ApiResult.Success("ok"), result)
        assertEquals(
            listOf("/v1/files/$id?offset=0", "/v1/files/$id?offset=524288"),
            transport.requests.map { it.path }
        )
        assertEquals(listOf(524288, 10), transport.requests.map { it.body.size })
        assertEquals(content.copyOfRange(0, 524288).toList(), transport.requests[0].body.toList())
        assertEquals(content.copyOfRange(524288, content.size).toList(), transport.requests[1].body.toList())
    }
    @Test
    fun senderStopsOnOfflineInMiddle() = runTest {
        val id = "c".repeat(32)
        val content = ByteArray(512 * 1024 + 1)
        val directory = temporaryFolder.newFolder()
        File(directory, id).writeBytes(content)
        val files = diskFiles(directory, id)
        val transport = OutgoingTransport()
        transport.responses += ApiResult.Success("first")
        transport.responses += ApiResult.Offline
        val sender = fileSender(transport, files)
        assertEquals(ApiResult.Offline, sender.send(ChatFile(id, "large.bin", content.size.toLong())))
        assertEquals(2, transport.requests.size)
    }
    @Test
    fun senderRestartsOnceAfterWrongOffset() = runTest {
        val id = "d".repeat(32)
        val content = ByteArray(512 * 1024 + 1)
        val directory = temporaryFolder.newFolder()
        File(directory, id).writeBytes(content)
        val files = diskFiles(directory, id)
        val transport = OutgoingTransport()
        transport.responses += ApiResult.Success("first")
        transport.responses += ApiResult.Refused(409, "wrong offset")
        transport.responses += ApiResult.Success("second")
        transport.responses += ApiResult.Success("last")
        val sender = fileSender(transport, files)
        val result = sender.send(ChatFile(id, "large.bin", content.size.toLong()))
        assertEquals(ApiResult.Success("last"), result)
        assertEquals(listOf("0", "524288", "0", "524288"), transport.requests.map { it.path.substringAfter("offset=") })
        assertEquals(4, transport.requests.size)
    }
    @Test
    fun senderReturnsSecondWrongOffsetWithoutAnotherRetry() = runTest {
        val id = "e".repeat(32)
        val directory = temporaryFolder.newFolder()
        File(directory, id).writeText("hello")
        val files = diskFiles(directory, id)
        val transport = OutgoingTransport()
        val refusal = ApiResult.Refused(409, "wrong offset")
        transport.responses += refusal
        transport.responses += refusal
        val sender = fileSender(transport, files)
        assertEquals(refusal, sender.send(ChatFile(id, "hello.txt", 5L)))
        assertEquals(2, transport.requests.size)
    }
    @Test
    fun senderReturnsRefusalAndMissingLocalFileWithoutSending() = runTest {
        val id = "f".repeat(32)
        val refusedDirectory = temporaryFolder.newFolder()
        File(refusedDirectory, id).writeText("hello")
        val refusedFiles = diskFiles(refusedDirectory, id)
        val refusedTransport = OutgoingTransport()
        val refusal = ApiResult.Refused(413, "too large")
        refusedTransport.responses += refusal
        val refusedSender = fileSender(refusedTransport, refusedFiles)
        assertEquals(refusal, refusedSender.send(ChatFile(id, "hello.txt", 5L)))
        assertEquals(1, refusedTransport.requests.size)
        val missingTransport = OutgoingTransport()
        val missingSender = fileSender(
            missingTransport,
            diskFiles(temporaryFolder.newFolder(), id)
        )
        assertEquals(
            ApiResult.Refused(0, "file missing"),
            missingSender.send(ChatFile(id, "hello.txt", 5L))
        )
        assertEquals(0, missingTransport.requests.size)
        val shortTransport = OutgoingTransport()
        val shortDirectory = temporaryFolder.newFolder()
        File(shortDirectory, id).writeText("hello")
        val shortSender = fileSender(shortTransport, diskFiles(shortDirectory, id))
        assertEquals(
            ApiResult.Refused(0, "file missing"),
            shortSender.send(ChatFile(id, "hello.txt", 6L))
        )
        assertEquals(0, shortTransport.requests.size)
    }
}
