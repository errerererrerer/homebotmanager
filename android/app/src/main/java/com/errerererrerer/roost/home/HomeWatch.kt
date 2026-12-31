package com.errerererrerer.roost.home

internal fun shouldWatchStatus(
    tab: HomeTab,
    statusLoaded: Boolean,
    settingsOpen: Boolean
): Boolean = !settingsOpen && (tab == HomeTab.STATUS || tab == HomeTab.CHAT || !statusLoaded)

internal fun shouldWatchUsage(tab: HomeTab, settingsOpen: Boolean): Boolean =
    !settingsOpen && tab == HomeTab.USAGE
