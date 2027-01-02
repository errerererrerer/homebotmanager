package com.errerererrerer.roost.status

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R

private val repoNamePattern = Regex("[A-Za-z0-9._-]{1,100}")

/** The address of the status or the history, for the orders of one repository when it is given. */
fun repoPath(path: String, repo: String?, before: String? = null): String {
    val query = listOfNotNull(
        before?.let { "before=$it" },
        repo?.takeIf { repoNamePattern.matches(it) }?.let { "repo=$it" }
    )
    return if (query.isEmpty()) path else path + "?" + query.joinToString("&")
}

/** The chosen repository, or null when the PC does not have it any more. */
fun chosenRepo(repos: List<String>, chosen: String?): String? = chosen?.takeIf { it in repos }

/** Chips for all orders and for those of each repository; nothing when there is nothing to choose. */
@Composable
internal fun RepoFilter(repos: List<String>, selected: String?, onSelect: (String?) -> Unit) {
    if (repos.size < 2) return
    Row(
        modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
        horizontalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        FilterChip(
            selected = selected == null,
            onClick = { onSelect(null) },
            label = { Text(text = stringResource(R.string.repo_filter_all)) }
        )
        repos.forEach { repo ->
            FilterChip(
                selected = repo == selected,
                onClick = { onSelect(repo) },
                label = { Text(text = repo) }
            )
        }
    }
}
