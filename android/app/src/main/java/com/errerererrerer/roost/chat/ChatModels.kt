package com.errerererrerer.roost.chat

import com.errerererrerer.roost.commits.CommitRef
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.JsonTransformingSerializer

@Serializable
enum class Author {
    USER,
    BOT
}

@Serializable
enum class Origin {
    APP,
    TELEGRAM,
    SCRIPT
}

@Serializable
data class ChatFile(val id: String, val name: String, val size: Long)

@Serializable
data class MessageStats(
    @SerialName("output_tokens") val outputTokens: Long? = null,
    @SerialName("tok_s") val tokS: Double? = null,
    @SerialName("response_s") val responseS: Double? = null
)

@Serializable
data class QueuedMessage(
    val text: String,
    val files: List<ChatFile> = emptyList()
)

object QueuedMessageSerializer : JsonTransformingSerializer<QueuedMessage>(QueuedMessage.serializer()) {
    override fun transformDeserialize(element: JsonElement): JsonElement =
        if (element is JsonPrimitive) {
            JsonObject(mapOf("text" to element))
        } else {
            element
        }
}

@Serializable
data class ChatMessage(
    val author: Author,
    val text: String,
    val origin: Origin = Origin.APP,
    val time: Long? = null,
    val files: List<ChatFile> = emptyList(),
    val stats: MessageStats? = null,
    val commit: CommitRef? = null,
    val id: Long? = null,
    val jobId: String? = null
) {
    fun isSameAs(other: ChatMessage): Boolean =
        (id != null && id == other.id) ||
            (jobId != null && jobId == other.jobId && author == other.author)
}

data class ChatSummary(
    val lastMessage: ChatMessage? = null,
    val unread: Int = 0,
    val newConversationEnabled: Boolean = false
)

@Serializable
data class Conversation(
    val messages: List<ChatMessage> = emptyList(),
    val pendingJobId: String? = null,
    val startNew: Boolean = false,
    val queued: List<@Serializable(with = QueuedMessageSerializer::class) QueuedMessage> = emptyList(),
    val outgoingId: String? = null,
    // Saved under a new name: the numbers of older app versions came from another list.
    @SerialName("historyId") val lastRemoteId: Long? = null,
    @SerialName("firstHistoryId") val firstRemoteId: Long? = null,
    val unread: Int = 0
) {
    val oldestId: Long?
        get() = messages.mapNotNull { it.id }.minOrNull() ?: lastRemoteId?.plus(1)

    val hasOlder: Boolean
        get() {
            val first = firstRemoteId ?: return false
            val oldest = oldestId ?: return false
            return first in 1..<oldest
        }
}

@Serializable
data class ConversationContext(
    @SerialName("used_tokens") val usedTokens: Long? = null,
    @SerialName("summary_at_tokens") val summaryAtTokens: Long? = null,
    @SerialName("summarized_before") val summarizedBefore: Long? = null
) {
    val percent: Int?
        get() {
            val used = usedTokens ?: return null
            val limit = summaryAtTokens?.takeIf { it > 0 } ?: return null
            return (used * 100 / limit).coerceIn(0, 100).toInt()
        }
}

data class RemotePage(
    val messages: List<ChatMessage>,
    val lastId: Long?,
    val more: Boolean,
    val firstId: Long? = null,
    val reset: Boolean = false,
    val context: ConversationContext? = null
)

@Serializable
private data class RemoteMessageDto(
    val author: String,
    val text: String,
    val time: Long? = null,
    val stats: MessageStats? = null,
    val commit: CommitRef? = null,
    val id: Long? = null,
    val origin: String? = null,
    @SerialName("job_id") val jobId: String? = null,
    val files: List<ChatFile> = emptyList()
)

@Serializable
private data class RemotePageDto(
    val messages: List<RemoteMessageDto>,
    @SerialName("last_id") val lastId: Long?,
    val more: Boolean,
    @SerialName("first_id") val firstId: Long? = null,
    val reset: Boolean = false,
    val context: ConversationContext? = null
)

fun Conversation.withMessage(message: ChatMessage): Conversation =
    if (messages.any { it.isSameAs(message) }) this else copy(messages = messages + message)

fun Conversation.withRemote(page: RemotePage, isOpen: Boolean = false): Conversation {
    val fresh = lastRemoteId == null || page.reset
    val merged = if (fresh) mutableListOf() else messages.toMutableList()
    var newReplies = 0
    for (message in page.messages) {
        val known = merged.indexOfFirst { it.isSameAs(message) }
        if (known >= 0) {
            merged[known] = message.copy(stats = message.stats ?: merged[known].stats)
        } else {
            merged += message
            if (message.author == Author.BOT) newReplies += 1
        }
    }
    val advanced = page.lastId != null && lastRemoteId != null && page.lastId > lastRemoteId
    return copy(
        messages = merged,
        lastRemoteId = page.lastId,
        firstRemoteId = page.firstId ?: firstRemoteId,
        unread = if (!isOpen && !fresh && advanced) unread + newReplies else unread
    )
}

fun Conversation.withOlder(page: RemotePage): Conversation = copy(
    messages = page.messages.filter { older -> messages.none { it.isSameAs(older) } } + messages,
    firstRemoteId = page.firstId ?: firstRemoteId
)

fun encodeConversation(conversation: Conversation): String =
    chatJson.encodeToString(
        Conversation.serializer(),
        // The phone keeps only the newest messages; the whole history is on the PC.
        conversation.copy(messages = conversation.messages.takeLast(SAVED_MESSAGES))
    )

fun decodeConversation(text: String): Conversation? = try {
    chatJson.decodeFromString(Conversation.serializer(), text)
} catch (_: IllegalArgumentException) {
    null
}

@Serializable
data class ChatJob(
    val status: String,
    val text: String? = null,
    val detail: String? = null,
    val stats: MessageStats? = null
)

private const val SAVED_MESSAGES = 100
private val chatJson = Json { ignoreUnknownKeys = true }

fun parseRemotePage(body: String): RemotePage? = try {
    val page = chatJson.decodeFromString(RemotePageDto.serializer(), body)
    RemotePage(
        messages = page.messages.mapNotNull { message ->
            val chatOrigin = if (message.origin == "app") Origin.APP else Origin.TELEGRAM
            val (author, origin) = when (message.author) {
                "user" -> Author.USER to chatOrigin
                "bot" -> Author.BOT to chatOrigin
                "script" -> Author.BOT to Origin.SCRIPT
                else -> return@mapNotNull null
            }
            ChatMessage(
                author = author,
                text = message.text,
                origin = origin,
                time = message.time,
                files = message.files,
                stats = message.stats,
                commit = message.commit?.takeIf { it.isValid && origin == Origin.SCRIPT },
                id = message.id,
                jobId = message.jobId
            )
        },
        lastId = page.lastId,
        more = page.more,
        firstId = page.firstId,
        reset = page.reset,
        context = page.context
    )
} catch (_: IllegalArgumentException) {
    null
}

fun parseChatJob(body: String): ChatJob? = try {
    val job = chatJson.decodeFromString(ChatJob.serializer(), body)
    when (job.status) {
        "waiting", "failed" -> job
        "done" -> job.takeIf { it.text != null }
        else -> null
    }
} catch (_: IllegalArgumentException) {
    null
}
