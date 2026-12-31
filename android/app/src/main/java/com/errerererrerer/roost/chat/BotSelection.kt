package com.errerererrerer.roost.chat

import com.errerererrerer.roost.status.BotEntry

internal fun selectBot(
    bots: List<BotEntry>,
    selected: String?,
    requestedBot: String? = null
): String? {
    val requested = bots.firstOrNull { it.name == requestedBot }
    if (requested != null) return requested.name
    if (bots.size == 1) return bots[0].name
    return bots.firstOrNull { it.name == selected }?.name
}

internal fun shouldShowChatBottomBar(bot: String?, botsCount: Int): Boolean =
    bot == null || botsCount == 1
