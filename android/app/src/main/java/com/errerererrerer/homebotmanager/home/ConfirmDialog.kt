package com.errerererrerer.homebotmanager.home

import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.res.stringResource
import com.errerererrerer.homebotmanager.R

@Composable
internal fun ConfirmDialog(
    title: Int,
    message: Int,
    confirm: Int,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(text = stringResource(title)) },
        text = { Text(text = stringResource(message)) },
        confirmButton = {
            TextButton(onClick = onConfirm) {
                Text(text = stringResource(confirm))
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text(text = stringResource(R.string.cancel))
            }
        }
    )
}
