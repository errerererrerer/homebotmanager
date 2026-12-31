package com.errerererrerer.roost.chat

import java.time.Instant
import java.time.ZoneId
import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Test

class ChatListPresentationTest {
    private val utc: ZoneId = ZoneId.of("UTC")

    @Test
    fun rowDataReturnsNullFieldsForMissingMessage() {
        assertEquals(
            ChatListRowData(null, null, 0),
            chatListRowData(null, 0, Instant.EPOCH, Locale.UK, utc)
        )
    }

    @Test
    fun rowDataUsesNormalizedTextOrFirstFileName() {
        val file = ChatFile("file-id", "report.pdf", 123L)
        val fileOnly = ChatMessage(Author.BOT, "", files = listOf(file))
        assertEquals(
            ChatListRowData("report.pdf", null, 2),
            chatListRowData(fileOnly, 2, Instant.EPOCH, Locale.UK, utc)
        )

        val textAndFile = fileOnly.copy(text = "  first line\nsecond   line  ")
        assertEquals(
            ChatListRowData("first line second line", null, 2),
            chatListRowData(textAndFile, 2, Instant.EPOCH, Locale.UK, utc)
        )
    }

    @Test
    fun rowDataKeepsMissingTimeAndEmptyPreviewIndependent() {
        val withoutTime = ChatMessage(Author.BOT, "hello")
        assertEquals(
            ChatListRowData("hello", null, 3),
            chatListRowData(withoutTime, 3, Instant.EPOCH, Locale.UK, utc)
        )

        val now = Instant.ofEpochSecond(1704065400L)
        val empty = ChatMessage(Author.BOT, "", time = now.epochSecond)
        assertEquals(
            ChatListRowData(null, "23:30", 4),
            chatListRowData(empty, 4, now, Locale.UK, utc)
        )
    }

    @Test
    fun rowDataFormatsTimeAndDateInProvidedZone() {
        val now = Instant.ofEpochSecond(1704065400L)
        val current = ChatMessage(Author.BOT, "current", time = now.epochSecond)
        assertEquals(
            ChatListRowData("current", "23:30", 0),
            chatListRowData(current, 0, now, Locale.UK, utc)
        )

        val earlier = ChatMessage(Author.BOT, "old", time = 1703979000L)
        assertEquals(
            ChatListRowData("old", "Dec 30, 2023", 0),
            chatListRowData(earlier, 0, now, Locale.US, utc)
        )

        val warsaw = ZoneId.of("Europe/Warsaw")
        assertEquals(
            ChatListRowData("old", "Dec 31, 2023", 0),
            chatListRowData(earlier, 0, now, Locale.US, warsaw)
        )
        assertEquals(
            ChatListRowData("current", "00:30", 0),
            chatListRowData(current, 0, now, Locale.UK, warsaw)
        )
    }
}
