package com.errerererrerer.homebotmanager.chat

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Test

class ChatModelsTest {
    @Test
    fun parsesSupportedChatJobStatuses() {
        assertEquals(ChatJob("waiting"), parseChatJob("{\"status\":\"waiting\"}"))
        assertEquals(
            ChatJob("done", "answer"),
            parseChatJob("{\"status\":\"done\",\"text\":\"answer\"}")
        )
        assertEquals(
            ChatJob("failed", null, "failure"),
            parseChatJob("{\"status\":\"failed\",\"detail\":\"failure\"}")
        )
    }

    @Test
    fun rejectsInvalidChatJobResponses() {
        assertEquals(null, parseChatJob("{\"status\":\"done\"}"))
        assertEquals(null, parseChatJob("{\"status\":\"done\",\"text\":null}"))
        assertEquals(null, parseChatJob("{\"status\":\"running\"}"))
        assertEquals(null, parseChatJob("not JSON"))
    }

    @Test
    fun withMessageKeepsOnlyLastHundredMessages() {
        val conversation = (1..101).fold(
            Conversation(pendingJobId = "job-1", startNew = true)
        ) { current, index ->
            current.withMessage(ChatMessage(Author.USER, "message-$index"))
        }

        assertEquals(100, conversation.messages.size)
        assertEquals("message-2", conversation.messages.first().text)
        assertEquals("message-101", conversation.messages.last().text)
        assertEquals("job-1", conversation.pendingJobId)
        assertEquals(true, conversation.startNew)
    }

    @Test
    fun conversationJsonRoundTripPreservesUnicodeAndPendingJob() {
        assertEquals(true, encodeConversation(Conversation(outgoingId = "a".repeat(32))).contains("\"outgoingId\""))
        val accentedText = "Cr\u00e8me br\u00fbl\u00e9e"
        val conversation = Conversation(
            messages = listOf(
                ChatMessage(Author.USER, accentedText),
                ChatMessage(Author.BOT, "answer")
            ),
            pendingJobId = "job-123",
            startNew = true,
            queued = listOf(QueuedMessage("next message")),
            outgoingId = "a".repeat(32)
        )

        val encoded = encodeConversation(conversation)
        val decoded = decodeConversation(encoded)

        assertEquals(conversation, decoded)
        assertEquals(accentedText, decoded?.messages?.first()?.text)
        assertEquals(listOf(QueuedMessage("next message")), decoded?.queued)
        assertEquals("a".repeat(32), decoded?.outgoingId)
    }

    @Test
    fun decodeConversationDefaultsMissingQueueToEmpty() {
        val decoded = decodeConversation(
            "{\"messages\":[],\"pendingJobId\":null,\"startNew\":false}"
        )

        assertEquals(Conversation(), decoded)
        assertEquals(emptyList<QueuedMessage>(), decoded?.queued)
        assertEquals(null, decoded?.outgoingId)
    }

    @Test
    fun decodeConversationDefaultsMissingOutgoingId() {
        val decoded = decodeConversation(
            "{\"messages\":[],\"pendingJobId\":null,\"startNew\":false,\"queued\":[\"next message\"]}"
        )

        assertEquals(Conversation(queued = listOf(QueuedMessage("next message"))), decoded)
        assertEquals(listOf(QueuedMessage("next message")), decoded?.queued)
        assertEquals(null, decoded?.outgoingId)
    }

    @Test
    fun offlineResourcesUseWaitingMessageWithoutOldError() {
        val directories = mutableListOf("values")
        if (File("src/main/res/values-pl").exists()) {
            directories += "values-pl"
        }
        directories.forEach { directory ->
            val text = File("src/main/res/$directory/strings.xml").readText()
            assertEquals(false, text.contains("chat_error_offline"))
            assertEquals(true, text.contains("chat_offline_waiting"))
        }
    }

    @Test
    fun decodeConversationRejectsMalformedSavedData() {
        assertEquals(null, decodeConversation("not JSON"))
        assertEquals(null, decodeConversation("{\"messages\":\"not-a-list\"}"))
        assertEquals(
            null,
            decodeConversation("{\"messages\":[{\"author\":\"UNKNOWN\",\"text\":\"x\"}]}")
        )
    }

    @Test
    fun decodeConversationDefaultsRemoteFieldsWithoutLosingQueue() {
        val decoded = decodeConversation(
            "{\"messages\":[{\"author\":\"USER\",\"text\":\"old\"}],\"pendingJobId\":\"job\",\"startNew\":true,\"queued\":[\"next\"],\"outgoingId\":\"out\"}"
        )

        assertEquals(
            Conversation(
                messages = listOf(ChatMessage(Author.USER, "old")),
                pendingJobId = "job",
                startNew = true,
                queued = listOf(QueuedMessage("next")),
                outgoingId = "out"
            ),
            decoded
        )
        assertEquals(Origin.APP, decoded?.messages?.single()?.origin)
        assertEquals(null, decoded?.messages?.single()?.time)
        assertEquals(null, decoded?.lastRemoteId)
        assertEquals(0, decoded?.unread)
    }

    @Test
    fun conversationJsonRoundTripPreservesRemoteFields() {
        val conversation = Conversation(
            messages = listOf(
                ChatMessage(Author.USER, "telegram", Origin.TELEGRAM, 123L),
                ChatMessage(Author.BOT, "script", Origin.SCRIPT)
            ),
            pendingJobId = "job",
            startNew = true,
            queued = listOf(QueuedMessage("next")),
            outgoingId = "out",
            lastRemoteId = 42L,
            unread = 7
        )

        assertEquals(conversation, decodeConversation(encodeConversation(conversation)))
    }

