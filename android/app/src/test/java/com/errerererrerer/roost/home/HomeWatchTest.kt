package com.errerererrerer.roost.home

import org.junit.Assert.assertEquals
import org.junit.Test

class HomeWatchTest {
    @Test
    fun settingsOpenStopsStatusAndUsageWatching() {
        assertEquals(false, shouldWatchStatus(HomeTab.STATUS, statusLoaded = true, settingsOpen = true))
        assertEquals(false, shouldWatchStatus(HomeTab.CHAT, statusLoaded = true, settingsOpen = true))
        assertEquals(false, shouldWatchStatus(HomeTab.APPROVALS, statusLoaded = false, settingsOpen = true))
        assertEquals(false, shouldWatchStatus(HomeTab.USAGE, statusLoaded = false, settingsOpen = true))
        assertEquals(false, shouldWatchUsage(HomeTab.USAGE, settingsOpen = true))
    }

    @Test
    fun closedSettingsPreserveStatusWatchingRules() {
        assertEquals(true, shouldWatchStatus(HomeTab.STATUS, statusLoaded = true, settingsOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.STATUS, statusLoaded = false, settingsOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.CHAT, statusLoaded = true, settingsOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.CHAT, statusLoaded = false, settingsOpen = false))
        assertEquals(false, shouldWatchStatus(HomeTab.APPROVALS, statusLoaded = true, settingsOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.APPROVALS, statusLoaded = false, settingsOpen = false))
        assertEquals(false, shouldWatchStatus(HomeTab.USAGE, statusLoaded = true, settingsOpen = false))
        assertEquals(true, shouldWatchStatus(HomeTab.USAGE, statusLoaded = false, settingsOpen = false))
    }

    @Test
    fun closedSettingsWatchUsageOnlyOnUsageTab() {
        assertEquals(false, shouldWatchUsage(HomeTab.STATUS, settingsOpen = false))
        assertEquals(false, shouldWatchUsage(HomeTab.CHAT, settingsOpen = false))
        assertEquals(false, shouldWatchUsage(HomeTab.APPROVALS, settingsOpen = false))
        assertEquals(true, shouldWatchUsage(HomeTab.USAGE, settingsOpen = false))
    }
}
