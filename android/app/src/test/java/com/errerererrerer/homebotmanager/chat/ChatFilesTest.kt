package com.errerererrerer.homebotmanager.chat

import androidx.lifecycle.viewModelScope
import com.errerererrerer.homebotmanager.http.ApiResult
import com.errerererrerer.homebotmanager.http.SignedClient
import com.errerererrerer.homebotmanager.http.Transport
import com.errerererrerer.homebotmanager.security.FakeSigningKeys
import com.errerererrerer.homebotmanager.security.KeyRole
import com.errerererrerer.homebotmanager.security.RequestSigner
import java.io.File
import java.io.InputStream
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.cancel
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.coroutines.test.resetMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

private data class ChatFilesRequest(
    val method: String,
    val path: String,
    val headers: Map<String, String>,
    val body: ByteArray
)

private class ChatFilesTransport : Transport {
    val requests = mutableListOf<ChatFilesRequest>()
    val responses = ArrayDeque<ApiResult>()
    var defaultResult: ApiResult = ApiResult.Offline

    override suspend fun send(
        method: String,
        path: String,
        headers: Map<String, String>,
        body: ByteArray
    ): ApiResult {
        requests += ChatFilesRequest(method, path, headers, body.copyOf())
        return if (responses.isEmpty()) defaultResult else responses.removeFirst()
    }
}

private class ChatFilesStore(
    var conversation: Conversation = Conversation()
) : ChatStore {
    val saves = mutableListOf<Conversation>()
    var saveFailure: Throwable? = null
    var failSaveAt: Int? = null

    override suspend fun load(bot: String): Conversation = conversation

    override suspend fun save(bot: String, conversation: Conversation) {
        saves += conversation
        if (failSaveAt == saves.size) throw IllegalStateException("commit failed")
        saveFailure?.let { throw it }
        this.conversation = conversation
    }

    override suspend fun clear() {
        conversation = Conversation()
    }
}

private class ChatFilesFakeOutgoingFiles(
    private val onAdd: suspend (FileSource) -> AddedFile
) : OutgoingFiles {
    val added = mutableListOf<FileSource>()
    val deleted = mutableListOf<String>()

    override suspend fun add(source: FileSource): AddedFile {
        added += source
        return onAdd(source)
    }

    override suspend fun read(id: String, offset: Long, limit: Int): ByteArray? = null
    override suspend fun delete(id: String) {
        deleted += id
    }
    override suspend fun clear() = Unit
}

@OptIn(ExperimentalCoroutinesApi::class)
class ChatFilesTest {
    @get:Rule
    val temporaryFolder = TemporaryFolder()

    private val jobId = "0123456789abcdef0123456789abcdef"

    @After
    fun resetChatFilesMainDispatcher() {
        Dispatchers.resetMain()
    }

    private suspend fun TestScope.makeChatFilesViewModel(
        transport: ChatFilesTransport,
        store: ChatFilesStore,
        files: OutgoingFiles,
        newMessageId: () -> String = { "a".repeat(32) }
    ): ChatViewModel {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
        val keys = FakeSigningKeys()
        keys.create(KeyRole.DEVICE)
        val client = SignedClient(
            transport,
            RequestSigner("device-id", { 1700000000L }, { "0123456789abcdef" }),
            keys,
            StandardTestDispatcher(testScheduler)
        )
        return ChatViewModel("bot-coder", client, store, files, newMessageId)
    }

    private fun chatFilesTransport(vararg results: ApiResult): ChatFilesTransport =
        ChatFilesTransport().apply {
            responses.addAll(results)
            defaultResult = ApiResult.Refused(401, "")
        }

    private fun fileSource(name: String, content: String): FileSource = object : FileSource {
        override fun name(): String = name
        override fun open(): InputStream = content.toByteArray(Charsets.UTF_8).inputStream()
    }

    private fun TestScope.diskFiles(directory: File, vararg ids: String): DiskOutgoingFiles {
        val iterator = ids.iterator()
        return DiskOutgoingFiles(
            directory, StandardTestDispatcher(testScheduler), { iterator.next() }, { 1700000000000L }
        )
    }

    private suspend fun TestScope.restoredFileViewModel(
        directory: File,
        fileId: String,
        transport: ChatFilesTransport,
        store: ChatFilesStore = ChatFilesStore(),
        size: Long = 5L
    ): ChatViewModel {
        File(directory, fileId).writeText("hello")
        val chat = ChatFile(fileId, "one.txt", size)
        store.conversation = Conversation(queued = listOf(QueuedMessage("", listOf(chat))))
        return makeChatFilesViewModel(transport, store, diskFiles(directory, fileId))
    }

