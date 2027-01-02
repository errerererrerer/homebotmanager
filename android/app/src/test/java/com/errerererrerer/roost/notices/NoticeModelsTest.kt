package com.errerererrerer.roost.notices

import org.junit.Assert.assertEquals
import org.junit.Test

class NoticeModelsTest {
    private fun notice(kind: NoticeKind, bot: String = "bot-one"): Notice =
        Notice(kind, "id-1", bot, "text")

    @Test
    fun parsesFiveKindsAndSkipsUnknownKind() {
        val body = "{\"seen\":{\"chats\":{},\"orders\":{}},\"notices\":[" +
            "{\"kind\":\"reply\",\"id\":\"1\",\"bot\":\"one\",\"text\":\"hello\"}," +
            "{\"kind\":\"reply_failed\",\"id\":\"2\",\"bot\":\"two\",\"text\":\"\"}," +
            "{\"kind\":\"decision_waiting\",\"id\":\"3\",\"bot\":\"bot-planner\",\"text\":\"plan\"}," +
            "{\"kind\":\"order_finished\",\"id\":\"4\",\"bot\":\"bot-planner\",\"text\":\"done\"}," +
            "{\"kind\":\"order_lost\",\"id\":\"5\",\"bot\":\"bot-planner\",\"text\":\"\"}," +
            "{\"kind\":\"future\",\"id\":\"6\",\"bot\":\"x\",\"text\":\"ignored\"}]}"

        val page = parseNoticePage(body)

        assertEquals(
            listOf(
                NoticeKind.REPLY,
                NoticeKind.REPLY_FAILED,
                NoticeKind.DECISION_WAITING,
                NoticeKind.ORDER_FINISHED,
                NoticeKind.ORDER_LOST
            ),
            page?.notices?.map { it.kind }
        )
        assertEquals("{\"chats\":{},\"orders\":{}}", page?.seen?.toString())
    }

    @Test
    fun parsesMessageKindAndChatTarget() {
        val body = "{\"seen\":{\"chats\":{},\"orders\":{},\"messages\":{\"bot-one\":7}},\"notices\":[" +
            "{\"kind\":\"message\",\"id\":\"8\",\"bot\":\"bot-one\",\"text\":\"new\"}]}"

        val page = parseNoticePage(body)
        val message = page?.notices?.single()

        assertEquals(NoticeKind.MESSAGE, message?.kind)
        assertEquals(NoticeTarget.Chat("bot-one"), message?.target())
        assertEquals(
            "{\"chats\":{},\"orders\":{},\"messages\":{\"bot-one\":7}}",
            page?.seen?.toString()
        )
    }

    @Test
    fun rejectsBadPageAndMissingSeen() {
        assertEquals(null, parseNoticePage("not JSON"))
        assertEquals(null, parseNoticePage("{\"notices\":[]}"))
        assertEquals(null, parseNoticePage("{\"seen\":[],\"notices\":[]}"))
        assertEquals(
            null,
            parseNoticePage("{\"seen\":{},\"notices\":[{\"kind\":\"reply\",\"id\":\"1\"}]}")
        )
    }

    @Test
    fun requestUsesNullForMissingBrokenOrNonObjectSeen() {
        assertEquals("{\"seen\":null,\"wait\":110}", noticeRequest(null, 110))
        assertEquals(
            "{\"seen\":{\"chats\":{\"bot\":\"cursor\"},\"orders\":{}},\"wait\":110}",
            noticeRequest("{\"chats\":{\"bot\":\"cursor\"},\"orders\":{}}", 110)
        )
        assertEquals("{\"seen\":null,\"wait\":110}", noticeRequest("{broken", 110))
        assertEquals("{\"seen\":null,\"wait\":110}", noticeRequest("[]", 110))
    }

    @Test
    fun requestPreservesMessageCursor() {
        val seen = "{\"chats\":{},\"orders\":{},\"messages\":{\"bot-one\":7}}"

        assertEquals(
            "{\"seen\":$seen,\"wait\":110}",
            noticeRequest(seen, 110)
        )
    }

    @Test
    fun targetsEveryKindAndEmptyBot() {
        assertEquals(NoticeTarget.Approvals, notice(NoticeKind.DECISION_WAITING, "").target())
        assertEquals(NoticeTarget.Chat("bot-one"), notice(NoticeKind.REPLY).target())
        assertEquals(NoticeTarget.Chat("bot-one"), notice(NoticeKind.REPLY_FAILED).target())
        assertEquals(
            NoticeTarget.Chat("bot-planner"),
            notice(NoticeKind.ORDER_FINISHED, "bot-planner").target()
        )
        assertEquals(
            NoticeTarget.Chat("bot-planner"),
            notice(NoticeKind.ORDER_LOST, "bot-planner").target()
        )
        assertEquals(null, notice(NoticeKind.REPLY, "").target())
    }

    @Test
    fun targetEncodingRoundTripsAndRejectsInvalidValues() {
        val targets = listOf(NoticeTarget.Chat("bot-one"), NoticeTarget.Approvals)
        assertEquals(targets, targets.map { parseNoticeTarget(it.encode()) })

        val longBot = "a".repeat(65)
        val invalid = listOf<String?>("chat:", "chat:a/b", "chat:$longBot", null, "other")
        assertEquals(List(5) { null }, invalid.map { parseNoticeTarget(it) })
        assertEquals(
            NoticeTarget.Chat("a".repeat(64)),
            parseNoticeTarget("chat:${"a".repeat(64)}")
        )
    }
}
