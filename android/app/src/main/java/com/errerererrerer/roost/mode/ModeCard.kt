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
import com.errerererrerer.roost.status.ModelInfo
import com.errerererrerer.roost.status.modelStateColorRole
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
                val reason = state.reason
                if (reason != null) {
                    Text(text = reason)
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
    onSwitch: (String) -> Unit
) {
    val modelState = model.state
    val fontScale = LocalConfiguration.current.fontScale
    val stateBelowName = statusBelowName(fontScale)
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Column(modifier = Modifier.weight(1f)) {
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
                    ModelStateLabel(modelState)
                }
            }
            if (stateBelowName) {
                ModelStateLabel(modelState)
            }
        }
        if (currentMode != model.id) {
            SecondaryButton(
                text = stringResource(R.string.mode_confirm),
                onClick = { onSwitch(model.id) },
                enabled = !busy
            )
        }
    }
}

@Composable
private fun ModelStateLabel(state: String?) {
    if (state != null) {
        StateLabel(
            text = stringResource(modelStateText(state)),
            color = stateRoleColor(modelStateColorRole(state))
        )
    }
}

private fun modelStateText(state: String): Int = when (state) {
    "active" -> R.string.model_active
    "inactive" -> R.string.model_inactive
    else -> R.string.model_unknown
}

private fun modeLabel(models: List<ModelInfo>, mode: String): String =
    models.firstOrNull { it.id == mode }?.label?.ifEmpty { mode } ?: mode

private fun modeErrorText(error: ModeError): Int = when (error) {
    ModeError.NO_KEY -> R.string.mode_error_no_key
    ModeError.UNLOCK_UNAVAILABLE -> R.string.mode_error_unlock_unavailable
    ModeError.OFFLINE -> R.string.mode_error_offline
    ModeError.BUSY -> R.string.mode_error_busy
    ModeError.UNPAIRED -> R.string.mode_error_unpaired
    ModeError.SCRIPT -> R.string.mode_error_script
    ModeError.FORGOTTEN -> R.string.mode_error_forgotten
    ModeError.SERVER -> R.string.mode_error_server
}
