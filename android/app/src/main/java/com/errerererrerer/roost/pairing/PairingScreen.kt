package com.errerererrerer.roost.pairing

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
import com.errerererrerer.roost.language.LanguageManager
import com.errerererrerer.roost.language.LanguageOption
import com.errerererrerer.roost.language.LanguageSelector
import com.errerererrerer.roost.theme.RoostCard

@Composable
fun PairingScreen(
    languageManager: LanguageManager,
    onLanguageChange: (LanguageOption) -> Unit,
    state: PairingState,
    onAddressChange: (String) -> Unit,
    onCodeChange: (String) -> Unit,
    onPair: () -> Unit,
    modifier: Modifier = Modifier
) {
    Column(
        modifier = modifier.fillMaxSize().imePadding()
    ) {
        Column(
            modifier = Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            LanguageSelector(
                languageManager = languageManager,
                onSelect = onLanguageChange,
                modifier = Modifier.fillMaxWidth()
            )
            Text(
                text = stringResource(R.string.not_paired),
                style = MaterialTheme.typography.headlineSmall
            )
            RoostCard {
                OutlinedTextField(
                    value = state.address,
                    onValueChange = onAddressChange,
                    label = { Text(text = stringResource(R.string.server_address)) },
                    placeholder = { Text(text = stringResource(R.string.server_address_placeholder)) },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                OutlinedTextField(
                    value = state.code,
                    onValueChange = onCodeChange,
                    label = { Text(text = stringResource(R.string.pairing_code)) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                Button(
                    onClick = onPair,
                    enabled = !state.busy,
                    modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)
                ) {
                    Text(text = stringResource(R.string.pair))
                }
                if (state.busy) {
                    CircularProgressIndicator()
                }
                state.error?.let { error ->
                    Text(
                        text = stringResource(errorText(error)),
                        color = MaterialTheme.colorScheme.error
                    )
                }
            }
        }
    }
}

private fun errorText(error: PairingError): Int = when (error) {
    PairingError.INVALID_ADDRESS -> R.string.invalid_address
    PairingError.EMPTY_CODE -> R.string.empty_code
    PairingError.WRONG_CODE -> R.string.wrong_code
    PairingError.OFFLINE -> R.string.offline
    PairingError.NO_SCREEN_LOCK -> R.string.no_screen_lock
    PairingError.FAILED -> R.string.failed
}
