package com.errerererrerer.roost.commits

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.errerererrerer.roost.AppContainer
import com.errerererrerer.roost.R
import com.errerererrerer.roost.formatDateText
import com.errerererrerer.roost.formatTimeText
import com.errerererrerer.roost.pairing.Pairing
import com.errerererrerer.roost.theme.SecondaryButton
import java.time.ZoneId

@Composable
fun CommitListScreen(
    pairing: Pairing,
    container: AppContainer,
    onOpen: (CommitRef) -> Unit,
    onBack: () -> Unit,
    modifier: Modifier = Modifier
) {
    val listViewModel: CommitListViewModel = viewModel(key = "commits_${pairing.deviceId}") {
        CommitListViewModel { container.signedClient(pairing).get("/v1/commits") }
    }
    val state by listViewModel.state.collectAsStateWithLifecycle()
    LaunchedEffect(listViewModel) { listViewModel.refresh() }
    BackHandler(onBack = onBack)

    Column(modifier = modifier.fillMaxSize()) {
        CommitTopBar(title = stringResource(R.string.commits_title), onBack = onBack)
        CommitListContent(state, listViewModel::refresh, onOpen, Modifier.weight(1f))
    }
}

@Composable
internal fun CommitListContent(
    state: CommitListState,
    onRetry: () -> Unit,
    onOpen: (CommitRef) -> Unit,
    modifier: Modifier = Modifier
) {
    LazyColumn(
        modifier = modifier.fillMaxWidth(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        if (state.loading && !state.loaded) {
            item { CircularProgressIndicator() }
        }
        if (state.failed) {
            item { LoadingFailed(onRetry) }
        }
        if (state.loaded && state.unavailable) {
            item { Text(text = stringResource(R.string.commits_unavailable)) }
        } else if (state.loaded && state.commits.isEmpty()) {
            item { Text(text = stringResource(R.string.commits_empty)) }
        }
        itemsIndexed(state.commits, key = { _, commit -> commit.ref.path }) { index, commit ->
            if (index > 0) {
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            }
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { onOpen(commit.ref) }
                    .padding(vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                Text(text = commit.subject, style = MaterialTheme.typography.titleMedium)
                CommitCaption(listOfNotNull(commit.repo, commit.time?.let { commitTime(it) }))
            }
        }
    }
}

@Composable
internal fun CommitTopBar(title: String, onBack: () -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().padding(8.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        IconButton(onClick = onBack) {
            Icon(
                painter = painterResource(R.drawable.ic_back),
                contentDescription = stringResource(R.string.commit_back)
            )
        }
        Text(
            text = title,
            modifier = Modifier.weight(1f),
            style = MaterialTheme.typography.headlineSmall
        )
    }
}

@Composable
internal fun CommitCaption(parts: List<String>) {
    Text(
        text = parts.joinToString(", "),
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.bodySmall
    )
}

@Composable
internal fun LoadingFailed(onRetry: () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            text = stringResource(R.string.commit_error),
            color = MaterialTheme.colorScheme.error
        )
        SecondaryButton(text = stringResource(R.string.commit_retry), onClick = onRetry)
    }
}

@Composable
internal fun commitTime(time: Long): String {
    val locale = LocalConfiguration.current.locales[0]
    val zone = ZoneId.systemDefault()
    return "${formatDateText(time, locale, zone)}, ${formatTimeText(time, locale, zone)}"
}
