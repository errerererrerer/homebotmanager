package com.errerererrerer.roost.chat

import androidx.lifecycle.viewModelScope
import com.errerererrerer.roost.R
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.http.SignedClient
import com.errerererrerer.roost.http.Transport
import com.errerererrerer.roost.security.FakeSigningKeys
import com.errerererrerer.roost.security.KeyRole
import com.errerererrerer.roost.security.RequestSigner
import java.util.Locale
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.cancel
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class ChatStatsTest {
    @After
    fun resetChatStatsMainDispatcher() {
        Dispatchers.resetMain()
    }

    @Test
    fun parsesCompleteChatJobStats() {
        val expected = MessageStats(outputTokens = 400, tokS = 200.0, responseS = 3.0)

        assertEquals(
            ChatJob("done", "answer", stats = expected),
            parseChatJob(
                "{\"status\":\"done\",\"text\":\"answer\",\"stats\":{\"output_tokens\":400,\"tok_s\":200.0,\"response_s\":3.0}}"
            )
        )
    }

    @Test
    fun parsesRemoteMessageStats() {
        val expected = MessageStats(outputTokens = 100, tokS = 50.0, responseS = 2.0)
        val page = parseRemotePage(
            "{\"messages\":[{\"id\":1,\"author\":\"bot\",\"text\":\"bot answer\",\"time\":100,\"stats\":{\"output_tokens\":100,\"tok_s\":50.0,\"response_s\":2.0}}],\"last_id\":1,\"more\":false}"
        )

        assertEquals(
            ChatMessage(Author.BOT, "bot answer", Origin.TELEGRAM, 100L, stats = expected, id = 1L),
            requireNotNull(page).messages.single()
        )
    }

    @Test
    fun formatsAvailableStatsAndOmitsMissingValues() {
        val message = ChatMessage(
            Author.BOT,
            "answer",
            stats = MessageStats(outputTokens = 420, tokS = 215.0, responseS = 2.0)
        )

        assertEquals(
            listOf(
                MessageStatPart(R.string.chat_stats_tokens, "420"),
                MessageStatPart(R.string.chat_stats_tok_s, "215"),
                MessageStatPart(R.string.chat_stats_response_s, "2")
            ),
            messageStatsParts(message, Locale.US)
        )
        assertEquals(
            listOf(MessageStatPart(R.string.chat_stats_tok_s, "0")),
            messageStatsParts(message.copy(stats = MessageStats(tokS = 0.0)), Locale.US)
        )
        assertEquals(
            emptyList<MessageStatPart>(),
            messageStatsParts(message.copy(stats = MessageStats()), Locale.US)
        )
        assertEquals(
            emptyList<MessageStatPart>(),
            messageStatsParts(message.copy(stats = null), Locale.US)
        )
    }

    @Test
    fun hidesStatsForUserAndScriptMessages() {
        val stats = MessageStats(outputTokens = 420)
        val expected = listOf(MessageStatPart(R.string.chat_stats_tokens, "420"))

        assertEquals(
            emptyList<MessageStatPart>(),
            messageStatsParts(ChatMessage(Author.USER, "question", stats = stats), Locale.US)
        )
        assertEquals(
            emptyList<MessageStatPart>(),
            messageStatsParts(
                ChatMessage(Author.BOT, "note", Origin.SCRIPT, stats = stats),
                Locale.US
            )
        )
        assertEquals(
            expected,
            messageStatsParts(
                ChatMessage(Author.BOT, "answer", Origin.TELEGRAM, stats = stats),
                Locale.US
            )
        )
    }

    @Test
    fun parsesPartialEmptyAndMissingStats() {
        val partial = parseChatJob(
            "{\"status\":\"done\",\"text\":\"answer\",\"stats\":{\"output_tokens\":120}}"
        )
        val empty = parseChatJob(
            "{\"status\":\"done\",\"text\":\"answer\",\"stats\":{}}"
        )
        val missing = parseChatJob("{\"status\":\"done\",\"text\":\"answer\"}")

        assertEquals(MessageStats(outputTokens = 120), requireNotNull(partial).stats)
        assertEquals(MessageStats(), requireNotNull(empty).stats)
        assertEquals(null, requireNotNull(missing).stats)
    }

    @Test
    fun decodesLegacyConversationWithoutStats() {
        val decoded = decodeConversation(
            "{\"messages\":[{\"author\":\"BOT\",\"text\":\"old answer\"}]}"
        )

        assertEquals(
            ChatMessage(Author.BOT, "old answer"),
            requireNotNull(decoded).messages.single()
        )
        assertEquals(null, requireNotNull(decoded).messages.single().stats)
    }

    @Test
    fun localDoneReplyKeepsStats() = runTest {
        Dispatchers.setMain(StandardTestDispatcher(testScheduler))
        val jobId = "0123456789abcdef0123456789abcdef"
        val transport = Transport { _, _, _, _ ->
            ApiResult.Success(
                "{\"status\":\"done\",\"text\":\"answer\",\"stats\":{\"output_tokens\":400,\"tok_s\":200.0,\"response_s\":3.0}}"
            )
        }
        val keys = FakeSigningKeys()
        keys.create(KeyRole.DEVICE)
        val client = SignedClient(
            transport,
            RequestSigner("device-id", { 1700000000L }, { "0123456789abcdef" }),
            keys,
            StandardTestDispatcher(testScheduler)
        )
        val store = object : ChatStore {
            var conversation = Conversation(pendingJobId = jobId)

            override suspend fun load(bot: String): Conversation = conversation

            override suspend fun save(bot: String, conversation: Conversation) {
                this.conversation = conversation
            }

            override suspend fun clear() {
                conversation = Conversation()
            }
        }
        val files = object : OutgoingFiles {
            override suspend fun add(source: FileSource): AddedFile = error("Unexpected add")
            override suspend fun read(id: String, offset: Long, limit: Int): ByteArray? =
                error("Unexpected read")
            override suspend fun delete(id: String): Unit = error("Unexpected delete")
            override suspend fun clear(): Unit = error("Unexpected clear")
        }
        val viewModel = ChatViewModel("bot-coder", client, store, files)

        runCurrent()

        val expected = ChatMessage(
            Author.BOT,
            "answer",
            stats = MessageStats(outputTokens = 400, tokS = 200.0, responseS = 3.0),
            jobId = jobId
        )
        assertEquals(listOf(expected), viewModel.state.value.conversation.messages)
        assertEquals(listOf(expected), store.conversation.messages)
        viewModel.viewModelScope.cancel()
    }
}
