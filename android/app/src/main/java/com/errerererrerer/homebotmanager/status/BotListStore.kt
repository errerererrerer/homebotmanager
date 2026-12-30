package com.errerererrerer.homebotmanager.status

import android.content.Context
import android.content.SharedPreferences
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.withContext
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

interface BotListStore {
    suspend fun load(): List<BotEntry>
    suspend fun save(bots: List<BotEntry>)
    suspend fun clear()
}

class PreferencesBotListStore(
    private val context: Context,
    private val dispatcher: CoroutineDispatcher
) : BotListStore {
    private fun preferences(): SharedPreferences =
        context.getSharedPreferences("bot_list", Context.MODE_PRIVATE)

    override suspend fun load(): List<BotEntry> = withContext(dispatcher) {
        try {
            val saved = preferences().getString("bots", null) ?: return@withContext emptyList()
            botListJson.decodeFromString(ListSerializer(BotEntry.serializer()), saved)
        } catch (_: IllegalArgumentException) {
            emptyList()
        } catch (_: ClassCastException) {
            emptyList()
        }
    }

    override suspend fun save(bots: List<BotEntry>) {
        val encoded = botListJson.encodeToString(ListSerializer(BotEntry.serializer()), bots)
        withContext(dispatcher) {
            check(
                preferences().edit()
                    .putString("bots", encoded)
                    .commit()
            ) { "Could not save bot list" }
        }
    }

    override suspend fun clear() {
        withContext(dispatcher) {
            check(preferences().edit().clear().commit()) { "Could not clear bot list" }
        }
    }
}

private val botListJson = Json { ignoreUnknownKeys = true }
