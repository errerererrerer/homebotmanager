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
    val commit: CommitRef? = null
)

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
    val lastRemoteId: Long? = null,
    val unread: Int = 0
)

@Serializable
data class RemotePage(
    val messages: List<ChatMessage>,
    @SerialName("last_id") val lastId: Long?,
    val more: Boolean
)

@Serializable
private data class RemoteMessageDto(
    val author: String,
    val text: String,
    val time: Long? = null,
    val stats: MessageStats? = null,
    val commit: CommitRef? = null
)

@Serializable
private data class RemotePageDto(
    val messages: List<RemoteMessageDto>,
    @SerialName("last_id") val lastId: Long?,
    val more: Boolean
)

fun Conversation.withMessage(message: ChatMessage): Conversation = copy(
    messages = (messages + message).takeLast(100)
)

fun Conversation.withRemote(page: RemotePage, isOpen: Boolean = false): Conversation {
    val previousRemoteId = lastRemoteId
    val newRemoteId = page.lastId
    val newUnread = if (
        !isOpen &&
        previousRemoteId != null &&
        newRemoteId != null &&
        newRemoteId > previousRemoteId
    ) {
        unread + page.messages.count { it.author == Author.BOT }
    } else {
        unread
    }
    return copy(
        messages = (messages + page.messages).takeLast(100),
        lastRemoteId = newRemoteId,
        unread = newUnread
    )
}

fun encodeConversation(conversation: Conversation): String =
    chatJson.encodeToString(Conversation.serializer(), conversation)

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

private val chatJson = Json { ignoreUnknownKeys = true }

fun parseRemotePage(body: String): RemotePage? = try {
    val page = chatJson.decodeFromString(RemotePageDto.serializer(), body)
    RemotePage(
        messages = page.messages.mapNotNull { message ->
            val (author, origin) = when (message.author) {
                "user" -> Author.USER to Origin.TELEGRAM
                "bot" -> Author.BOT to Origin.TELEGRAM
                "script" -> Author.BOT to Origin.SCRIPT
                else -> return@mapNotNull null
            }
            ChatMessage(
                author = author,
                text = message.text,
                origin = origin,
                time = message.time,
                stats = message.stats,
                commit = message.commit?.takeIf { it.isValid && origin == Origin.SCRIPT }
            )
        },
        lastId = page.lastId,
        more = page.more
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