    @Test
    fun parseRemotePageMapsAuthorsAndSkipsUnknownAuthors() {
        val page = parseRemotePage(
            "{\"messages\":[{\"id\":1,\"author\":\"user\",\"text\":\"hello\",\"time\":100,\"extra\":\"ignored\"},{\"id\":2,\"author\":\"bot\",\"text\":\"answer\",\"time\":101},{\"id\":3,\"author\":\"script\",\"text\":\"note\",\"time\":102},{\"id\":4,\"author\":\"system\",\"text\":\"hidden\",\"time\":103}],\"last_id\":104,\"more\":true,\"extra\":\"ignored\"}"
        )

        assertEquals(
            RemotePage(
                messages = listOf(
                    ChatMessage(Author.USER, "hello", Origin.TELEGRAM, 100L),
                    ChatMessage(Author.BOT, "answer", Origin.TELEGRAM, 101L),
                    ChatMessage(Author.BOT, "note", Origin.SCRIPT, 102L)
                ),
                lastId = 104L,
                more = true
            ),
            page
        )
    }

    @Test
    fun parseRemotePageRejectsMalformedResponses() {
        assertEquals(null, parseRemotePage("not JSON"))
        assertEquals(null, parseRemotePage("{\"messages\":\"bad\",\"last_id\":1,\"more\":false}"))
    }

    @Test
    fun withRemoteAppendsBoundsHistoryAndPreservesSendingState() {
        val oldMessages = (1..99).map { ChatMessage(Author.USER, "old-$it") }
        val page = RemotePage(
            messages = listOf(
                ChatMessage(Author.USER, "remote-1", Origin.TELEGRAM, 1L),
                ChatMessage(Author.BOT, "remote-2", Origin.TELEGRAM, 2L),
                ChatMessage(Author.BOT, "remote-3", Origin.SCRIPT, 3L)
            ),
            lastId = 13L,
            more = false
        )
        val conversation = Conversation(
            messages = oldMessages,
            pendingJobId = "job",
            startNew = true,
            queued = listOf(QueuedMessage("next")),
            outgoingId = "out",
            lastRemoteId = 10L
        )

        val updated = conversation.withRemote(page)

        assertEquals((oldMessages + page.messages).takeLast(100), updated.messages)
        assertEquals("old-3", updated.messages.first().text)
        assertEquals("remote-3", updated.messages.last().text)
        assertEquals(13L, updated.lastRemoteId)
        assertEquals("job", updated.pendingJobId)
        assertEquals(true, updated.startNew)
        assertEquals(listOf(QueuedMessage("next")), updated.queued)
        assertEquals("out", updated.outgoingId)
        assertEquals(2, updated.unread)
    }

    @Test
    fun withRemoteDoesNotCountOldHistoryOrServerRenumbering() {
        val page = RemotePage(
            messages = listOf(ChatMessage(Author.BOT, "bot")),
            lastId = 11L,
            more = false
        )
        val conversation = Conversation(lastRemoteId = 10L)

        assertEquals(0, conversation.withRemote(page, isOpen = true).unread)
        assertEquals(0, Conversation().withRemote(page).unread)
        assertEquals(0, conversation.withRemote(page.copy(lastId = 10L)).unread)
        assertEquals(0, conversation.withRemote(page.copy(lastId = 9L)).unread)
        assertEquals(0, conversation.withRemote(page.copy(lastId = null)).unread)
    }

    @Test
    fun withRemoteAccumulatesUnreadBeyondHistoryLimit() {
        val firstPage = RemotePage(
            messages = (1..120).map { ChatMessage(Author.BOT, "bot-$it") },
            lastId = 2L,
            more = false
        )
        val secondPage = RemotePage(
            messages = listOf(ChatMessage(Author.BOT, "last")),
            lastId = 3L,
            more = false
        )

        val updated = Conversation(lastRemoteId = 1L)
            .withRemote(firstPage)
            .withRemote(secondPage)

        assertEquals(121, updated.unread)
        assertEquals(100, updated.messages.size)
    }

    @Test
    fun decodeConversationReadsLegacyAndMixedQueuedMessages() {
        val decoded = decodeConversation(
            "{\"queued\":[\"old\",{\"text\":\"new\",\"files\":[{\"id\":\"0123456789abcdef0123456789abcdef\",\"name\":\"report.pdf\",\"size\":12}]}]}"
        )

        assertEquals(
            listOf(
                QueuedMessage("old"),
                QueuedMessage(
                    "new",
                    listOf(ChatFile("0123456789abcdef0123456789abcdef", "report.pdf", 12L))
                )
            ),
            decoded?.queued
        )
    }

    @Test
    fun conversationJsonRoundTripPreservesFiles() {
        val file = ChatFile("0123456789abcdef0123456789abcdef", "report.pdf", 123L)
        val conversation = Conversation(
            messages = listOf(ChatMessage(Author.USER, "with file", files = listOf(file))),
            queued = listOf(QueuedMessage("next", listOf(file)))
        )

        val decoded = decodeConversation(encodeConversation(conversation))

        assertEquals(conversation, decoded)
        assertEquals(listOf(file), decoded?.messages?.single()?.files)
        assertEquals(listOf(file), decoded?.queued?.single()?.files)
    }

    @Test
    fun decodeConversationDefaultsMessageFilesToEmpty() {
        val decoded = decodeConversation(
            "{\"messages\":[{\"author\":\"USER\",\"text\":\"old\"}]}"
        )

        assertEquals(emptyList<ChatFile>(), decoded?.messages?.single()?.files)
    }
}
