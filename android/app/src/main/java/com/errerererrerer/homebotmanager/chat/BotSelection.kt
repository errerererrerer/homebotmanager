package com.errerererrerer.homebotmanager.chat

import com.errerererrerer.homebotmanager.status.BotEntry

internal fun selectBot(bots: List<BotEntry>, selected: String?): String? =
    bots.firstOrNull { it.name == selected }?.name ?: bots.firstOrNull()?.name
