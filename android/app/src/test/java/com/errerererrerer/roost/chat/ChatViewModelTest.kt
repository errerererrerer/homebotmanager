package com.errerererrerer.roost.chat
import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.http.SignedClient
import com.errerererrerer.roost.http.Transport
import com.errerererrerer.roost.security.FakeSigningKeys
import com.errerererrerer.roost.security.KeyRole
import com.errerererrerer.roost.security.RequestSigner
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.coroutines.flow.toList
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Test
private data class ChatTestRequest(
    val method: String,
    val path: String,
    val headers: Map<String, String>,
    val body: ByteArray
)
private class ChatTestTransport : Transport {
    val requests = mutableListOf<ChatTestRequest>()
    val responses = ArrayDeque<ApiResult>()
    var defaultResult: ApiResult = ApiResult.Offline
    var pending: CompletableDeferred<ApiResult>? = null

    override suspend fun send(
        method: String,
        path: String,
        headers: Map<String, String>,
        body: ByteArray
    ): ApiResult {
        requests += ChatTestRequest(method, path, headers, body)
        pending?.let { return it.await() }
        return if (responses.isEmpty()) defaultResult else responses.removeFirst()
    }
}
private fun ChatTestTransport.assertRequests(vararg expected: String) {
    assertEquals(expected.toList(), requests.map { "${it.method} ${it.path}" })
}
private fun remoteMessage(author: String, text: String, time: Long = 1L): String =
    "{\"author\":\"$author\",\"text\":\"$text\",\"time\":$time}"
private fun remoteBody(lastId: Long, more: Boolean, vararg messages: String): String =
    "{\"messages\":[${messages.joinToString(",")}],\"last_id\":$lastId,\"more\":$more}"
private class ChatTestStore(
    var conversation: Conversation = Conversation()
) : ChatStore {
    val saves = mutableListOf<Conversation>()
    var loadPending: CompletableDeferred<Conversation>? = null
    var saveFailure: Throwable? = null
    var failSaveAt: Int? = null
    var saveGate: CompletableDeferred<Unit>? = null

    override suspend fun load(bot: String): Conversation = loadPending?.await() ?: conversation

    override suspend fun save(bot: String, conversation: Conversation) {
        saves += conversation
        saveGate?.await()
        if (failSaveAt == saves.size) throw IllegalStateException("commit failed")
        saveFailure?.let { throw it }
        this.conversation = conversation
    }

    override suspend fun clear() {
        conversation = Conversation()
    }
}
private suspend fun TestScope.makeChatViewModel(
    transport: ChatTestTransport,
    store: ChatTestStore = ChatTestStore(),
    newMessageId: () -> String = { "a".repeat(32) }
): ChatViewModel {
    val keys = FakeSigningKeys()
    keys.create(KeyRole.DEVICE)
    val client = SignedClient(
        transport,
        RequestSigner("device-id", { 1700000000L }, { "0123456789abcdef" }),
        keys,
        StandardTestDispatcher(testScheduler)
    )
    val files = object : OutgoingFiles {
        override suspend fun add(source: FileSource): AddedFile = error("Unexpected add")
        override suspend fun read(id: String, offset: Long, limit: Int): ByteArray? =
            error("Unexpected read")
        override suspend fun delete(id: String): Unit = error("Unexpected delete")
        override suspend fun clear(): Unit = error("Unexpected clear")
    }
    return ChatViewModel("bot-coder", client, store, files, newMessageId)
}
@OptIn(ExperimentalCoroutinesApi::class)
class ChatViewModelTest {
    private val jobId = "0123456789abcdef0123456789abcdef"

    private fun TestScope.useChatTestMain() {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
    }

    @After
    fun resetChatMainDispatcher() {
        Dispatchers.resetMain()
    }
    @Test
    fun sendQueuesMessageBeforeFirstPost() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val pending = CompletableDeferred<ApiResult>()
        transport.pending = pending
        val store = ChatTestStore()
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        viewModel.setDraft("  hello  ")

        viewModel.send()
        runCurrent()

