package com.errerererrerer.roost.chat

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.http.SignedClient
import com.errerererrerer.roost.mode.parseJobStarted
import com.errerererrerer.roost.security.newNonce
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

enum class ChatError {
    EMPTY,
    TOO_LONG,
    QUEUE_FULL,
    TOO_MANY_FILES,
    FILE_TOO_LARGE,
    FILE_EMPTY,
    FILE_FAILED,
    GROUP_RUNNING,
    BOT_BUSY,
    STATE_UNKNOWN,
    UNPAIRED,
    BOT_FAILED,
    FORGOTTEN,
    OLDER_FAILED,
    SERVER
}

private enum class PostOutcome {
    ACCEPTED,
    RETRY,
    STOP
}

data class ChatState(
    val conversation: Conversation = Conversation(),
    val draft: String = "",
    val loaded: Boolean = false,
    val sending: Boolean = false,
    val offline: Boolean = false,
    val error: ChatError? = null,
    val detail: String? = null,
    val draftFiles: List<ChatFile> = emptyList(),
    val addingFiles: Boolean = false,
    val loadingOlder: Boolean = false,
    val context: ConversationContext? = null
)

class ChatViewModel(
    private val bot: String,
    private val client: SignedClient,
    private val store: ChatStore,
    private val files: OutgoingFiles,
    private val newMessageId: () -> String = { newNonce() }
) : ViewModel() {
    private val fileSender = FileSender(client, files)
    private val mutableState = MutableStateFlow(ChatState())
    val state: StateFlow<ChatState> = mutableState
    val unread: Flow<Int> = state
        .map { it.conversation.unread }
        .distinctUntilChanged()
    val summary: Flow<ChatSummary> = state
        .map { current ->
            ChatSummary(
                lastMessage = current.conversation.messages.lastOrNull(),
                unread = current.conversation.unread,
                newConversationEnabled = current.loaded && !current.sending
            )
        }
        .distinctUntilChanged()
    private var isOpen = false
    private var workerRunning = false
    private var queuePostInFlight = false
    private var retryWakeUp: CompletableDeferred<Unit>? = null
    private val saveMutex = Mutex()
    private val remoteMutex = Mutex()
    private val addFilesMutex = Mutex()
    private var activeAddCalls = 0

    init {
        viewModelScope.launch {
            val loadedConversation = store.load(bot)
            val clearUnread = isOpen && loadedConversation.unread > 0
            val conversation = if (clearUnread) {
                loadedConversation.copy(unread = 0)
            } else {
                loadedConversation
            }
            mutableState.update {
                it.copy(
                    conversation = conversation,
                    loaded = true,
                    sending = conversation.pendingJobId != null || conversation.queued.isNotEmpty()
                )
            }
            if (clearUnread) saveCurrent()
            if (conversation.pendingJobId != null || conversation.queued.isNotEmpty()) {
                startWorker()
            }
        }
    }

    fun setDraft(text: String) {
        mutableState.update { it.copy(draft = text, error = null, detail = null) }
    }

    fun addFiles(sources: List<FileSource>) {
        if (sources.isEmpty()) return
        activeAddCalls += 1
        mutableState.update { it.copy(addingFiles = true) }
        viewModelScope.launch {
            try {
                addFilesMutex.withLock {
                    for (source in sources) {
                        if (mutableState.value.draftFiles.size >= 5) {
                            setChatError(ChatError.TOO_MANY_FILES)
                            break
                        }
                        when (val added = files.add(source)) {
                            is AddedFile.Ready -> mutableState.update { it.copy(draftFiles = it.draftFiles + added.file) }
                            AddedFile.TooLarge -> setChatError(ChatError.FILE_TOO_LARGE)
                            AddedFile.Empty -> setChatError(ChatError.FILE_EMPTY)
                            AddedFile.Failed -> setChatError(ChatError.FILE_FAILED)
                        }
                    }
                }
            } finally {
                activeAddCalls -= 1
                if (activeAddCalls == 0) mutableState.update { it.copy(addingFiles = false) }
            }
        }
    }

    private fun setChatError(error: ChatError) {
        mutableState.update { it.copy(error = error, detail = null) }
    }

    fun removeDraftFile(id: String) {
        if (mutableState.value.draftFiles.none { it.id == id }) return
        mutableState.update { it.copy(draftFiles = it.draftFiles.filterNot { file -> file.id == id }) }
        viewModelScope.launch { files.delete(id) }
    }

    fun setOpen(open: Boolean) {
        isOpen = open
        if (!open || !mutableState.value.loaded) return
        val current = mutableState.value.conversation
        if (current.unread <= 0) return
        mutableState.update {
            it.copy(conversation = it.conversation.copy(unread = 0))
        }
        viewModelScope.launch { saveCurrent() }
    }

    fun newConversation() {
        val current = mutableState.value
        if (!current.loaded || current.sending || current.conversation.pendingJobId != null) return
        val conversation = Conversation(
            startNew = true,
            lastRemoteId = current.conversation.lastRemoteId,
            firstRemoteId = current.conversation.firstRemoteId
        )
        mutableState.update { it.copy(conversation = conversation, context = null) }
        viewModelScope.launch { saveCurrent() }
    }

    suspend fun watchRemote(intervalMillis: Long = 5_000) {
        state.first { it.loaded }
        while (true) {
            var stop = false
            coroutineScope {
                val delayJob = launch { delay(intervalMillis) }
                stop = !fetchRemotePages()
                if (stop) delayJob.cancel()
            }
            if (stop) return
        }
    }

    private suspend fun fetchRemotePages(): Boolean {
        if (!remoteMutex.tryLock()) return true
        try {
            for (pageNumber in 0 until 10) {
                val lastRemoteId = mutableState.value.conversation.lastRemoteId
                val path = if (lastRemoteId == null) {
                    "/v1/history/$bot?limit=30"
                } else {
                    "/v1/history/$bot?after=$lastRemoteId&limit=50"
                }
                when (val result = client.get(path)) {
                    is ApiResult.Success -> {
                        val page = parseRemotePage(result.body) ?: return true
                        val current = mutableState.value.conversation
                        val updated = current.withRemote(page, isOpen)
                        // Before the first answer of a new conversation the PC still describes the old one.
                        val context = page.context.takeIf { !current.startNew }
                        mutableState.update { it.copy(context = context) }
                        if (updated != current) {
                            mutableState.update { it.copy(conversation = updated) }
                            saveCurrent()
                        }
                        if (!page.more) return true
                    }
                    ApiResult.Offline -> return true
                    is ApiResult.Refused -> {
                        return result.status != 401 && result.status != 404
                    }
                }
            }
            return true
        } finally {
            remoteMutex.unlock()
        }
    }

    fun loadOlder() {
        val current = mutableState.value
        val oldest = current.conversation.oldestId
        if (current.loadingOlder || oldest == null || !current.conversation.hasOlder) return
        mutableState.update { it.copy(loadingOlder = true, error = null, detail = null) }
        viewModelScope.launch {
            val result = client.get("/v1/history/$bot?before=$oldest&limit=50")
            val page = (result as? ApiResult.Success)?.let { parseRemotePage(it.body) }
            mutableState.update { latest ->
                when {
                    page == null -> latest.copy(loadingOlder = false, error = ChatError.OLDER_FAILED)
                    // A new conversation was started or the list was replaced in the meantime.
                    latest.conversation.oldestId != oldest -> latest.copy(loadingOlder = false)
                    else -> latest.copy(
                        loadingOlder = false,
                        conversation = latest.conversation.withOlder(page)
                    )
                }
            }
        }
    }

    fun removeQueued(index: Int) {
        val current = mutableState.value
        if (index !in current.conversation.queued.indices) return
        if (queuePostInFlight && index == 0) return
        val removed = current.conversation.queued[index]
        val conversation = current.conversation.copy(
            queued = current.conversation.queued.toMutableList().apply { removeAt(index) },
            outgoingId = if (index == 0) null else current.conversation.outgoingId
        )
        val empty = conversation.queued.isEmpty() && conversation.pendingJobId == null
        mutableState.update {
            it.copy(
                conversation = conversation,
                offline = if (empty) false else it.offline,
                error = if (empty) null else it.error,
                detail = if (empty) null else it.detail
            )
        }
        if (index == 0) retryWakeUp?.complete(Unit)
        viewModelScope.launch {
            if (saveCurrent()) removed.files.forEach { files.delete(it.id) }
        }
    }

    fun send() {
        val current = mutableState.value
        if (!current.loaded || current.addingFiles) return
        val message = current.draft.trim()
        val hasQueued = current.conversation.queued.isNotEmpty()

        if (message.isEmpty() && current.draftFiles.isEmpty()) {
            if (!current.sending && (hasQueued || current.conversation.pendingJobId != null)) {
                startWorker()
            } else {
                mutableState.update { it.copy(error = ChatError.EMPTY, detail = null) }
            }
            return
        }
        if (message.length > 8_000) {
            mutableState.update { it.copy(error = ChatError.TOO_LONG, detail = null) }
            return
        }
        if (current.conversation.queued.size >= 20) {
            mutableState.update { it.copy(error = ChatError.QUEUE_FULL, detail = null) }
            return
        }
        val conversation = current.conversation.copy(
            queued = current.conversation.queued + QueuedMessage(message, current.draftFiles)
        )
        mutableState.update {
            it.copy(
                conversation = conversation,
                draft = "",
                draftFiles = emptyList(),
                error = null,
                detail = null
            )
        }
        viewModelScope.launch {
            if (saveCurrent() && !current.sending) startWorker()
        }
    }

    private suspend fun saveCurrent(): Boolean = saveMutex.withLock {
        try {
            store.save(bot, mutableState.value.conversation)
            true
        } catch (e: CancellationException) { throw e }
        catch (_: Exception) { mutableState.update { it.copy(error = ChatError.SERVER, detail = null) }; false }
    }

    private fun startWorker() {
        if (workerRunning) return
        workerRunning = true
        mutableState.update { it.copy(sending = true) }
        viewModelScope.launch {
            try {
                while (true) {
                    val current = mutableState.value
                    val pendingJobId = current.conversation.pendingJobId
                    if (pendingJobId != null) {
                        if (!poll(pendingJobId)) break
                        continue
                    }
                    val conversation = current.conversation
                    val message = conversation.queued.firstOrNull() ?: break
                    val messageId = conversation.outgoingId ?: newMessageId()
                    if (conversation.outgoingId == null) {
                        mutableState.update {
                            it.copy(conversation = it.conversation.copy(outgoingId = messageId))
                        }
                        if (!saveCurrent()) break
                    }
                    val latest = mutableState.value.conversation
                    if (latest.queued.firstOrNull() != message || latest.outgoingId != messageId) {
                        continue
                    }
                    queuePostInFlight = true
                    val outcome = try {
                        postMessage(message, messageId)
                    } finally {
                        queuePostInFlight = false
                    }
                    when (outcome) {
                        PostOutcome.ACCEPTED -> {
                            if (!saveCurrent()) break
                            message.files.forEach { files.delete(it.id) }
                        }
                        PostOutcome.RETRY -> {
                            val afterResult = mutableState.value.conversation
                            if (afterResult.queued.firstOrNull() == message &&
                                afterResult.outgoingId == messageId
                            ) {
                                waitForRetry()
                            }
                        }
                        PostOutcome.STOP -> break
                    }
                }
            } finally {
                queuePostInFlight = false
                retryWakeUp = null
                workerRunning = false
                mutableState.update { it.copy(sending = false) }
            }
        }
    }

    private suspend fun postMessage(message: QueuedMessage, messageId: String): PostOutcome {
        for (file in message.files) {
            when (val result = fileSender.send(file)) {
                is ApiResult.Success -> Unit
                ApiResult.Offline -> {
                    mutableState.update { it.copy(offline = true, error = null, detail = null) }
                    return PostOutcome.RETRY
                }
                is ApiResult.Refused -> return refusedOutcome(result, fileUpload = true)
            }
        }
        val current = mutableState.value
        val fields = mutableMapOf<String, JsonElement>(
            "message" to JsonPrimitive(message.text),
            "new_conversation" to JsonPrimitive(current.conversation.startNew),
            "message_id" to JsonPrimitive(messageId)
        )
        if (message.files.isNotEmpty()) {
            fields["files"] = JsonArray(
                message.files.map { file ->
                    JsonObject(mapOf("id" to JsonPrimitive(file.id), "name" to JsonPrimitive(file.name), "size" to JsonPrimitive(file.size)))
                }
            )
        }
        val body = JsonObject(fields).toString()
        return when (val result = client.post("/v1/chat/$bot", body)) {
            is ApiResult.Success -> {
                val started = parseJobStarted(result.body)
                if (started == null) {
                    mutableState.update {
                        it.copy(offline = false, error = ChatError.SERVER, detail = null)
                    }
                    PostOutcome.RETRY
                } else {
                    val latest = mutableState.value.conversation
                    if (latest.queued.firstOrNull() != message || latest.outgoingId != messageId) {
                        mutableState.update {
                            it.copy(offline = false, error = ChatError.SERVER, detail = null)
                        }
                        PostOutcome.STOP
                    } else {
                        val conversation = latest.copy(
                            queued = latest.queued.drop(1),
                            outgoingId = null
                        ).withMessage(
                            ChatMessage(
                                Author.USER,
                                message.text,
                                files = message.files,
                                jobId = started.jobId
                            )
                        ).copy(
                            pendingJobId = started.jobId,
                            startNew = false
                        )
                        mutableState.update {
                            it.copy(
                                conversation = conversation,
                                offline = false,
                                error = null,
                                detail = null
                            )
                        }
                        PostOutcome.ACCEPTED
                    }
                }
            }
            ApiResult.Offline -> {
                mutableState.update { it.copy(offline = true, error = null, detail = null) }
                PostOutcome.RETRY
            }
            is ApiResult.Refused -> refusedOutcome(result, fileUpload = false)
        }
    }

    private fun refusedOutcome(result: ApiResult.Refused, fileUpload: Boolean): PostOutcome {
        val retry = result.status == 409 || result.status == 429 || result.status in 500..599 ||
            (!fileUpload && result.status == 404 && result.detail == "unknown file")
        val error = when {
            fileUpload && result.status == 0 && result.detail == "file missing" -> ChatError.FILE_FAILED
            fileUpload && result.status == 413 -> ChatError.FILE_TOO_LARGE
            else -> postError(result)
        }
        mutableState.update {
            it.copy(offline = false, error = error, detail = result.detail.ifEmpty { null })
        }
        return if (retry) PostOutcome.RETRY else PostOutcome.STOP
    }

    private suspend fun waitForRetry() {
        val wakeUp = CompletableDeferred<Unit>()
        retryWakeUp = wakeUp
        try {
            withTimeoutOrNull(3_000) { wakeUp.await() }
        } finally {
            retryWakeUp = null
        }
    }

    private fun postError(result: ApiResult.Refused): ChatError = when {
        result.status == 409 && result.detail == "group is running" -> ChatError.GROUP_RUNNING
        result.status == 409 -> ChatError.BOT_BUSY
        result.status == 503 -> ChatError.STATE_UNKNOWN
        result.status == 401 -> ChatError.UNPAIRED
        else -> ChatError.SERVER
    }

    private suspend fun poll(jobId: String): Boolean {
        while (true) {
            when (val result = client.get("/v1/chat/$bot/$jobId")) {
                is ApiResult.Success -> {
                    val job = parseChatJob(result.body)
                    if (job == null) {
                        mutableState.update {
                            it.copy(offline = false, error = ChatError.SERVER, detail = null)
                        }
                        return false
                    }
                    when (job.status) {
                        "waiting" -> mutableState.update { it.copy(offline = false) }
                        "done" -> {
                            val current = mutableState.value.conversation
                            val answered = current.withMessage(
                                ChatMessage(
                                    Author.BOT,
                                    requireNotNull(job.text),
                                    stats = job.stats,
                                    jobId = jobId
                                )
                            )
                            // The history may have delivered this answer already.
                            val isNew = answered.messages.size > current.messages.size
                            val conversation = answered.copy(
                                pendingJobId = null,
                                unread = if (isOpen || !isNew) current.unread else current.unread + 1
                            )
                            mutableState.update {
                                it.copy(
                                    conversation = conversation,
                                    offline = false,
                                    error = null,
                                    detail = null
                                )
                            }
                            if (!saveCurrent()) return false
                            return true
                        }
                        "failed" -> {
                            val conversation = mutableState.value.conversation.copy(pendingJobId = null)
                            mutableState.update {
                                it.copy(
                                    conversation = conversation,
                                    offline = false,
                                    error = ChatError.BOT_FAILED,
                                    detail = job.detail
                                )
                            }
                            if (!saveCurrent()) return false
                            return true
                        }
                        else -> return false
                    }
                }
                ApiResult.Offline -> mutableState.update { it.copy(offline = true) }
                is ApiResult.Refused -> {
                    val error = when (result.status) {
                        404 -> ChatError.FORGOTTEN
                        401 -> ChatError.UNPAIRED
                        else -> ChatError.SERVER
                    }
                    if (result.status == 404) {
                        val conversation = mutableState.value.conversation.copy(pendingJobId = null)
                        mutableState.update {
                            it.copy(
                                conversation = conversation,
                                offline = false,
                                error = error,
                                detail = result.detail.ifEmpty { null }
                            )
                        }
                        if (!saveCurrent()) return false
                    } else {
                        mutableState.update {
                            it.copy(
                                offline = false,
                                error = error,
                                detail = result.detail.ifEmpty { null }
                            )
                        }
                    }
                    return result.status == 404
                }
            }
            delay(3_000)
        }
    }
}
