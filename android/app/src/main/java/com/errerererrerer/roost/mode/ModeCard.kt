package com.errerererrerer.roost.mode

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
import com.errerererrerer.roost.status.ModelDisplayState
import com.errerererrerer.roost.status.ModelInfo
import com.errerererrerer.roost.status.modelDisplayState
import com.errerererrerer.roost.status.modelProgram
import com.errerererrerer.roost.status.modelStateColorRole
import com.errerererrerer.roost.status.modelUsedByBots
import com.errerererrerer.roost.status.stateRoleColor
import com.errerererrerer.roost.status.statusBelowName
import com.errerererrerer.roost.theme.SecondaryButton
import com.errerererrerer.roost.theme.StateLabel

@Composable
fun ModeCard(
    state: ModeState,
    currentMode: String,
    models: List<ModelInfo>,
    targetMode: String?,
    onSwitch: (String) -> Unit,
    onDismiss: () -> Unit,
    readOnly: Boolean = false,
    modifier: Modifier = Modifier
) {
    val busy = state is ModeState.Unlocking || state is ModeState.Switching
    Column(
        modifier = modifier.padding(vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        models.forEach { model ->
            ModelRow(
                model = model,
                models = models,
                currentMode = currentMode,
                busy = busy,
                readOnly = readOnly,
                onSwitch = onSwitch
            )
        }
        when (state) {
            ModeState.Idle -> Unit
            ModeState.Unlocking -> {
                CircularProgressIndicator()
                Text(text = stringResource(R.string.mode_unlocking))
                val requestedMode = targetMode
                if (requestedMode != null) {
                    Text(
                        text = stringResource(
                            R.string.mode_switching,
                            modeLabel(models, requestedMode)
                        )
                    )
                }
            }
            is ModeState.Switching -> {
                CircularProgressIndicator()
                Text(
                    text = stringResource(
                        R.string.mode_switching,
                        modeLabel(models, state.mode)
                    )
                )
                if (state.offline) {
                    Text(text = stringResource(R.string.mode_offline_waiting))
                }
            }
            is ModeState.Done -> {
                Text(
                    text = stringResource(
                        R.string.mode_done,
                        modeLabel(models, state.mode)
                    )
                )
                TextButton(onClick = onDismiss) {
                    Text(text = stringResource(R.string.mode_dismiss))
                }
            }
            is ModeState.Failed -> {
                Text(
                    text = stringResource(modeErrorText(state.error)),
                    color = MaterialTheme.colorScheme.error
                )
                when (state.restore) {
                    ModeRestore.RESTORED -> Text(
                        text = stringResource(R.string.mode_previous_restored)
                    )
                    ModeRestore.NOT_RESTORED -> Text(
                        text = stringResource(R.string.mode_previous_not_restored)
                    )
                    null -> {
                        val reason = state.reason
                        if (reason != null) {
                            Text(text = reason)
                        }
                    }
                }
                TextButton(onClick = onDismiss) {
                    Text(text = stringResource(R.string.mode_dismiss))
                }
            }
        }
    }
}

@Composable
private fun ModelRow(
    model: ModelInfo,
    models: List<ModelInfo>,
    currentMode: String,
    busy: Boolean,
    readOnly: Boolean,
    onSwitch: (String) -> Unit
) {
    val displayState = modelDisplayState(model)
    val stateBelowName = statusBelowName(LocalConfiguration.current.fontScale)
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Column(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(2.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = modeLabel(models, model.id),
                    modifier = Modifier.weight(1f)
                )
                if (!stateBelowName) {
                    ModelStateLabel(displayState)
                }
            }
            if (stateBelowName) {
                ModelStateLabel(displayState)
            }
            modelProgram(model)?.let { program ->
                Text(text = program)
            }
            if (modelUsedByBots(currentMode, model)) {
                Text(text = stringResource(R.string.model_used_by_bots))
            }
        }
        if (!readOnly && !modelUsedByBots(currentMode, model)) {
            SecondaryButton(
                text = stringResource(R.string.mode_confirm),
                onClick = { onSwitch(model.id) },
                enabled = !busy
            )
        }
    }
}

@Composable
private fun ModelStateLabel(displayState: ModelDisplayState) {
    val text = modelDisplayText(displayState)
    if (text != null) {
        StateLabel(
            text = stringResource(text),
            color = stateRoleColor(
                modelStateColorRole(
                    when (displayState) {
                        ModelDisplayState.IN_MEMORY, ModelDisplayState.ACTIVE -> "active"
                        ModelDisplayState.ON_DISK, ModelDisplayState.INACTIVE -> "inactive"
                        ModelDisplayState.UNKNOWN -> "unknown"
                        ModelDisplayState.NONE -> null
                    }
                )
            )
        )
    }
}

private fun modelDisplayText(state: ModelDisplayState): Int? = when (state) {
    ModelDisplayState.IN_MEMORY -> R.string.model_loaded
    ModelDisplayState.ON_DISK -> R.string.model_on_disk
    ModelDisplayState.ACTIVE -> R.string.model_active
    ModelDisplayState.INACTIVE -> R.string.model_inactive
    ModelDisplayState.UNKNOWN -> R.string.model_unknown
    ModelDisplayState.NONE -> null
}

private fun modeLabel(models: List<ModelInfo>, mode: String): String =
    models.firstOrNull { it.id == mode }?.label?.ifEmpty { mode } ?: mode

private fun modeErrorText(error: ModeError): Int = when (error) {
    ModeError.NO_KEY -> R.string.mode_error_no_key
    ModeError.UNLOCK_UNAVAILABLE -> R.string.mode_error_unlock_unavailable
    ModeError.OFFLINE -> R.string.mode_error_offline
    ModeError.BUSY -> R.string.mode_error_busy
    ModeError.BOTS_BUSY -> R.string.mode_error_bots_busy
    ModeError.ORDER_RUNNING -> R.string.mode_error_order_running
    ModeError.BOT_SETTINGS_NOT_SUPPORTED -> R.string.mode_error_bot_settings_not_supported
    ModeError.CONTEXT_TOO_SMALL -> R.string.mode_error_context_too_small
    ModeError.UNLOAD_FAILED -> R.string.mode_error_unload_failed
    ModeError.LOAD_FAILED -> R.string.mode_error_load_failed
    ModeError.TEST_FAILED -> R.string.mode_error_test_failed
    ModeError.BOT_SETTINGS_NOT_SAVED -> R.string.mode_error_bot_settings_not_saved
    ModeError.UNPAIRED -> R.string.mode_error_unpaired
    ModeError.SCRIPT -> R.string.mode_error_script
    ModeError.FORGOTTEN -> R.string.mode_error_forgotten
    ModeError.SERVER -> R.string.mode_error_server
}
