package com.errerererrerer.homebotmanager.chat

import com.errerererrerer.homebotmanager.status.BotEntry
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
}
