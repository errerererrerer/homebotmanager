package com.errerererrerer.roost.home

import org.junit.Assert.assertEquals
import org.junit.Test

class HomeWatchTest {
    @Test
    fun settingsOpenRefreshesStatusAndStopsUsageWatching() {
        assertEquals(true, shouldWatchStatus(HomeTab.STATUS, statusLoaded = true, settingsOpen = true, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.STATUS, statusLoaded = false, settingsOpen = true, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.CHAT, statusLoaded = true, settingsOpen = true, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.CHAT, statusLoaded = false, settingsOpen = true, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.APPROVALS, statusLoaded = true, settingsOpen = true, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.APPROVALS, statusLoaded = false, settingsOpen = true, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.USAGE, statusLoaded = true, settingsOpen = true, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.USAGE, statusLoaded = false, settingsOpen = true, historyOpen = false))
        assertEquals(false, shouldWatchUsage(HomeTab.USAGE, settingsOpen = true))
    }

    @Test
    fun historyOpenStopsStatusWatching() {
        assertEquals(false, shouldWatchStatus(HomeTab.STATUS, statusLoaded = true, settingsOpen = false, historyOpen = true))
        assertEquals(false, shouldWatchStatus(HomeTab.STATUS, statusLoaded = false, settingsOpen = false, historyOpen = true))
        assertEquals(false, shouldWatchStatus(HomeTab.CHAT, statusLoaded = true, settingsOpen = false, historyOpen = true))
        assertEquals(false, shouldWatchStatus(HomeTab.CHAT, statusLoaded = false, settingsOpen = false, historyOpen = true))
        assertEquals(false, shouldWatchStatus(HomeTab.APPROVALS, statusLoaded = true, settingsOpen = false, historyOpen = true))
        assertEquals(false, shouldWatchStatus(HomeTab.APPROVALS, statusLoaded = false, settingsOpen = false, historyOpen = true))
        assertEquals(false, shouldWatchStatus(HomeTab.USAGE, statusLoaded = true, settingsOpen = false, historyOpen = true))
        assertEquals(false, shouldWatchStatus(HomeTab.USAGE, statusLoaded = false, settingsOpen = false, historyOpen = true))
    }

    @Test
    fun closedSettingsPreserveStatusWatchingRules() {
        assertEquals(true, shouldWatchStatus(HomeTab.STATUS, statusLoaded = true, settingsOpen = false, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.STATUS, statusLoaded = false, settingsOpen = false, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.CHAT, statusLoaded = true, settingsOpen = false, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.CHAT, statusLoaded = false, settingsOpen = false, historyOpen = false))
        assertEquals(false, shouldWatchStatus(HomeTab.APPROVALS, statusLoaded = true, settingsOpen = false, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.APPROVALS, statusLoaded = false, settingsOpen = false, historyOpen = false))
        assertEquals(false, shouldWatchStatus(HomeTab.USAGE, statusLoaded = true, settingsOpen = false, historyOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.USAGE, statusLoaded = false, settingsOpen = false, historyOpen = false))
    }

    @Test
    fun closedSettingsWatchUsageOnlyOnUsageTab() {
        assertEquals(false, shouldWatchUsage(HomeTab.STATUS, settingsOpen = false))
        assertEquals(false, shouldWatchUsage(HomeTab.CHAT, settingsOpen = false))
        assertEquals(false, shouldWatchUsage(HomeTab.APPROVALS, settingsOpen = false))
        assertEquals(true, shouldWatchUsage(HomeTab.USAGE, settingsOpen = false))
    }

    @Test
    fun unreadWatchingStopsForSettingsAndHistory() {
        assertEquals(true, shouldWatchUnread(false, false))
        assertEquals(false, shouldWatchUnread(true, false))
        assertEquals(false, shouldWatchUnread(false, true))
        assertEquals(false, shouldWatchUnread(true, true))
    }
}
