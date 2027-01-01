package com.errerererrerer.roost.home

internal fun shouldWatchStatus(
    tab: HomeTab,
    statusLoaded: Boolean,
    settingsOpen: Boolean,
    historyOpen: Boolean
): Boolean = when {
    settingsOpen -> true
    historyOpen -> false
    else -> tab == HomeTab.STATUS || tab == HomeTab.CHAT || !statusLoaded
}

internal fun shouldWatchUnread(settingsOpen: Boolean, historyOpen: Boolean): Boolean =
    !settingsOpen && !historyOpen

internal fun shouldWatchUsage(tab: HomeTab, settingsOpen: Boolean): Boolean =
    !settingsOpen && tab == HomeTab.USAGE
