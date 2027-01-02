package com.errerererrerer.roost.approvals

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.errerererrerer.roost.R
import com.errerererrerer.roost.security.ApprovalPrompt
import com.errerererrerer.roost.theme.SecondaryButton

/** The buttons under the running order: stop it, or tell the coder something. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SteerControls(order: String, viewModel: SteerViewModel, approvalPrompt: ApprovalPrompt) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    var asked by rememberSaveable(order) { mutableStateOf<SteerAction?>(null) }
    var note by rememberSaveable(order) { mutableStateOf("") }
    val unlockTitle = stringResource(R.string.steer_unlock_title)
    val sending = state == SteerState.Sending

    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        FlowRow(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            SecondaryButton(
                text = stringResource(R.string.steer_note),
                onClick = { asked = SteerAction.NOTE },
                enabled = !sending
            )
            SecondaryButton(
                text = stringResource(R.string.steer_stop),
                onClick = { asked = SteerAction.STOP },
                enabled = !sending
            )
        }
        when (val current = state) {
            is SteerState.Sent -> if (current.order == order) {
                val text = when (current.action) {
                    SteerAction.STOP -> R.string.steer_stop_sent
                    SteerAction.NOTE -> R.string.steer_note_sent
                }
                Text(text = stringResource(text), style = MaterialTheme.typography.bodyMedium)
            }
            is SteerState.Failed -> Text(
                text = stringResource(approvalErrorText(current.error)),
                color = MaterialTheme.colorScheme.error
            )
            SteerState.Idle, SteerState.Sending -> Unit
        }
    }

    val action = asked ?: return
    SteerDialog(
        action = action,
        note = note,
        onNoteChange = { note = it.take(MAX_NOTE_LENGTH) },
        onDismiss = { asked = null },
        onConfirm = {
            asked = null
            viewModel.send(order, action, note) { signature ->
                approvalPrompt.unlock(signature, unlockTitle)
            }
        }
    )
}

@Composable
private fun SteerDialog(
    action: SteerAction,
    note: String,
    onNoteChange: (String) -> Unit,
    onDismiss: () -> Unit,
    onConfirm: () -> Unit
) {
    val isNote = action == SteerAction.NOTE
    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Text(text = stringResource(if (isNote) R.string.steer_note_title else R.string.steer_stop_title))
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    text = stringResource(if (isNote) R.string.steer_note_message else R.string.steer_stop_message)
                )
                if (isNote) {
                    OutlinedTextField(
                        value = note,
                        onValueChange = onNoteChange,
                        modifier = Modifier.fillMaxWidth(),
                        minLines = 3,
                        maxLines = 8
                    )
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onConfirm, enabled = !isNote || note.isNotBlank()) {
                Text(text = stringResource(if (isNote) R.string.steer_note_send else R.string.steer_stop))
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text(text = stringResource(R.string.cancel))
            }
        }
    )
}
