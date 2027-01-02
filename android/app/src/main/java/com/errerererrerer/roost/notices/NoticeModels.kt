package com.errerererrerer.roost.notices

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

enum class NoticeKind(val wireName: String) {
    REPLY("reply"),
    REPLY_FAILED("reply_failed"),
    MESSAGE("message"),
    DECISION_WAITING("decision_waiting"),
    ORDER_FINISHED("order_finished"),
    ORDER_LOST("order_lost")
}

data class Notice(
    val kind: NoticeKind,
    val id: String,
    val bot: String,
    val text: String
)

data class NoticePage(
    val seen: JsonObject,
    val notices: List<Notice>
)

private val noticeKinds = NoticeKind.values().associateBy { it.wireName }
private val noticeBotPattern = Regex("[A-Za-z0-9._-]{1,64}")

private fun JsonObject.requiredString(name: String): String? {
    val value = get(name) as? JsonPrimitive ?: return null
    return if (value.isString) value.content else null
}

fun parseNoticePage(body: String): NoticePage? = try {
    val root = Json.parseToJsonElement(body) as? JsonObject ?: return null
    val seen = root["seen"] as? JsonObject ?: return null
    val noticeArray = root["notices"] as? JsonArray ?: return null
    val notices = mutableListOf<Notice>()
    for (element in noticeArray) {
        val item = element as? JsonObject ?: return null
        val kindValue = item["kind"] as? JsonPrimitive ?: return null
        if (!kindValue.isString) return null
        val kind = noticeKinds[kindValue.content] ?: continue
        val id = item.requiredString("id") ?: return null
        val bot = item.requiredString("bot") ?: return null
        val text = item.requiredString("text") ?: return null
        notices += Notice(kind, id, bot, text)
    }
    NoticePage(seen, notices)
} catch (_: IllegalArgumentException) {
    null
}

fun noticeRequest(seen: String?, waitSeconds: Int): String {
    val saved = seen?.let { value ->
        try {
            Json.parseToJsonElement(value) as? JsonObject
        } catch (_: IllegalArgumentException) {
            null
        }
    }
    val seenElement: JsonElement = saved ?: JsonNull
    return JsonObject(
        mapOf(
            "seen" to seenElement,
            "wait" to JsonPrimitive(waitSeconds)
        )
    ).toString()
}

sealed interface NoticeTarget {
    data class Chat(val bot: String) : NoticeTarget
    data object Approvals : NoticeTarget

    fun encode(): String = when (this) {
        is Chat -> "chat:$bot"
        Approvals -> "approvals"
    }
}

fun Notice.target(): NoticeTarget? = when (kind) {
    NoticeKind.DECISION_WAITING -> NoticeTarget.Approvals
    NoticeKind.REPLY,
    NoticeKind.REPLY_FAILED,
    NoticeKind.MESSAGE,
    NoticeKind.ORDER_FINISHED,
    NoticeKind.ORDER_LOST -> if (bot.isEmpty()) null else NoticeTarget.Chat(bot)
}

fun parseNoticeTarget(value: String?): NoticeTarget? {
    if (value == "approvals") return NoticeTarget.Approvals
    if (value == null || !value.startsWith("chat:")) return null
    val bot = value.substring("chat:".length)
    return if (noticeBotPattern.matches(bot)) NoticeTarget.Chat(bot) else null
}
