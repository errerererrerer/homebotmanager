package com.errerererrerer.roost.language

import android.content.Context
import android.content.SharedPreferences
import android.content.res.Configuration
import com.errerererrerer.roost.R
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.withContext

interface LanguageStore {
    fun load(): String?
    suspend fun save(code: String)
}

class PreferencesLanguageStore(
    private val context: Context,
    private val dispatcher: CoroutineDispatcher
) : LanguageStore {
    private fun preferences(): SharedPreferences =
        context.getSharedPreferences("language", Context.MODE_PRIVATE)

    override fun load(): String? = preferences().getString("code", null)

    override suspend fun save(code: String) {
        withContext(dispatcher) {
            check(
                preferences().edit()
                    .putString("code", code)
                    .commit()
            ) { "Could not save language preference" }
        }
    }
}

class LanguageManager(private val store: LanguageStore) {
    private val mutableCurrent = MutableStateFlow(languageForCode(store.load()))
    val current: StateFlow<LanguageOption> = mutableCurrent

    suspend fun select(option: LanguageOption) {
        store.save(option.code)
        mutableCurrent.value = option
    }

    fun localizedContext(context: Context, option: LanguageOption = current.value): Context {
        val configuration = Configuration()
        configuration.fontScale = 0f
        configuration.setLocale(option.locale)
        return context.createConfigurationContext(configuration)
    }

    fun languageName(context: Context, option: LanguageOption): String =
        localizedContext(context, option).getString(R.string.language_name)
}
