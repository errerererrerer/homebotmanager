package com.errerererrerer.homebotmanager.chat

import android.content.Context
import android.content.SharedPreferences
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.withContext

interface ChatStore {
    suspend fun load(bot: String): Conversation
    suspend fun save(bot: String, conversation: Conversation)
    suspend fun clear()
}

class PreferencesChatStore(
    private val context: Context,
    private val dispatcher: CoroutineDispatcher
) : ChatStore {
    private fun preferences(): SharedPreferences =
        context.getSharedPreferences("chat", Context.MODE_PRIVATE)

    override suspend fun load(bot: String): Conversation = withContext(dispatcher) {
        val saved = preferences().getString(bot, null) ?: return@withContext Conversation()
        decodeConversation(saved) ?: Conversation()
    }

    override suspend fun save(bot: String, conversation: Conversation) {
        val encoded = encodeConversation(conversation)
        withContext(dispatcher) {
            check(
                preferences().edit()
                    .putString(bot, encoded)
                    .commit()
            ) { "Could not save conversation" }
        }
    }

    override suspend fun clear() {
        withContext(dispatcher) {
            check(preferences().edit().clear().commit()) { "Could not clear conversations" }
        }
    }
}
