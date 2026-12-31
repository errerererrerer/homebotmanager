package com.errerererrerer.roost.language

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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.errerererrerer.roost.R

@Composable
fun LanguageSelector(
    languageManager: LanguageManager,
    onSelect: (LanguageOption) -> Unit,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val current by languageManager.current.collectAsStateWithLifecycle()
    var expanded by remember { mutableStateOf(false) }

    Box(modifier = modifier) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(
                text = stringResource(R.string.language_label),
                modifier = Modifier.weight(1f)
            )
            TextButton(
                onClick = { expanded = true },
                modifier = Modifier.heightIn(min = 48.dp)
            ) {
                Text(text = languageManager.languageName(context, current))
            }
        }
        DropdownMenu(
            expanded = expanded,
            onDismissRequest = { expanded = false }
        ) {
            LANGUAGE_OPTIONS.forEach { option ->
                DropdownMenuItem(
                    text = {
                        Text(text = languageManager.languageName(context, option))
                    },
                    onClick = {
                        expanded = false
                        onSelect(option)
                    }
                )
            }
        }
    }
}
