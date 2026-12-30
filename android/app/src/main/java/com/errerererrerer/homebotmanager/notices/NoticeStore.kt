package com.errerererrerer.homebotmanager.notices

import android.content.Context
import android.content.SharedPreferences
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.withContext

interface NoticeStore {
    suspend fun enabled(): Boolean
    suspend fun setEnabled(enabled: Boolean)
    suspend fun loadSeen(): String?
    suspend fun saveSeen(seen: String?)
    suspend fun clear()
}

class PreferencesNoticeStore(
    private val context: Context,
    private val dispatcher: CoroutineDispatcher
) : NoticeStore {
    private fun preferences(): SharedPreferences =
        context.getSharedPreferences("notices", Context.MODE_PRIVATE)

    override suspend fun enabled(): Boolean = withContext(dispatcher) {
        preferences().getBoolean("enabled", false)
    }

    override suspend fun setEnabled(enabled: Boolean) {
        withContext(dispatcher) {
            check(
                preferences().edit()
                    .putBoolean("enabled", enabled)
                    .remove("seen")
                    .commit()
            ) { "Could not save notice preference" }
        }
    }

    override suspend fun loadSeen(): String? = withContext(dispatcher) {
        preferences().getString("seen", null)
    }

    override suspend fun saveSeen(seen: String?) {
        withContext(dispatcher) {
            val editor = preferences().edit()
            if (seen == null) {
                editor.remove("seen")
            } else {
                editor.putString("seen", seen)
            }
            check(editor.commit()) { "Could not save notice cursor" }
        }
    }

    override suspend fun clear() {
        withContext(dispatcher) {
            check(preferences().edit().clear().commit()) { "Could not clear notices" }
        }
    }
}
