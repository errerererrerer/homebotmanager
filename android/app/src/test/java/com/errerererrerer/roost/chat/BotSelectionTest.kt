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
    fun returnsNullForEmptyList() {
        assertEquals(null, selectBot(emptyList(), "bot-one"))
    }

    @Test
    fun selectsOnlyBotWithoutSelection() {
        assertEquals("bot-one", selectBot(listOf(bots[0]), null))
    }

    @Test
    fun returnsListWhenThereIsNoSelection() {
        assertEquals(null, selectBot(bots, null))
    }

    @Test
    fun keepsSelectedBotWhenItIsOnList() {
        assertEquals("bot-two", selectBot(bots, "bot-two"))
    }

    @Test
    fun returnsListWhenSelectedBotIsMissing() {
        assertEquals(null, selectBot(bots, "missing"))
    }

    @Test
    fun returnsListAfterReturnWithMultipleBots() {
        assertEquals(null, selectBot(bots, null))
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
    fun returnsListWhenRequestedAndSelectedBotsAreMissing() {
        assertEquals(null, selectBot(bots, "missing", "missing"))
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
    fun returnsListWhenOpenBotDisappearsAndTwoRemain() {
        assertEquals(null, selectBot(bots, "bot-three"))
    }

    @Test
    fun selectsOnlyBotWhenOpenBotDisappears() {
        assertEquals("bot-one", selectBot(listOf(bots[0]), "bot-two"))
    }

    @Test
    fun usesSelectionRulesWhenRequestedBotIsNull() {
        assertEquals("bot-two", selectBot(bots, "bot-two", null))
        assertEquals(null, selectBot(bots, "missing", null))
        assertEquals(null, selectBot(bots, null, null))
    }

    @Test
    fun showsChatBottomBarForListAndSingleBot() {
        assertEquals(true, shouldShowChatBottomBar(null, 0))
        assertEquals(true, shouldShowChatBottomBar("bot-one", 1))
        assertEquals(false, shouldShowChatBottomBar("bot-one", 2))
        assertEquals(true, shouldShowChatBottomBar(null, 2))
    }
}
