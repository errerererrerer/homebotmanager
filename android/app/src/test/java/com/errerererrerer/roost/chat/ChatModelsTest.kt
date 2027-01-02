package com.errerererrerer.roost.chat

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
    fun savedConversationKeepsOnlyLastHundredMessages() {
        val conversation = (1..101).fold(
            Conversation(pendingJobId = "job-1", startNew = true)
        ) { current, index ->
            current.withMessage(ChatMessage(Author.USER, "message-$index"))
        }

        assertEquals(101, conversation.messages.size)
        val saved = requireNotNull(decodeConversation(encodeConversation(conversation)))
        assertEquals(100, saved.messages.size)
        assertEquals("message-2", saved.messages.first().text)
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
                    ChatMessage(Author.USER, "hello", Origin.TELEGRAM, 100L, id = 1L),
                    ChatMessage(Author.BOT, "answer", Origin.TELEGRAM, 101L, id = 2L),
                    ChatMessage(Author.BOT, "note", Origin.SCRIPT, 102L, id = 3L)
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
    fun withRemoteAppendsMessagesAndPreservesSendingState() {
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

        assertEquals(oldMessages + page.messages, updated.messages)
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
        assertEquals(121, updated.messages.size)
    }

    @Test
    fun parseRemotePageReadsHistoryFields() {
        val page = parseRemotePage(
            "{\"messages\":[{\"id\":5,\"author\":\"user\",\"origin\":\"app\",\"text\":\"question\",\"time\":9,\"job_id\":\"job\",\"files\":[{\"id\":\"f\",\"name\":\"a.txt\",\"size\":3}]},{\"id\":6,\"author\":\"script\",\"origin\":\"pc\",\"text\":\"note\",\"time\":9}],\"first_id\":2,\"last_id\":6,\"more\":false,\"reset\":true,\"context\":{\"used_tokens\":50,\"summary_at_tokens\":200,\"summarized_before\":5}}"
        )

        assertEquals(
            RemotePage(
                messages = listOf(
                    ChatMessage(
                        Author.USER,
                        "question",
                        Origin.APP,
                        9L,
                        files = listOf(ChatFile("f", "a.txt", 3L)),
                        id = 5L,
                        jobId = "job"
                    ),
                    ChatMessage(Author.BOT, "note", Origin.SCRIPT, 9L, id = 6L)
                ),
                lastId = 6L,
                more = false,
                firstId = 2L,
                reset = true,
                context = ConversationContext(50L, 200L, 5L)
            ),
            page
        )
    }

    @Test
    fun contextPercentNeedsBothNumbersAndStaysInRange() {
        assertEquals(25, ConversationContext(50L, 200L).percent)
        assertEquals(100, ConversationContext(900L, 200L).percent)
        assertEquals(null, ConversationContext(null, 200L).percent)
        assertEquals(null, ConversationContext(50L, null).percent)
        assertEquals(null, ConversationContext(50L, 0L).percent)
    }

    @Test
    fun ownMessagesFromHistoryReplaceTheLocalCopies() {
        val stats = MessageStats(outputTokens = 5)
        val local = Conversation(lastRemoteId = 4L)
            .withMessage(ChatMessage(Author.USER, "question", jobId = "job"))
            .withMessage(ChatMessage(Author.BOT, "answer", stats = stats, jobId = "job"))
        val question = ChatMessage(Author.USER, "question", time = 9L, id = 5L, jobId = "job")
        val answer = ChatMessage(Author.BOT, "answer", time = 9L, id = 6L, jobId = "job")
        val page = RemotePage(listOf(question, answer), lastId = 6L, more = false, firstId = 1L)

        val updated = local.withRemote(page)

        assertEquals(listOf(question, answer.copy(stats = stats)), updated.messages)
        assertEquals(0, updated.unread)
        assertEquals(1L, updated.firstRemoteId)
        assertEquals(updated, updated.withMessage(ChatMessage(Author.BOT, "answer", jobId = "job")))
    }

    @Test
    fun firstHistoryPageAndResetReplaceOldMessages() {
        val old = listOf(ChatMessage(Author.BOT, "old"))
        val page = RemotePage(
            listOf(ChatMessage(Author.BOT, "from PC", id = 3L)),
            lastId = 3L,
            more = false
        )

        assertEquals(page.messages, Conversation(messages = old).withRemote(page).messages)
        val reset = Conversation(messages = old, lastRemoteId = 90L).withRemote(page.copy(reset = true))
        assertEquals(page.messages, reset.messages)
        assertEquals(3L, reset.lastRemoteId)
        assertEquals(0, reset.unread)
    }

    @Test
    fun olderMessagesAreAddedInFrontUntilTheFirstOne() {
        val current = Conversation(
            messages = listOf(ChatMessage(Author.BOT, "five", id = 5L)),
            lastRemoteId = 5L,
            firstRemoteId = 2L
        )
        assertEquals(true, current.hasOlder)

        val updated = current.withOlder(
            RemotePage(
                listOf(
                    ChatMessage(Author.USER, "two", id = 2L),
                    ChatMessage(Author.BOT, "five", id = 5L)
                ),
                lastId = 5L,
                more = true,
                firstId = 2L
            )
        )

        assertEquals(listOf("two", "five"), updated.messages.map { it.text })
        assertEquals(false, updated.hasOlder)
        assertEquals(false, Conversation().hasOlder)
        assertEquals(false, Conversation(lastRemoteId = 0L, firstRemoteId = 0L).hasOlder)
        assertEquals(true, Conversation(lastRemoteId = 5L, firstRemoteId = 2L).hasOlder)
    }

    @Test
    fun remotePositionOfOlderAppVersionsIsIgnored() {
        assertEquals(null, decodeConversation("{\"lastRemoteId\":38000}")?.lastRemoteId)
    }

    @Test
    fun messageKeysAreNeverRepeated() {
        val messages = listOf(
            ChatMessage(Author.USER, "a", id = 1L, jobId = "job"),
            ChatMessage(Author.BOT, "b", id = 2L, jobId = "job"),
            ChatMessage(Author.BOT, "c", id = 3L),
            ChatMessage(Author.BOT, "c", id = 3L),
            ChatMessage(Author.BOT, "d")
        )

        assertEquals(
            listOf("job-USER-job", "job-BOT-job", "id-3", "repeated-3", "index-4"),
            messageKeys(messages)
        )
    }

    @Test
    fun summaryMarkerStandsBeforeTheFirstWholeMessage() {
        val messages = listOf(
            ChatMessage(Author.USER, "a", id = 4L),
            ChatMessage(Author.BOT, "b"),
            ChatMessage(Author.USER, "c", id = 6L)
        )

        assertEquals(2, summaryMarkerIndex(messages, 5L))
        assertEquals(null, summaryMarkerIndex(messages, 4L))
        assertEquals(null, summaryMarkerIndex(messages, 7L))
        assertEquals(null, summaryMarkerIndex(messages, null))
    }

    @Test
    fun messageChangeTellsOlderNewAndOwnMessagesApart() {
        val first = ChatMessage(Author.BOT, "first", id = 5L)
        val sent = ChatMessage(Author.USER, "sent", jobId = "job")
        val older = ChatMessage(Author.USER, "older", id = 2L)
        val script = ChatMessage(Author.BOT, "script", Origin.SCRIPT, id = 7L)

        assertEquals(MessageChange(0, true, true), messageChange(listOf(first), listOf(first, sent)))
        assertEquals(
            MessageChange(0, false, false),
            messageChange(listOf(first, sent), listOf(first, sent.copy(id = 6L, time = 9L)))
        )
        assertEquals(MessageChange(1, false, false), messageChange(listOf(first), listOf(older, first)))
        assertEquals(MessageChange(0, true, false), messageChange(listOf(first), listOf(first, script)))
        assertEquals(MessageChange(0, true, true), messageChange(listOf(first), listOf(older)))
        assertEquals(MessageChange(0, true, false), messageChange(emptyList(), listOf(first)))
        assertEquals(MessageChange(0, false, false), messageChange(listOf(first), emptyList()))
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
