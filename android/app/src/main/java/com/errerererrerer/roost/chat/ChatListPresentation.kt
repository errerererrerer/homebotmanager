package com.errerererrerer.roost.chat

import com.errerererrerer.roost.formatDateText
import com.errerererrerer.roost.formatTimeText
import java.time.Instant
import java.time.ZoneId
import java.util.Locale

data class ChatListRowData(
    val preview: String?,
    val timeText: String?,
    val unread: Int
)

internal fun chatListRowData(
    message: ChatMessage?,
    unread: Int,
    now: Instant,
    locale: Locale,
    zone: ZoneId
): ChatListRowData {
    if (message == null) return ChatListRowData(null, null, unread)

    val normalized = message.text.trim().replace(Regex("\\s+"), " ")
    val preview = when {
        normalized.isNotEmpty() -> normalized
        else -> message.files.firstOrNull()?.name
    }
    val nowDate = now.atZone(zone).toLocalDate()
    val timeText = message.time?.let { time ->
        val instant = Instant.ofEpochSecond(time)
        if (instant.atZone(zone).toLocalDate() == nowDate) {
            formatTimeText(time, locale, zone)
        } else {
            formatDateText(time, locale, zone)
        }
    }
    return ChatListRowData(preview, timeText, unread)
}
