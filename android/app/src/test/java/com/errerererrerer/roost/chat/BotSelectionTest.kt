package com.errerererrerer.roost.chat

import com.errerererrerer.roost.status.BotEntry
import org.junit.Assert.assertEquals
import org.junit.Test

class BotSelectionTest {
    private val bots = listOf(
        BotEntry("bot-one", "One"),
        BotEntry("bot-two", "Two")
    )

    @Test
    fun keepsSelectedBotWhenItIsOnList() {
        assertEquals("bot-two", selectBot(bots, "bot-two"))
    }

    @Test
    fun fallsBackToFirstBotWhenSelectedBotIsMissing() {
        assertEquals("bot-one", selectBot(bots, "missing"))
    }

    @Test
    fun selectsFirstBotWhenThereIsNoSelection() {
        assertEquals("bot-one", selectBot(bots, null))
    }

    @Test
    fun returnsNullForEmptyList() {
        assertEquals(null, selectBot(emptyList(), "bot-one"))
    }

    @Test
    fun prioritizesRequestedBotOverSelectedBot() {
        assertEquals("bot-two", selectBot(bots, "bot-one", "bot-two"))
    }

    @Test
    fun prioritizesRequestedBotWithoutSelectedBot() {
        assertEquals("bot-two", selectBot(bots, null, "bot-two"))
    }

    @Test
    fun ignoresMissingRequestedBotWhenSelectedBotIsAvailable() {
        assertEquals("bot-two", selectBot(bots, "bot-two", "missing"))
    }

    @Test
    fun fallsBackToFirstBotWhenRequestedAndSelectedBotsAreMissing() {
        assertEquals("bot-one", selectBot(bots, "missing", "missing"))
    }

    @Test
    fun returnsNullForEmptyListWithRequestedBot() {
        assertEquals(null, selectBot(emptyList(), "bot-one", "bot-two"))
    }

    @Test
    fun keepsSelectedBotAfterRequestedBotIsHandled() {
        assertEquals("bot-one", selectBot(bots, "bot-one", null))
    }

    @Test
    fun usesExistingSelectionRulesWhenRequestedBotIsNull() {
        assertEquals("bot-two", selectBot(bots, "bot-two", null))
        assertEquals("bot-one", selectBot(bots, "missing", null))
        assertEquals("bot-one", selectBot(bots, null, null))
    }
}