    @Test
    fun addFilesCopiesSourcesIntoDraft() = runTest {
        val directory = temporaryFolder.newFolder()
        val ids = listOf("1".repeat(32), "2".repeat(32))
        val files = diskFiles(directory, ids[0], ids[1])
        val viewModel = makeChatFilesViewModel(ChatFilesTransport(), ChatFilesStore(), files)
        runCurrent()

        viewModel.addFiles(listOf(fileSource("one.txt", "one"), fileSource("two.txt", "two")))

        assertEquals(true, viewModel.state.value.addingFiles)
        runCurrent()
        assertEquals(false, viewModel.state.value.addingFiles)
        assertEquals(
            listOf(
                ChatFile(ids[0], "one.txt", 3L),
                ChatFile(ids[1], "two.txt", 3L)
            ),
            viewModel.state.value.draftFiles
        )
        assertEquals("one", File(directory, ids[0]).readText())
        assertEquals("two", File(directory, ids[1]).readText())
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun removeDraftFileDeletesCopy() = runTest {
        val directory = temporaryFolder.newFolder()
        val id = "1".repeat(32)
        val files = diskFiles(directory, id)
        val viewModel = makeChatFilesViewModel(ChatFilesTransport(), ChatFilesStore(), files)
        runCurrent()
        viewModel.addFiles(listOf(fileSource("one.txt", "one")))
        runCurrent()
        assertEquals(listOf(ChatFile(id, "one.txt", 3L)), viewModel.state.value.draftFiles)

        viewModel.removeDraftFile(id)

        assertEquals(emptyList<ChatFile>(), viewModel.state.value.draftFiles)
        runCurrent()
        assertEquals(false, File(directory, id).exists())
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun sendWithOnlyFilesUploadsThenPostsChat() = runTest {
        val directory = temporaryFolder.newFolder()
        val fileId = "1".repeat(32)
        val files = diskFiles(directory, fileId)
        val transport = chatFilesTransport(ApiResult.Success("uploaded"), ApiResult.Success("{\"job_id\":\"$jobId\"}"))
        val store = ChatFilesStore()
        val viewModel = makeChatFilesViewModel(transport, store, files)
        runCurrent()
        viewModel.addFiles(listOf(fileSource("one.txt", "hello")))
        runCurrent()

        viewModel.send()
        runCurrent()

        val chat = ChatFile(fileId, "one.txt", 5L)
        assertEquals(listOf(QueuedMessage("", listOf(chat))), store.saves[0].queued)
        assertEquals(emptyList<ChatFile>(), viewModel.state.value.draftFiles)
        assertEquals(
            listOf("/v1/files/$fileId?offset=0", "/v1/chat/bot-coder"),
            transport.requests.take(2).map { it.path }
        )
        assertEquals("hello", transport.requests[0].body.decodeToString())
        assertEquals(
            "{\"message\":\"\",\"new_conversation\":false,\"message_id\":\"${"a".repeat(32)}\",\"files\":[{\"id\":\"$fileId\",\"name\":\"one.txt\",\"size\":5}]}",
            transport.requests[1].body.decodeToString()
        )
        assertEquals(listOf(ChatMessage(Author.USER, "", files = listOf(chat))), viewModel.state.value.conversation.messages)
        assertEquals(false, File(directory, fileId).exists())
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun sendTextWithoutFilesOmitsFilesField() = runTest {
        val transport = chatFilesTransport(ApiResult.Success("{\"job_id\":\"$jobId\"}"))
        val viewModel = makeChatFilesViewModel(
            transport, ChatFilesStore(), diskFiles(temporaryFolder.newFolder())
        )
        runCurrent()
        viewModel.setDraft("hello")
        viewModel.send()
        runCurrent()

        val post = transport.requests.first { it.path == "/v1/chat/bot-coder" }
        val body = post.body.decodeToString()
        assertEquals(
            "{\"message\":\"hello\",\"new_conversation\":false,\"message_id\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"}",
            body
        )
        assertEquals(false, body.contains("\"files\""))
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun addFilesMapsFailuresAndEnforcesFiveFileLimit() = runTest {
        val cases = listOf(
            AddedFile.TooLarge to ChatError.FILE_TOO_LARGE,
            AddedFile.Empty to ChatError.FILE_EMPTY,
            AddedFile.Failed to ChatError.FILE_FAILED
        )
        cases.forEach { (added, error) ->
            val files = ChatFilesFakeOutgoingFiles { added }
            val viewModel = makeChatFilesViewModel(ChatFilesTransport(), ChatFilesStore(), files)
            runCurrent()
            viewModel.addFiles(listOf(fileSource("bad.txt", "x")))
            runCurrent()
            assertEquals(error, viewModel.state.value.error)
            assertEquals(emptyList<ChatFile>(), viewModel.state.value.draftFiles)
            viewModel.viewModelScope.cancel()
        }
        val files = ChatFilesFakeOutgoingFiles { source ->
            AddedFile.Ready(ChatFile(source.name().repeat(32), source.name(), 1L))
        }
        val viewModel = makeChatFilesViewModel(ChatFilesTransport(), ChatFilesStore(), files)
        runCurrent()
        viewModel.addFiles((0..5).map { fileSource(it.toString(), "x") })
        runCurrent()
        assertEquals(listOf("0", "1", "2", "3", "4"), files.added.map { it.name() })
        assertEquals(listOf("0", "1", "2", "3", "4"), viewModel.state.value.draftFiles.map { it.name })
        assertEquals(ChatError.TOO_MANY_FILES, viewModel.state.value.error)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun overlappingAddFilesKeepAddingFilesAndSendBlocked() = runTest {
        val firstStarted = CompletableDeferred<Unit>()
        val releaseFirst = CompletableDeferred<Unit>()
        val secondStarted = CompletableDeferred<Unit>()
        val releaseSecond = CompletableDeferred<Unit>()
        var calls = 0
        val files = ChatFilesFakeOutgoingFiles { source ->
            calls += 1
            when (calls) {
                1 -> {
                    firstStarted.complete(Unit)
                    releaseFirst.await()
                }
                2 -> {
                    secondStarted.complete(Unit)
                    releaseSecond.await()
                }
                else -> error("Unexpected add")
            }
            AddedFile.Ready(ChatFile(source.name().repeat(32), source.name(), 1L))
        }
        val transport = ChatFilesTransport()
        val viewModel = makeChatFilesViewModel(transport, ChatFilesStore(), files)
        runCurrent()
        viewModel.addFiles(listOf(fileSource("0", "x")))
        runCurrent()
        assertEquals(true, firstStarted.isCompleted)
        viewModel.addFiles(listOf(fileSource("1", "x")))
        runCurrent()
        releaseFirst.complete(Unit)
        runCurrent()
        assertEquals(true, secondStarted.isCompleted)
        assertEquals(true, viewModel.state.value.addingFiles)
        viewModel.setDraft("hello")
        viewModel.send()
        runCurrent()
        assertEquals(0, transport.requests.size)
        assertEquals(emptyList<QueuedMessage>(), viewModel.state.value.conversation.queued)
        assertEquals("hello", viewModel.state.value.draft)
        releaseSecond.complete(Unit)
        runCurrent()
        assertEquals(false, viewModel.state.value.addingFiles)
        assertEquals(listOf("0", "1"), viewModel.state.value.draftFiles.map { it.name })
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun removeQueuedDeletesFilesAfterSave() = runTest {
        val directory = temporaryFolder.newFolder()
        val fileId = "1".repeat(32)
        File(directory, fileId).writeText("hello")
        val chat = ChatFile(fileId, "one.txt", 5L)
        val store = ChatFilesStore(
            Conversation(
                pendingJobId = jobId,
                queued = listOf(QueuedMessage("first"), QueuedMessage("", listOf(chat)))
            )
        )
        val transport = ChatFilesTransport()
        transport.defaultResult = ApiResult.Refused(401, "")
        val viewModel = makeChatFilesViewModel(transport, store, diskFiles(directory, fileId))
        runCurrent()
        viewModel.removeQueued(1)
        runCurrent()
        assertEquals(listOf(QueuedMessage("first")), viewModel.state.value.conversation.queued)
        assertEquals(false, File(directory, fileId).exists())
        assertEquals(viewModel.state.value.conversation, store.conversation)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun restoredQueueRetriesOfflineAndUnknownFile() = runTest {
        val directory = temporaryFolder.newFolder()
        val fileId = "1".repeat(32)
        val transport = chatFilesTransport(ApiResult.Offline, ApiResult.Success("uploaded"), ApiResult.Success("{\"job_id\":\"$jobId\"}"))
        val store = ChatFilesStore()
        val viewModel = restoredFileViewModel(directory, fileId, transport, store)
        runCurrent()
        assertEquals(1, transport.requests.size)
        assertEquals(true, viewModel.state.value.offline)
        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(
            listOf("/v1/files/$fileId?offset=0", "/v1/files/$fileId?offset=0", "/v1/chat/bot-coder", "/v1/chat/bot-coder/$jobId"),
            transport.requests.map { it.path }
        )
        assertEquals("a".repeat(32), store.saves[0].outgoingId)
        assertEquals(false, File(directory, fileId).exists())
        viewModel.viewModelScope.cancel()

        val offlineDirectory = temporaryFolder.newFolder()
        val offlineId = "6".repeat(32)
        val offlineTransport = chatFilesTransport(ApiResult.Success("uploaded"), ApiResult.Offline, ApiResult.Success("uploaded"), ApiResult.Success("{\"job_id\":\"$jobId\"}"))
        val offlineViewModel = restoredFileViewModel(offlineDirectory, offlineId, offlineTransport)
        runCurrent()
        assertEquals(true, offlineViewModel.state.value.offline)
        advanceTimeBy(3_000)
        runCurrent()
        val chatBodies = offlineTransport.requests
            .filter { it.path == "/v1/chat/bot-coder" }
            .map { it.body.decodeToString() }
        val expectedChatBody = "{\"message\":\"\",\"new_conversation\":false,\"message_id\":\"${"a".repeat(32)}\",\"files\":[{\"id\":\"$offlineId\",\"name\":\"one.txt\",\"size\":5}]}"
        assertEquals(listOf(expectedChatBody, expectedChatBody), chatBodies)
        assertEquals(false, File(offlineDirectory, offlineId).exists())
        offlineViewModel.viewModelScope.cancel()

        val retryDirectory = temporaryFolder.newFolder()
        val retryId = "2".repeat(32)
        val retryTransport = chatFilesTransport(
            ApiResult.Success("uploaded"), ApiResult.Refused(404, "unknown file"),
            ApiResult.Success("uploaded"), ApiResult.Success("{\"job_id\":\"$jobId\"}")
        )
        val retryViewModel = restoredFileViewModel(retryDirectory, retryId, retryTransport)
        runCurrent()
        assertEquals(listOf("/v1/files/$retryId?offset=0", "/v1/chat/bot-coder"), retryTransport.requests.map { it.path })
        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(
            listOf("/v1/files/$retryId?offset=0", "/v1/chat/bot-coder", "/v1/files/$retryId?offset=0", "/v1/chat/bot-coder", "/v1/chat/bot-coder/$jobId"),
            retryTransport.requests.map { it.path }
        )
        assertEquals(retryTransport.requests[1].body.decodeToString(), retryTransport.requests[3].body.decodeToString())
        assertEquals(false, File(retryDirectory, retryId).exists())
        retryViewModel.viewModelScope.cancel()
    }

    @Test
    fun missingOrRefusedFileStopsWithError() = runTest {
        val directory = temporaryFolder.newFolder()
        val fileId = "3".repeat(32)
        val transport = ChatFilesTransport()
        val viewModel = restoredFileViewModel(directory, fileId, transport, size = 6L)
        File(directory, fileId).delete()
        runCurrent()
        assertEquals(ChatError.FILE_FAILED, viewModel.state.value.error)
        assertEquals(0, transport.requests.size)
        assertEquals(false, File(directory, fileId).exists())
        viewModel.viewModelScope.cancel()

        val refusedDirectory = temporaryFolder.newFolder()
        val refusedId = "4".repeat(32)
        val refusedTransport = ChatFilesTransport()
        refusedTransport.responses += ApiResult.Refused(413, "too large")
        val refusedViewModel = restoredFileViewModel(refusedDirectory, refusedId, refusedTransport)
        runCurrent()
        assertEquals(ChatError.FILE_TOO_LARGE, refusedViewModel.state.value.error)
        assertEquals(listOf("/v1/files/$refusedId?offset=0"), refusedTransport.requests.map { it.path })
        assertEquals(true, File(refusedDirectory, refusedId).exists())
        refusedViewModel.viewModelScope.cancel()
    }

    @Test
    fun failedConversationSaveKeepsFileCopy() = runTest {
        val directory = temporaryFolder.newFolder()
        val fileId = "5".repeat(32)
        val store = ChatFilesStore()
        store.failSaveAt = 2
        val transport = ChatFilesTransport()
        transport.responses += ApiResult.Success("uploaded")
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        val viewModel = restoredFileViewModel(directory, fileId, transport, store)
        runCurrent()
        val chat = ChatFile(fileId, "one.txt", 5L)
        assertEquals(ChatError.SERVER, viewModel.state.value.error)
        assertEquals(listOf(chat), viewModel.state.value.conversation.messages.single().files)
        assertEquals(listOf(QueuedMessage("", listOf(chat))), store.conversation.queued)
        assertEquals(true, File(directory, fileId).exists())
        viewModel.viewModelScope.cancel()
    }
}
