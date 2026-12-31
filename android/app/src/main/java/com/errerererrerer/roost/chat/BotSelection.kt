package com.errerererrerer.roost.chat

import com.errerererrerer.roost.status.BotEntry

internal fun selectBot(bots: List<BotEntry>, selected: String?): String? =
    bots.firstOrNull { it.name == selected }?.name ?: bots.firstOrNull()?.name
