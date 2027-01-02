package com.errerererrerer.roost.status

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import com.errerererrerer.roost.R
import com.errerererrerer.roost.theme.RoostCard

@Composable
fun VersionCard(problem: VersionProblem, modifier: Modifier = Modifier) {
    val (title, text) = when (problem.oldPart) {
        OldPart.APP -> R.string.version_app_old_title to R.string.version_app_old
        OldPart.SERVER -> R.string.version_server_old_title to R.string.version_server_old
    }
    RoostCard(modifier = modifier) {
        Text(
            text = stringResource(title),
            color = MaterialTheme.colorScheme.error,
            style = MaterialTheme.typography.titleMedium
        )
        Text(text = stringResource(text, problem.needed))
    }
}