        val queued = viewModel.state.value.conversation.queued
        val draft = viewModel.state.value.draft
        pending.complete(ApiResult.Refused(401, ""))
        runCurrent()
        viewModel.viewModelScope.cancel()
        assertEquals(listOf(QueuedMessage("hello")), queued)
        assertEquals("", draft)
    }

    @Test
    fun transientPostFailuresRetryWithSameMessageId() = runTest {
        useChatTestMain()
        val messageId = "a".repeat(32)
        data class Case(
            val response: ApiResult,
            val error: ChatError?,
            val offline: Boolean,
            val failures: Int = 1
        )
        val cases = listOf(
            Case(ApiResult.Offline, null, true, 3),
            Case(ApiResult.Refused(500, ""), ChatError.SERVER, false),
            Case(ApiResult.Refused(503, "state unknown"), ChatError.STATE_UNKNOWN, false),
            Case(ApiResult.Refused(409, "group is running"), ChatError.GROUP_RUNNING, false),
            Case(ApiResult.Refused(409, "busy"), ChatError.BOT_BUSY, false),
            Case(ApiResult.Refused(429, ""), ChatError.SERVER, false),
            Case(ApiResult.Success("not JSON"), ChatError.SERVER, false)
        )

        cases.forEach { case ->
            val transport = ChatTestTransport()
            repeat(case.failures) { transport.responses += case.response }
            transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
            transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"answer\"}")
            val viewModel = makeChatViewModel(transport)
            runCurrent()
            viewModel.setDraft("hello")
            viewModel.send()
            runCurrent()
            val afterFirst = viewModel.state.value

            repeat(case.failures) {
                advanceTimeBy(3_000)
                runCurrent()
            }
            val requests = transport.requests.toList()
            val finalState = viewModel.state.value
            viewModel.viewModelScope.cancel()
            runCurrent()
            val expectedBody =
                "{\"message\":\"hello\",\"new_conversation\":false,\"message_id\":\"$messageId\"}"
            assertEquals(case.error, afterFirst.error)
            assertEquals(case.offline, afterFirst.offline)
            assertEquals(true, afterFirst.sending)
            assertEquals(listOf(QueuedMessage("hello")), afterFirst.conversation.queued)
            assertEquals(messageId, afterFirst.conversation.outgoingId)
            assertEquals(case.failures + 2, requests.size)
            requests.take(case.failures + 1).forEach {
                assertEquals(expectedBody, it.body.decodeToString())
            }
            assertEquals("/v1/chat/bot-coder/$jobId", requests[case.failures + 1].path)
            assertEquals(emptyList<QueuedMessage>(), finalState.conversation.queued)
            assertEquals(null, finalState.conversation.pendingJobId)
            assertEquals(listOf("hello", "answer"), finalState.conversation.messages.map { it.text })
            assertEquals(null, finalState.error)
            assertEquals(false, finalState.offline)
            assertEquals(false, finalState.sending)
        }
    }

    @Test
    fun fullFlowPollsEveryThreeSecondsAndSavesConversation() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        transport.responses += ApiResult.Success("{\"status\":\"waiting\"}")
        transport.responses += ApiResult.Success("{\"status\":\"waiting\"}")
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"answer\"}")
        val store = ChatTestStore()
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        viewModel.setDraft("  hello  ")
        viewModel.send()
        runCurrent()
        viewModel.send()
        viewModel.newConversation()
        assertEquals(2, transport.requests.size)
        val post = transport.requests[0]
        assertEquals("POST", post.method)
        assertEquals("/v1/chat/bot-coder", post.path)
        assertEquals(
            "{\"message\":\"hello\",\"new_conversation\":false,\"message_id\":\"${"a".repeat(32)}\"}",
            post.body.decodeToString()
        )
        assertEquals("/v1/chat/bot-coder/$jobId", transport.requests[1].path)
        assertEquals("hello", viewModel.state.value.conversation.messages.single().text)
        assertEquals("", viewModel.state.value.draft)
        assertEquals(jobId, viewModel.state.value.conversation.pendingJobId)
        assertEquals(true, viewModel.state.value.sending)
        assertEquals("a".repeat(32), store.saves[1].outgoingId)
        assertEquals(viewModel.state.value.conversation, store.saves.last())

        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(3, transport.requests.size)
        advanceTimeBy(3_000)
        runCurrent()

        assertEquals(4, transport.requests.size)
        assertEquals(
            Conversation(
                messages = listOf(
                    ChatMessage(Author.USER, "hello", jobId = jobId),
                    ChatMessage(Author.BOT, "answer", jobId = jobId)
                ),
                unread = 1
            ),
            viewModel.state.value.conversation
        )
        assertEquals(false, viewModel.state.value.sending)
        assertEquals(viewModel.state.value.conversation, store.saves.last())
        viewModel.viewModelScope.cancel()
    }
    @Test
    fun invalidMessagesDoNotSend() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val viewModel = makeChatViewModel(transport)
        runCurrent()
        viewModel.setDraft("   ")
        viewModel.send()
        runCurrent()
        assertEquals(ChatError.EMPTY, viewModel.state.value.error)
        assertEquals("   ", viewModel.state.value.draft)
        viewModel.setDraft("x")
        assertEquals(null, viewModel.state.value.error)

        val tooLong = "x".repeat(8_001)
        viewModel.setDraft(tooLong)
        viewModel.send()
        runCurrent()
        assertEquals(ChatError.TOO_LONG, viewModel.state.value.error)
        assertEquals(tooLong, viewModel.state.value.draft)
        assertEquals(0, transport.requests.size)
        viewModel.viewModelScope.cancel()
    }
    @Test
    fun fatalRefusalsStopWithQueuedMessage() = runTest {
        useChatTestMain()
        val cases = listOf(
            ApiResult.Refused(401, "") to ChatError.UNPAIRED,
            ApiResult.Refused(404, "gone") to ChatError.SERVER,
            ApiResult.Refused(422, "invalid") to ChatError.SERVER,
            ApiResult.Refused(0, "signing failed") to ChatError.SERVER
        )

        cases.forEach { (response, expectedError) ->
            val transport = ChatTestTransport()
            transport.defaultResult = response
            val viewModel = makeChatViewModel(transport)
            runCurrent()
            viewModel.setDraft("  hello  ")

            viewModel.send()
            runCurrent()

            assertEquals(expectedError, viewModel.state.value.error)
            assertEquals("", viewModel.state.value.draft)
            assertEquals(false, viewModel.state.value.sending)
            assertEquals(false, viewModel.state.value.offline)
            assertEquals(listOf(QueuedMessage("hello")), viewModel.state.value.conversation.queued)
            assertEquals("a".repeat(32), viewModel.state.value.conversation.outgoingId)
            assertEquals(1, transport.requests.size)
            viewModel.send()
            runCurrent()
            assertEquals(2, transport.requests.size)
            assertEquals(false, viewModel.state.value.sending)
            viewModel.viewModelScope.cancel()
        }
    }
    @Test
    fun pollingFailuresMapAndPersist() = runTest {
        useChatTestMain()
        data class Case(
            val response: ApiResult,
            val error: ChatError,
            val detail: String?,
            val clearsPending: Boolean
        )
        val cases = listOf(
            Case(
                ApiResult.Success("{\"status\":\"failed\",\"detail\":\"bot failed\"}"),
                ChatError.BOT_FAILED,
                "bot failed",
                true
            ),
            Case(ApiResult.Refused(404, "gone"), ChatError.FORGOTTEN, "gone", true),
            Case(ApiResult.Refused(401, ""), ChatError.UNPAIRED, null, false),
            Case(ApiResult.Refused(500, ""), ChatError.SERVER, null, false),
            Case(ApiResult.Success("not JSON"), ChatError.SERVER, null, false)
        )

        cases.forEach { case ->
            val transport = ChatTestTransport()
            transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
            transport.responses += case.response
            val store = ChatTestStore()
            val viewModel = makeChatViewModel(transport, store)
            runCurrent()
            viewModel.setDraft("hello")

            viewModel.send()
            runCurrent()

            assertEquals(case.error, viewModel.state.value.error)
            assertEquals(case.detail, viewModel.state.value.detail)
            assertEquals(
                if (case.clearsPending) null else jobId,
                viewModel.state.value.conversation.pendingJobId
            )
            assertEquals(if (case.clearsPending) 4 else 3, store.saves.size)
            assertEquals(viewModel.state.value.conversation, store.saves.last())
            viewModel.viewModelScope.cancel()
        }
    }
    @Test
    fun pollingOfflineClearsOnNextResponse() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        transport.responses += ApiResult.Offline
        transport.responses += ApiResult.Success("{\"status\":\"waiting\"}")
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"answer\"}")
        val viewModel = makeChatViewModel(transport)
        runCurrent()
        viewModel.setDraft("hello")

        viewModel.send()
        runCurrent()
        assertEquals(true, viewModel.state.value.offline)
        assertEquals(true, viewModel.state.value.sending)

        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(false, viewModel.state.value.offline)
        advanceTimeBy(3_000)
        runCurrent()
        assertEquals(false, viewModel.state.value.offline)
        assertEquals(null, viewModel.state.value.error)
        viewModel.viewModelScope.cancel()
    }
    @Test
    fun loadedPendingJobIsRequestedImmediately() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"answer\"}")
        val store = ChatTestStore(Conversation(pendingJobId = jobId))
        val viewModel = makeChatViewModel(transport, store)

        runCurrent()

        assertEquals(1, transport.requests.size)
        assertEquals("GET", transport.requests.single().method)
        assertEquals("/v1/chat/bot-coder/$jobId", transport.requests.single().path)
        assertEquals(null, viewModel.state.value.conversation.pendingJobId)
        assertEquals(ChatMessage(Author.BOT, "answer", jobId = jobId), viewModel.state.value.conversation.messages.single())
        assertEquals(viewModel.state.value.conversation, store.saves.single())
        viewModel.viewModelScope.cancel()
    }
    @Test
    fun pollingContinuesAfterTenMinutes() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        transport.defaultResult = ApiResult.Success("{\"status\":\"waiting\"}")
        val viewModel = makeChatViewModel(transport)
        runCurrent()
        viewModel.setDraft("hello")
        viewModel.send()
        runCurrent()

        advanceTimeBy(600_000)
        runCurrent()

        assertEquals(202, transport.requests.size)
        viewModel.viewModelScope.cancel()
        runCurrent()
        assertEquals(202, transport.requests.size)
    }
    @Test
    fun newConversationAppliesOnlyToNextMessage() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"one\"}")
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"two\"}")
        val store = ChatTestStore()
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        viewModel.newConversation()
        runCurrent()
        assertEquals(Conversation(startNew = true), viewModel.state.value.conversation)
        assertEquals(1, store.saves.size)

        viewModel.setDraft("first")
        viewModel.send()
        runCurrent()
        assertEquals(
            "{\"message\":\"first\",\"new_conversation\":true,\"message_id\":\"${"a".repeat(32)}\"}",
            transport.requests[0].body.decodeToString()
        )
        viewModel.setDraft("second")
        viewModel.send()
        runCurrent()
        assertEquals(
            "{\"message\":\"second\",\"new_conversation\":false,\"message_id\":\"${"a".repeat(32)}\"}",
            transport.requests[2].body.decodeToString()
        )
        assertEquals(false, viewModel.state.value.conversation.startNew)
        viewModel.viewModelScope.cancel()
    }
    @Test
    fun queuedMessagesAreSentInOrderAfterEachAnswer() = runTest {
        useChatTestMain()
        val secondJobId = "1".repeat(32)
        val thirdJobId = "2".repeat(32)
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        transport.responses += ApiResult.Success("{\"status\":\"waiting\"}")
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"one\"}")
        transport.responses += ApiResult.Success("{\"job_id\":\"$secondJobId\"}")
        transport.responses += ApiResult.Success("{\"status\":\"waiting\"}")
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"two\"}")
        transport.responses += ApiResult.Success("{\"job_id\":\"$thirdJobId\"}")
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"three\"}")
        val store = ChatTestStore()
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        viewModel.setDraft("first")
        viewModel.send()
        runCurrent()
        viewModel.setDraft("second")
        viewModel.send()
        viewModel.setDraft("third")
        viewModel.send()
        runCurrent()

        assertEquals(listOf(QueuedMessage("second"), QueuedMessage("third")), viewModel.state.value.conversation.queued)
        assertEquals("", viewModel.state.value.draft)
        assertEquals(2, transport.requests.size)

        advanceTimeBy(3_000)
        runCurrent()

        assertEquals(listOf(QueuedMessage("third")), viewModel.state.value.conversation.queued)
        assertEquals(secondJobId, viewModel.state.value.conversation.pendingJobId)
        assertEquals(listOf("first", "one", "second"), viewModel.state.value.conversation.messages.map { it.text })
        assertEquals(5, transport.requests.size)

        advanceTimeBy(3_000)
        runCurrent()

        assertEquals(emptyList<QueuedMessage>(), viewModel.state.value.conversation.queued)
        assertEquals(null, viewModel.state.value.conversation.pendingJobId)
        assertEquals(false, viewModel.state.value.sending)
        assertEquals(listOf("first", "one", "second", "two", "third", "three"), viewModel.state.value.conversation.messages.map { it.text })
        transport.assertRequests(
            "POST /v1/chat/bot-coder", "GET /v1/chat/bot-coder/$jobId",
            "GET /v1/chat/bot-coder/$jobId", "POST /v1/chat/bot-coder",
            "GET /v1/chat/bot-coder/$secondJobId", "GET /v1/chat/bot-coder/$secondJobId",
            "POST /v1/chat/bot-coder", "GET /v1/chat/bot-coder/$thirdJobId"
        )
        assertEquals(
            "{\"message\":\"second\",\"new_conversation\":false,\"message_id\":\"${"a".repeat(32)}\"}",
            transport.requests[3].body.decodeToString()
        )
        assertEquals(
            "{\"message\":\"third\",\"new_conversation\":false,\"message_id\":\"${"a".repeat(32)}\"}",
            transport.requests[6].body.decodeToString()
        )
        assertEquals(viewModel.state.value.conversation, store.saves.last())
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun failedAndForgottenJobsContinueQueuedMessages() = runTest {
        useChatTestMain()
        val nextJobId = "1".repeat(32)
        val terminalResponses = listOf(
            ApiResult.Success("{\"status\":\"failed\",\"detail\":\"bot failed\"}"),
            ApiResult.Refused(404, "gone")
        )

        terminalResponses.forEach { terminal ->
            val transport = ChatTestTransport()
            transport.responses += terminal
            transport.responses += ApiResult.Success("{\"job_id\":\"$nextJobId\"}")
            transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"answer\"}")
            val store = ChatTestStore(
                Conversation(pendingJobId = jobId, queued = listOf(QueuedMessage("next")))
            )
            val viewModel = makeChatViewModel(transport, store)
            runCurrent()

            assertEquals(emptyList<QueuedMessage>(), viewModel.state.value.conversation.queued)
            assertEquals(null, viewModel.state.value.conversation.pendingJobId)
            assertEquals(listOf("next", "answer"), viewModel.state.value.conversation.messages.map { it.text })
            transport.assertRequests(
                "GET /v1/chat/bot-coder/$jobId", "POST /v1/chat/bot-coder",
                "GET /v1/chat/bot-coder/$nextJobId"
            )
            assertEquals(viewModel.state.value.conversation, store.saves.last())
            viewModel.viewModelScope.cancel()
        }
    }

    @Test
    fun offlineQueueRetriesInOrderWithDifferentMessageIds() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Offline
        transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"one\"}")
        transport.defaultResult = ApiResult.Offline
        val messageIds = listOf("a".repeat(32), "b".repeat(32)).iterator()
        val store = ChatTestStore()
        val viewModel = makeChatViewModel(transport, store) { messageIds.next() }
        runCurrent()
        viewModel.setDraft("first")
        viewModel.send()
        runCurrent()
        viewModel.setDraft("second")
        viewModel.send()
        runCurrent()

        advanceTimeBy(3_000)
        runCurrent()

        val requests = transport.requests.toList()
        val state = viewModel.state.value
        viewModel.viewModelScope.cancel()
        runCurrent()
        val firstBody =
            "{\"message\":\"first\",\"new_conversation\":false,\"message_id\":\"${"a".repeat(32)}\"}"
        val secondBody =
            "{\"message\":\"second\",\"new_conversation\":false,\"message_id\":\"${"b".repeat(32)}\"}"
        assertEquals(4, requests.size)
        assertEquals(firstBody, requests[0].body.decodeToString())
        assertEquals(firstBody, requests[1].body.decodeToString())
        assertEquals(secondBody, requests[3].body.decodeToString())
        assertEquals(listOf(QueuedMessage("second")), state.conversation.queued)
        assertEquals("b".repeat(32), state.conversation.outgoingId)
        assertEquals(null, state.conversation.pendingJobId)
        assertEquals(listOf("first", "one"), state.conversation.messages.map { it.text })
        assertEquals(true, state.sending)
        assertEquals(true, state.offline)
        assertEquals(null, state.error)
        assertEquals(state.conversation, store.saves.last())
    }

    @Test
    fun sendWithTextAppendsAndStartsExistingQueue() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.defaultResult = ApiResult.Offline
        val store = ChatTestStore(Conversation(queued = listOf(QueuedMessage("first"))))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        viewModel.setDraft("  second  ")

        viewModel.send()
        runCurrent()

        assertEquals(listOf(QueuedMessage("first"), QueuedMessage("second")), viewModel.state.value.conversation.queued)
        assertEquals("", viewModel.state.value.draft)
        assertEquals(null, viewModel.state.value.error)
        assertEquals(true, viewModel.state.value.offline)
        assertEquals(true, viewModel.state.value.sending)
        assertEquals(1, transport.requests.size)
        assertEquals(
            "{\"message\":\"first\",\"new_conversation\":false,\"message_id\":\"${"a".repeat(32)}\"}",
            transport.requests.single().body.decodeToString()
        )
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun removeQueuedProtectsOnlyTheMessageBeingPosted() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val pending = CompletableDeferred<ApiResult>()
        transport.pending = pending
        val store = ChatTestStore(Conversation(queued = listOf(QueuedMessage("first"), QueuedMessage("second"))))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        viewModel.send()
        runCurrent()

        viewModel.removeQueued(0)
        runCurrent()
        assertEquals(listOf(QueuedMessage("first"), QueuedMessage("second")), viewModel.state.value.conversation.queued)
        viewModel.removeQueued(1)
        runCurrent()
        assertEquals(listOf(QueuedMessage("first")), viewModel.state.value.conversation.queued)

        pending.complete(ApiResult.Offline)
        runCurrent()
        assertEquals(listOf(QueuedMessage("first")), viewModel.state.value.conversation.queued)
        assertEquals("a".repeat(32), viewModel.state.value.conversation.outgoingId)
        assertEquals(null, viewModel.state.value.error)
        assertEquals(true, viewModel.state.value.offline)
        assertEquals(true, viewModel.state.value.sending)

        viewModel.removeQueued(0)
        runCurrent()
        assertEquals(emptyList<QueuedMessage>(), viewModel.state.value.conversation.queued)
        assertEquals(null, viewModel.state.value.conversation.outgoingId)
        assertEquals(null, viewModel.state.value.error)
        assertEquals(false, viewModel.state.value.offline)
        assertEquals(false, viewModel.state.value.sending)
        assertEquals(1, transport.requests.size)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun emptyDraftResumesPendingJobPolling() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Refused(500, "")
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"answer\"}")
        val store = ChatTestStore(Conversation(pendingJobId = jobId))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        assertEquals(false, viewModel.state.value.sending)
        assertEquals(jobId, viewModel.state.value.conversation.pendingJobId)
        assertEquals(1, transport.requests.size)

        viewModel.send()
        runCurrent()

        transport.assertRequests(
            "GET /v1/chat/bot-coder/$jobId", "GET /v1/chat/bot-coder/$jobId"
        )
        assertEquals(null, viewModel.state.value.conversation.pendingJobId)
        assertEquals(listOf(ChatMessage(Author.BOT, "answer", jobId = jobId)), viewModel.state.value.conversation.messages)
        assertEquals(null, viewModel.state.value.error)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun sendAfterPollingErrorWaitsForPendingJob() = runTest {
        useChatTestMain()
        val nextJobId = "1".repeat(32)
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Refused(500, "")
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"old answer\"}")
        transport.responses += ApiResult.Success("{\"job_id\":\"$nextJobId\"}")
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"new answer\"}")
        val store = ChatTestStore(Conversation(pendingJobId = jobId))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        assertEquals(false, viewModel.state.value.sending)
        assertEquals(jobId, viewModel.state.value.conversation.pendingJobId)

        viewModel.setDraft("next")
        viewModel.send()
        runCurrent()

        assertEquals(emptyList<QueuedMessage>(), viewModel.state.value.conversation.queued)
        assertEquals(null, viewModel.state.value.conversation.pendingJobId)
        assertEquals("", viewModel.state.value.draft)
        assertEquals(listOf("old answer", "next", "new answer"), viewModel.state.value.conversation.messages.map { it.text })
        transport.assertRequests(
            "GET /v1/chat/bot-coder/$jobId", "GET /v1/chat/bot-coder/$jobId",
            "POST /v1/chat/bot-coder", "GET /v1/chat/bot-coder/$nextJobId"
        )
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun pendingJobKeepsNewMessageQueuedAndBlocksNewConversation() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Refused(500, "")
        transport.responses += ApiResult.Refused(500, "")
        val store = ChatTestStore(Conversation(pendingJobId = jobId))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        viewModel.newConversation()
        runCurrent()
        assertEquals(jobId, viewModel.state.value.conversation.pendingJobId)
        viewModel.setDraft("next")
        viewModel.send()
        runCurrent()
        assertEquals(listOf(QueuedMessage("next")), viewModel.state.value.conversation.queued)
        assertEquals("", viewModel.state.value.draft)
        assertEquals(2, transport.requests.size)
        viewModel.viewModelScope.cancel()
    }
    @Test
    fun saveFailuresStopBeforeAndAfterAcceptance() = runTest {
        useChatTestMain()
        val preTransport = ChatTestTransport()
        val preStore = ChatTestStore()
        preStore.saveFailure = IllegalStateException("commit failed")
        val preViewModel = makeChatViewModel(preTransport, preStore)
        runCurrent()
        preViewModel.setDraft("hello")
        preViewModel.send()
        runCurrent()

        assertEquals(0, preTransport.requests.size)
        assertEquals(ChatError.SERVER, preViewModel.state.value.error)
        assertEquals(listOf(QueuedMessage("hello")), preViewModel.state.value.conversation.queued)
        assertEquals("", preViewModel.state.value.draft)
        assertEquals(false, preViewModel.state.value.sending)
        preViewModel.viewModelScope.cancel()

        val postTransport = ChatTestTransport()
        postTransport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        postTransport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
        postTransport.defaultResult = ApiResult.Refused(401, "")
        val postStore = ChatTestStore()
        postStore.failSaveAt = 3
        val postViewModel = makeChatViewModel(postTransport, postStore)
        runCurrent()
        postViewModel.setDraft("hello")
        postViewModel.send()
        runCurrent()

        assertEquals(1, postTransport.requests.size)
        assertEquals(listOf("hello"), postViewModel.state.value.conversation.messages.map { it.text })
        assertEquals(emptyList<QueuedMessage>(), postViewModel.state.value.conversation.queued)
        assertEquals(jobId, postViewModel.state.value.conversation.pendingJobId)
        assertEquals(null, postViewModel.state.value.conversation.outgoingId)
        assertEquals(ChatError.SERVER, postViewModel.state.value.error)
        assertEquals(false, postViewModel.state.value.sending)
        assertEquals(listOf(QueuedMessage("hello")), postStore.conversation.queued)
        assertEquals("a".repeat(32), postStore.conversation.outgoingId)

        val recreated = makeChatViewModel(postTransport, postStore)
        runCurrent()
        postTransport.assertRequests(
            "POST /v1/chat/bot-coder", "POST /v1/chat/bot-coder",
            "GET /v1/chat/bot-coder/$jobId"
        )
        val expectedBody =
            "{\"message\":\"hello\",\"new_conversation\":false,\"message_id\":\"${"a".repeat(32)}\"}"
        assertEquals(expectedBody, postTransport.requests[0].body.decodeToString())
        assertEquals(expectedBody, postTransport.requests[1].body.decodeToString())
        recreated.viewModelScope.cancel()
        postViewModel.viewModelScope.cancel()
    }
    @Test
    fun removeQueuedDuringPostUsesLatestQueue() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val pending = CompletableDeferred<ApiResult>()
        transport.pending = pending
        val store = ChatTestStore(Conversation(queued = listOf(QueuedMessage("first"), QueuedMessage("second"), QueuedMessage("third"))))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        assertEquals(listOf(QueuedMessage("first"), QueuedMessage("second"), QueuedMessage("third")), viewModel.state.value.conversation.queued)

        viewModel.removeQueued(0)
        runCurrent()
        assertEquals(listOf(QueuedMessage("first"), QueuedMessage("second"), QueuedMessage("third")), viewModel.state.value.conversation.queued)
        viewModel.removeQueued(1)
        runCurrent()
        assertEquals(listOf(QueuedMessage("first"), QueuedMessage("third")), viewModel.state.value.conversation.queued)

        pending.complete(ApiResult.Success("{\"job_id\":\"$jobId\"}"))
        transport.pending = null
        transport.defaultResult = ApiResult.Success("{\"status\":\"waiting\"}")
        runCurrent()
        assertEquals(listOf(QueuedMessage("third")), viewModel.state.value.conversation.queued)
        assertEquals(jobId, viewModel.state.value.conversation.pendingJobId)
        assertEquals(viewModel.state.value.conversation, store.conversation)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun removeQueuedAfterAcceptanceUsesLatestQueue() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val pending = CompletableDeferred<ApiResult>()
        transport.pending = pending
        val store = ChatTestStore(Conversation(queued = listOf(QueuedMessage("first"), QueuedMessage("second"), QueuedMessage("third"))))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        assertEquals(1, transport.requests.size)
        assertEquals("a".repeat(32), store.saves.single().outgoingId)
        val saveGate = CompletableDeferred<Unit>()
        store.saveGate = saveGate

        pending.complete(ApiResult.Success("{\"job_id\":\"$jobId\"}"))
        transport.pending = null
        transport.defaultResult = ApiResult.Success("{\"status\":\"waiting\"}")
        runCurrent()
        assertEquals(listOf(QueuedMessage("second"), QueuedMessage("third")), viewModel.state.value.conversation.queued)
        assertEquals(2, store.saves.size)
        viewModel.removeQueued(0)
        runCurrent()
        assertEquals(listOf(QueuedMessage("third")), viewModel.state.value.conversation.queued)
        saveGate.complete(Unit)
        runCurrent()
        assertEquals(listOf(QueuedMessage("third")), viewModel.state.value.conversation.queued)
        assertEquals(viewModel.state.value.conversation, store.conversation)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun queueLimitRemovalAndPersistenceAreHandled() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.defaultResult = ApiResult.Refused(401, "")
        val queued = (1..20).map { QueuedMessage("message-$it") }
        val store = ChatTestStore(Conversation(queued = queued))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()

        assertEquals(queued, viewModel.state.value.conversation.queued)
        assertEquals(1, transport.requests.size)
        viewModel.setDraft("overflow")
        viewModel.send()
        runCurrent()
        assertEquals(ChatError.QUEUE_FULL, viewModel.state.value.error)
        assertEquals("overflow", viewModel.state.value.draft)
        assertEquals(queued, viewModel.state.value.conversation.queued)

        viewModel.removeQueued(3)
        runCurrent()
        val remaining = queued - QueuedMessage("message-4")
        assertEquals(remaining, viewModel.state.value.conversation.queued)
        assertEquals(remaining, store.saves.last().queued)
        viewModel.removeQueued(-1)
        viewModel.removeQueued(99)
        runCurrent()
        assertEquals(remaining, viewModel.state.value.conversation.queued)

        val recreated = makeChatViewModel(transport, store)
        runCurrent()
        assertEquals(remaining, recreated.state.value.conversation.queued)
        assertEquals(2, transport.requests.size)
        recreated.newConversation()
        runCurrent()
        assertEquals(Conversation(startNew = true), recreated.state.value.conversation)
        assertEquals(Conversation(startNew = true), store.saves.last())
        recreated.viewModelScope.cancel()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun loadingAndBusyActionsQueueSecondMessage() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val store = ChatTestStore()
        val loadPending = CompletableDeferred<Conversation>()
        store.loadPending = loadPending
        val viewModel = makeChatViewModel(transport, store)
        viewModel.setDraft("hello")
        viewModel.send()
        viewModel.newConversation()
        assertEquals(false, viewModel.state.value.loaded)
        assertEquals(Conversation(), viewModel.state.value.conversation)
        assertEquals(0, transport.requests.size)
        loadPending.complete(Conversation())
        runCurrent()
        assertEquals(0, transport.requests.size)

        val pending = CompletableDeferred<ApiResult>()
        transport.pending = pending
        viewModel.setDraft("next")
        viewModel.send()
        viewModel.send()
        viewModel.newConversation()
        runCurrent()
        assertEquals(1, transport.requests.size)
        assertEquals(
            Conversation(queued = listOf(QueuedMessage("next")), outgoingId = "a".repeat(32)),
            viewModel.state.value.conversation
        )
        assertEquals("", viewModel.state.value.draft)
        pending.complete(ApiResult.Refused(500, ""))
        runCurrent()
        assertEquals(ChatError.SERVER, viewModel.state.value.error)
        assertEquals(listOf(QueuedMessage("next")), viewModel.state.value.conversation.queued)
        assertEquals(1, transport.requests.size)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun watchRemoteFetchesImmediatelyThenAfterFiveSeconds() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success(
            "{\"messages\":[{\"author\":\"user\",\"text\":\"from telegram\",\"time\":123}],\"last_id\":7,\"more\":false}"
        )
        transport.responses += ApiResult.Success(
            "{\"messages\":[],\"last_id\":7,\"more\":false}"
        )
        val store = ChatTestStore()
        val viewModel = makeChatViewModel(transport, store)

        val watcher = launch { viewModel.watchRemote() }
        runCurrent()

        transport.assertRequests("GET /v1/history/bot-coder?limit=30")
        assertEquals(7L, viewModel.state.value.conversation.lastRemoteId)
        assertEquals(
            ChatMessage(Author.USER, "from telegram", Origin.TELEGRAM, 123L),
            viewModel.state.value.conversation.messages.single()
        )
        assertEquals(1, store.saves.size)

        advanceTimeBy(4_999)
        runCurrent()
        assertEquals(1, transport.requests.size)
        advanceTimeBy(1)
        runCurrent()
        transport.assertRequests(
            "GET /v1/history/bot-coder?limit=30",
            "GET /v1/history/bot-coder?after=7&limit=50"
        )
        assertEquals(1, store.saves.size)
        watcher.cancel()
        runCurrent()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun newConversationKeepsRemoteCursor() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val store = ChatTestStore(Conversation(lastRemoteId = 9L, unread = 4))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()

        viewModel.newConversation()
        runCurrent()

        assertEquals(
            Conversation(startNew = true, lastRemoteId = 9L),
            viewModel.state.value.conversation
        )
        assertEquals(0, viewModel.state.value.conversation.unread)
        assertEquals(9L, store.saves.last().lastRemoteId)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun watchRemoteFollowsMorePagesImmediatelyAndCapsPassAtTen() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        repeat(10) { index ->
            transport.responses += ApiResult.Success(
                remoteBody(
                    (index + 1).toLong(),
                    true,
                    remoteMessage("bot", "message-$index")
                )
            )
        }
        transport.defaultResult = ApiResult.Offline
        val store = ChatTestStore()
        val viewModel = makeChatViewModel(transport, store)

        val watcher = launch { viewModel.watchRemote() }
        runCurrent()

        val expectedPaths = listOf("GET /v1/history/bot-coder?limit=30") +
            (1 until 10).map { "GET /v1/history/bot-coder?after=$it&limit=50" }
        assertEquals(expectedPaths, transport.requests.map { "${it.method} ${it.path}" })
        assertEquals(10L, viewModel.state.value.conversation.lastRemoteId)
        assertEquals(10, store.saves.size)
        advanceTimeBy(5_000)
        runCurrent()
        assertEquals(11, transport.requests.size)
        watcher.cancel()
        runCurrent()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun remoteFailuresPreserveSendStateAndRetry() = runTest {
        useChatTestMain()
        val failures = listOf(
            ApiResult.Offline,
            ApiResult.Refused(500, "server failure"),
            ApiResult.Success("not JSON")
        )
        failures.forEach { failure ->
            val transport = ChatTestTransport()
            transport.responses += failure
            transport.responses += ApiResult.Success(
                remoteBody(5L, false, remoteMessage("bot", "after retry"))
            )
            val store = ChatTestStore(Conversation(lastRemoteId = 4L))
            val viewModel = makeChatViewModel(transport, store)
            val watcher = launch { viewModel.watchRemote() }
            runCurrent()

            assertEquals(false, viewModel.state.value.offline)
            assertEquals(null, viewModel.state.value.error)
            assertEquals(null, viewModel.state.value.detail)
            assertEquals(4L, viewModel.state.value.conversation.lastRemoteId)
            assertEquals(0, store.saves.size)

            advanceTimeBy(5_000)
            runCurrent()
            assertEquals(5L, viewModel.state.value.conversation.lastRemoteId)
            assertEquals("after retry", viewModel.state.value.conversation.messages.single().text)
            assertEquals(1, store.saves.size)
            transport.assertRequests(
                "GET /v1/history/bot-coder?after=4&limit=50",
                "GET /v1/history/bot-coder?after=4&limit=50"
            )
            watcher.cancel()
            runCurrent()
            viewModel.viewModelScope.cancel()
        }
    }

    @Test
    fun remoteFatalRefusalsStopWatcher() = runTest {
        useChatTestMain()
        listOf(401, 404).forEach { status ->
            val transport = ChatTestTransport()
            transport.defaultResult = ApiResult.Refused(status, "stop")
            val viewModel = makeChatViewModel(transport)
            val watcher = launch { viewModel.watchRemote() }
            runCurrent()

            assertEquals(1, transport.requests.size)
            assertEquals(true, watcher.isCompleted)
            advanceTimeBy(20_000)
            runCurrent()
            assertEquals(1, transport.requests.size)
            viewModel.viewModelScope.cancel()
        }
    }

    @Test
    fun watchRemoteWaitsForConversationLoad() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success(remoteBody(1L, false))
        val store = ChatTestStore()
        val loadPending = CompletableDeferred<Conversation>()
        store.loadPending = loadPending
        val viewModel = makeChatViewModel(transport, store)
        val watcher = launch { viewModel.watchRemote() }
        runCurrent()

        assertEquals(0, transport.requests.size)
        loadPending.complete(Conversation())
        runCurrent()
        assertEquals(1, transport.requests.size)
        watcher.cancel()
        runCurrent()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun concurrentRemoteWatchersDoNotOverlapAndCancellationStopsRequests() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val pending = CompletableDeferred<ApiResult>()
        transport.pending = pending
        val viewModel = makeChatViewModel(transport)
        val first = launch { viewModel.watchRemote() }
        val second = launch { viewModel.watchRemote() }
        runCurrent()

        assertEquals(1, transport.requests.size)
        pending.complete(ApiResult.Success(remoteBody(1L, false)))
        transport.pending = null
        runCurrent()
        assertEquals(1, transport.requests.size)

        first.cancel()
        second.cancel()
        runCurrent()
        advanceTimeBy(20_000)
        runCurrent()
        assertEquals(1, transport.requests.size)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun remoteMessageDuringPendingBotReplyKeepsQueueAndReply() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val postPending = CompletableDeferred<ApiResult>()
        transport.pending = postPending
        val store = ChatTestStore()
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        viewModel.setDraft("hello")
        viewModel.send()
        runCurrent()
        assertEquals(1, transport.requests.size)
        transport.pending = null
        transport.responses += ApiResult.Success(
            remoteBody(8L, false, remoteMessage("user", "telegram"))
        )

        val watcher = launch { viewModel.watchRemote() }
        runCurrent()

        assertEquals(2, transport.requests.size)
        assertEquals(listOf("telegram"), viewModel.state.value.conversation.messages.map { it.text })
        assertEquals(listOf(QueuedMessage("hello")), viewModel.state.value.conversation.queued)
        assertEquals("a".repeat(32), viewModel.state.value.conversation.outgoingId)

        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"answer\"}")
        postPending.complete(ApiResult.Success("{\"job_id\":\"$jobId\"}"))
        runCurrent()
        assertEquals(
            listOf("telegram", "hello", "answer"),
            viewModel.state.value.conversation.messages.map { it.text }
        )
        assertEquals(emptyList<QueuedMessage>(), viewModel.state.value.conversation.queued)
        assertEquals(null, viewModel.state.value.conversation.pendingJobId)
        watcher.cancel()
        runCurrent()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun remoteSaveFailureKeepsMemoryStateAndContinues() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success(
            remoteBody(1L, false, remoteMessage("bot", "one"))
        )
        transport.responses += ApiResult.Success(
            remoteBody(2L, false, remoteMessage("bot", "two"))
        )
        val store = ChatTestStore()
        store.failSaveAt = 1
        val viewModel = makeChatViewModel(transport, store)
        val watcher = launch { viewModel.watchRemote() }
        runCurrent()

        assertEquals(ChatError.SERVER, viewModel.state.value.error)
        assertEquals(1L, viewModel.state.value.conversation.lastRemoteId)
        assertEquals("one", viewModel.state.value.conversation.messages.single().text)
        advanceTimeBy(5_000)
        runCurrent()
        assertEquals(2L, viewModel.state.value.conversation.lastRemoteId)
        assertEquals(
            listOf("one", "two"),
            viewModel.state.value.conversation.messages.map { it.text }
        )
        assertEquals(2, store.saves.size)
        watcher.cancel()
        runCurrent()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun setOpenClearsUnreadAndPersistsOnlyWhenNeeded() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val store = ChatTestStore(Conversation(unread = 2))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()

        viewModel.setOpen(false)
        runCurrent()
        assertEquals(0, store.saves.size)

        viewModel.setOpen(true)
        runCurrent()
        assertEquals(0, viewModel.state.value.conversation.unread)
        assertEquals(1, store.saves.size)
        assertEquals(0, store.saves.single().unread)

        viewModel.setOpen(true)
        runCurrent()
        assertEquals(1, store.saves.size)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun setOpenBeforeLoadClearsUnreadWithOneSave() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val store = ChatTestStore()
        val loadPending = CompletableDeferred<Conversation>()
        store.loadPending = loadPending
        val viewModel = makeChatViewModel(transport, store)

        viewModel.setOpen(true)
        assertEquals(false, viewModel.state.value.loaded)
        loadPending.complete(Conversation(unread = 3))
        runCurrent()

        assertEquals(true, viewModel.state.value.loaded)
        assertEquals(0, viewModel.state.value.conversation.unread)
        assertEquals(1, store.saves.size)
        assertEquals(0, store.saves.single().unread)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun unreadFlowEmitsOnlyChanges() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val store = ChatTestStore(Conversation(unread = 2))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        val values = mutableListOf<Int>()
        val collector = launch { viewModel.unread.toList(values) }
        runCurrent()
        assertEquals(listOf(2), values)

        viewModel.setDraft("changed")
        runCurrent()
        assertEquals(listOf(2), values)

        viewModel.setOpen(true)
        runCurrent()
        assertEquals(listOf(2, 0), values)
        collector.cancel()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun summaryEmitsOnlySummaryChanges() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val first = ChatMessage(Author.USER, "first")
        val last = ChatMessage(Author.BOT, "last")
        val store = ChatTestStore(Conversation(messages = listOf(first, last), unread = 2))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        val values = mutableListOf<ChatSummary>()
        val collector = launch { viewModel.summary.toList(values) }
        runCurrent()
        assertEquals(listOf(ChatSummary(last, 2, true)), values)

        viewModel.setDraft("changed")
        runCurrent()
        assertEquals(listOf(ChatSummary(last, 2, true)), values)

        viewModel.setOpen(true)
        runCurrent()
        assertEquals(
            listOf(ChatSummary(last, 2, true), ChatSummary(last, 0, true)),
            values
        )

        transport.responses += ApiResult.Success(
            remoteBody(2L, false, remoteMessage("bot", "new message"))
        )
        val watcher = launch { viewModel.watchRemote() }
        runCurrent()
        val remote = ChatMessage(Author.BOT, "new message", Origin.TELEGRAM, 1L)
        assertEquals(
            listOf(
                ChatSummary(last, 2, true),
                ChatSummary(last, 0, true),
                ChatSummary(remote, 0, true)
            ),
            values
        )
        watcher.cancel()
        collector.cancel()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun setOpenSaveFailureKeepsZeroAndReportsServer() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val store = ChatTestStore(Conversation(unread = 2))
        store.saveFailure = IllegalStateException("commit failed")
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()

        viewModel.setOpen(true)
        runCurrent()

        assertEquals(0, viewModel.state.value.conversation.unread)
        assertEquals(ChatError.SERVER, viewModel.state.value.error)
        assertEquals(1, store.saves.size)
        assertEquals(0, store.saves.single().unread)
        advanceTimeBy(10_000)
        runCurrent()
        assertEquals(1, store.saves.size)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun remoteMessagesRespectOpenStateAndAreSaved() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success(
            remoteBody(5L, false, remoteMessage("bot", "open"))
        )
        transport.responses += ApiResult.Success(
            remoteBody(6L, false, remoteMessage("bot", "closed"))
        )
        val store = ChatTestStore(Conversation(lastRemoteId = 4L))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        viewModel.setOpen(true)
        val watcher = launch { viewModel.watchRemote() }
        runCurrent()

        assertEquals(0, viewModel.state.value.conversation.unread)
        assertEquals("open", viewModel.state.value.conversation.messages.last().text)

        viewModel.setOpen(false)
        advanceTimeBy(5_000)
        runCurrent()

        assertEquals(1, viewModel.state.value.conversation.unread)
        assertEquals("closed", viewModel.state.value.conversation.messages.last().text)
        assertEquals(1, store.saves.last().unread)
        watcher.cancel()
        runCurrent()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun doneReplyIncrementsUnreadOnlyWhenClosed() = runTest {
        useChatTestMain()
        listOf(true to 0, false to 1).forEach { (open, expected) ->
            val transport = ChatTestTransport()
            transport.responses += ApiResult.Success("{\"job_id\":\"$jobId\"}")
            transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"answer\"}")
            val store = ChatTestStore()
            val viewModel = makeChatViewModel(transport, store)
            runCurrent()
            viewModel.setOpen(open)
            viewModel.setDraft("hello")
            viewModel.send()
            runCurrent()
            advanceTimeBy(3_000)
            runCurrent()

            assertEquals(expected, viewModel.state.value.conversation.unread)
            assertEquals(expected, store.saves.last().unread)
            viewModel.viewModelScope.cancel()
        }
    }

    @Test
    fun failedReplyDoesNotChangeUnread() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success(
            "{\"status\":\"failed\",\"detail\":\"bot failed\"}"
        )
        val store = ChatTestStore(Conversation(pendingJobId = jobId, unread = 4))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()

        assertEquals(4, viewModel.state.value.conversation.unread)
        assertEquals(4, store.saves.last().unread)
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun loadOlderAddsMessagesInFrontAndReportsFailure() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        val newest = ChatMessage(Author.BOT, "newest", id = 9L)
        val store = ChatTestStore(
            Conversation(messages = listOf(newest), lastRemoteId = 9L, firstRemoteId = 1L)
        )
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()

        viewModel.loadOlder()
        runCurrent()
        assertEquals(ChatError.OLDER_FAILED, viewModel.state.value.error)
        assertEquals(false, viewModel.state.value.loadingOlder)

        transport.responses += ApiResult.Success(
            "{\"messages\":[{\"id\":1,\"author\":\"user\",\"text\":\"oldest\",\"time\":1}],\"first_id\":1,\"last_id\":1,\"more\":true}"
        )
        viewModel.loadOlder()
        viewModel.loadOlder()
        assertEquals(true, viewModel.state.value.loadingOlder)
        runCurrent()
        viewModel.loadOlder()
        runCurrent()

        assertEquals(null, viewModel.state.value.error)
        assertEquals(
            listOf("oldest", "newest"),
            viewModel.state.value.conversation.messages.map { it.text }
        )
        assertEquals(9L, viewModel.state.value.conversation.lastRemoteId)
        transport.assertRequests(
            "GET /v1/history/bot-coder?before=9&limit=50",
            "GET /v1/history/bot-coder?before=9&limit=50"
        )
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun contextIsHiddenUntilNewConversationHasAnAnswer() = runTest {
        useChatTestMain()
        val body = "{\"messages\":[],\"last_id\":9,\"more\":false," +
            "\"context\":{\"used_tokens\":50,\"summary_at_tokens\":200,\"summarized_before\":4}}"
        val transport = ChatTestTransport()
        transport.defaultResult = ApiResult.Success(body)
        val viewModel = makeChatViewModel(transport, ChatTestStore(Conversation(lastRemoteId = 9L)))
        val watcher = launch { viewModel.watchRemote() }
        runCurrent()
        assertEquals(ConversationContext(50L, 200L, 4L), viewModel.state.value.context)

        viewModel.newConversation()
        assertEquals(null, viewModel.state.value.context)
        advanceTimeBy(5_000)
        runCurrent()
        assertEquals(null, viewModel.state.value.context)
        watcher.cancel()
        runCurrent()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun answerFromHistoryIsNotAddedOrCountedTwice() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success("{\"status\":\"waiting\"}")
        transport.responses += ApiResult.Success(
            "{\"messages\":[{\"id\":5,\"author\":\"bot\",\"origin\":\"app\",\"text\":\"answer\",\"time\":1,\"job_id\":\"$jobId\"}],\"last_id\":5,\"more\":false}"
        )
        transport.responses += ApiResult.Success("{\"status\":\"done\",\"text\":\"answer\"}")
        val store = ChatTestStore(Conversation(pendingJobId = jobId, lastRemoteId = 4L))
        val viewModel = makeChatViewModel(transport, store)
        runCurrent()
        val watcher = launch { viewModel.watchRemote() }
        runCurrent()
        advanceTimeBy(3_000)
        runCurrent()

        assertEquals(null, viewModel.state.value.conversation.pendingJobId)
        assertEquals(listOf("answer"), viewModel.state.value.conversation.messages.map { it.text })
        assertEquals(1, viewModel.state.value.conversation.unread)
        watcher.cancel()
        runCurrent()
        viewModel.viewModelScope.cancel()
    }

    @Test
    fun watchRemoteUsesRequestedInterval() = runTest {
        useChatTestMain()
        val transport = ChatTestTransport()
        transport.responses += ApiResult.Success(remoteBody(7L, false))
        transport.responses += ApiResult.Success(remoteBody(8L, false))
        val store = ChatTestStore()
        val viewModel = makeChatViewModel(transport, store)
        val watcher = launch { viewModel.watchRemote(15_000) }
        runCurrent()
        assertEquals(1, transport.requests.size)

        advanceTimeBy(14_999)
        runCurrent()
        assertEquals(1, transport.requests.size)
        advanceTimeBy(1)
        runCurrent()

        assertEquals(2, transport.requests.size)
        transport.assertRequests(
            "GET /v1/history/bot-coder?limit=30",
            "GET /v1/history/bot-coder?after=7&limit=50"
        )
        watcher.cancel()
        runCurrent()
        viewModel.viewModelScope.cancel()
    }
}
