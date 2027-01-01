package com.errerererrerer.roost.theme

import android.content.Context
import android.content.SharedPreferences
import android.content.res.Configuration
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.errerererrerer.roost.R
import java.util.Locale
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.withContext

enum class AppearanceOption(val code: String) {
    LIGHT("light"),
    DARK("dark"),
    SYSTEM("system")
}

fun appearanceForCode(code: String?): AppearanceOption = when (code) {
    "light" -> AppearanceOption.LIGHT
    "dark" -> AppearanceOption.DARK
    "system" -> AppearanceOption.SYSTEM
    else -> AppearanceOption.SYSTEM
}

interface AppearanceStore {
    fun load(): String?
    suspend fun save(code: String)
}

class PreferencesAppearanceStore(
    private val context: Context,
    private val dispatcher: CoroutineDispatcher
) : AppearanceStore {
    private fun preferences(): SharedPreferences =
        context.getSharedPreferences("appearance", Context.MODE_PRIVATE)

    override fun load(): String? = preferences().getString("code", null)

    override suspend fun save(code: String) {
        withContext(dispatcher) {
            check(
                preferences().edit()
                    .putString("code", code)
                    .commit()
            ) { "Could not save appearance preference" }
        }
    }
}

class AppearanceManager(private val store: AppearanceStore) {
    private val mutableCurrent = MutableStateFlow(appearanceForCode(store.load()))
    val current: StateFlow<AppearanceOption> = mutableCurrent

    suspend fun select(option: AppearanceOption) {
        store.save(option.code)
        mutableCurrent.value = option
    }

    fun themedContext(
        context: Context,
        locale: Locale,
        option: AppearanceOption = current.value
    ): Context {
        val configuration = Configuration()
        configuration.fontScale = 0f
        configuration.setLocale(locale)
        nightModeBit(option)?.let { configuration.uiMode = it }
        return context.createConfigurationContext(configuration)
    }
}

fun nightModeBit(option: AppearanceOption): Int? = when (option) {
    AppearanceOption.LIGHT -> Configuration.UI_MODE_NIGHT_NO
    AppearanceOption.DARK -> Configuration.UI_MODE_NIGHT_YES
    AppearanceOption.SYSTEM -> null
}

@Composable
fun AppearanceSelector(
    appearanceManager: AppearanceManager,
    onSelect: (AppearanceOption) -> Unit,
    modifier: Modifier = Modifier
) {
    val current by appearanceManager.current.collectAsStateWithLifecycle()
    var expanded by remember { mutableStateOf(false) }

    Box(modifier = modifier) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(
                text = stringResource(R.string.appearance_label),
                modifier = Modifier.weight(1f)
            )
            TextButton(
                onClick = { expanded = true },
                modifier = Modifier.heightIn(min = 48.dp)
            ) {
                Text(text = stringResource(appearanceLabelResource(current)))
            }
        }
        DropdownMenu(
            expanded = expanded,
            onDismissRequest = { expanded = false }
        ) {
            AppearanceOption.entries.forEach { option ->
                DropdownMenuItem(
                    text = {
                        Text(text = stringResource(appearanceLabelResource(option)))
                    },
                    onClick = {
                        expanded = false
                        onSelect(option)
                    },
                    modifier = Modifier.heightIn(min = 48.dp)
                )
            }
        }
    }
}

private fun appearanceLabelResource(option: AppearanceOption): Int = when (option) {
    AppearanceOption.LIGHT -> R.string.appearance_light
    AppearanceOption.DARK -> R.string.appearance_dark
    AppearanceOption.SYSTEM -> R.string.appearance_system
}
