package com.errerererrerer.roost.status

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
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
import com.errerererrerer.roost.pairing.Pairing
import com.errerererrerer.roost.theme.SecondaryButton
import java.time.ZoneId

@Composable
fun PlanHistoryScreen(
    pairing: Pairing,
    container: AppContainer,
    repos: List<String>,
    onBack: () -> Unit,
    modifier: Modifier = Modifier
) {
    val planRepo by container.planRepo.collectAsStateWithLifecycle()
    val repo = chosenRepo(repos, planRepo)
    // One list for each repository, so a slow answer never lands in the list of another one.
    val historyViewModel: PlanHistoryViewModel = viewModel(
        key = "plan_history_${pairing.deviceId}_${repo.orEmpty()}"
    ) {
        PlanHistoryViewModel { before ->
            container.signedClient(pairing).get(repoPath("/v1/status/history", repo, before))
        }
    }
    val state by historyViewModel.state.collectAsStateWithLifecycle()
    val selectedOrderId = rememberSaveable { mutableStateOf<String?>(null) }
    val listState = rememberLazyListState()
    val selectedOrder = state.orders.firstOrNull { it.id == selectedOrderId.value }

    LaunchedEffect(historyViewModel) {
        historyViewModel.open()
    }
    val back = {
        if (selectedOrder == null) {
            onBack()
        } else {
            selectedOrderId.value = null
        }
    }
    BackHandler(onBack = back)

    Column(modifier = modifier.fillMaxSize()) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            IconButton(onClick = back) {
                Icon(
                    painter = painterResource(R.drawable.ic_back),
                    contentDescription = stringResource(R.string.plan_history_back)
                )
            }
            Text(
                text = selectedOrder?.let(::planDisplayName)
                    ?: stringResource(R.string.plan_history_title),
                modifier = Modifier.weight(1f),
                style = MaterialTheme.typography.headlineSmall
            )
        }
        if (selectedOrder == null) {
            Column(modifier = Modifier.padding(horizontal = 16.dp)) {
                RepoFilter(repos, repo) { container.planRepo.value = it }
            }
            PlanHistoryList(
                viewModel = historyViewModel,
                showRepo = repo == null && repos.size > 1,
                state = state,
                listState = listState,
                modifier = Modifier.weight(1f),
                onOpen = { selectedOrderId.value = it.id }
            )
        } else {
            Column(
                modifier = Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(16.dp)
            ) {
                PlanProgressCard(
                    progress = PlanProgress(order = selectedOrder),
                    history = true
                )
            }
        }
    }
}

@Composable
private fun PlanHistoryList(
    viewModel: PlanHistoryViewModel,
    showRepo: Boolean,
    state: PlanHistoryState,
    listState: LazyListState,
    modifier: Modifier = Modifier,
    onOpen: (PlanOrder) -> Unit
) {
    LazyColumn(
        modifier = modifier.padding(16.dp),
        state = listState,
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        if (state.loading && state.orders.isEmpty()) {
            item { CircularProgressIndicator() }
        }
        if (state.unavailable) {
            item {
                Text(text = stringResource(R.string.plan_history_unavailable))
            }
        }
        if (state.error != null) {
            item {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        text = stringResource(R.string.plan_history_error),
                        color = MaterialTheme.colorScheme.error
                    )
                    SecondaryButton(
                        text = stringResource(R.string.plan_history_retry),
                        onClick = viewModel::retry
                    )
                }
            }
        }
        if (!state.loading && state.orders.isEmpty() && !state.unavailable && state.error == null) {
            item {
                Text(text = stringResource(R.string.plan_history_empty))
            }
        }
        itemsIndexed(state.orders, key = { _, order -> order.id }) { index, order ->
            if (index == state.orders.lastIndex) {
                LaunchedEffect(index, state.orders.size) {
                    viewModel.loadOlder()
                }
            }
            if (index > 0) {
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            }
            PlanHistoryRow(order, showRepo, onOpen)
        }
        if (state.loading && state.orders.isNotEmpty()) {
            item { CircularProgressIndicator() }
        }
    }
}

internal fun planHistoryResult(order: PlanOrder): Int? {
    if (order.state == "rejected" && order.groups.all { it.state == null }) {
        return R.string.plan_history_rejected
    }
    return orderResultText(order.state)
}

@Composable
private fun PlanHistoryRow(order: PlanOrder, showRepo: Boolean, onOpen: (PlanOrder) -> Unit) {
    val locale = LocalConfiguration.current.locales[0]
    val zone = ZoneId.systemDefault()
    val result = planHistoryResult(order)?.let { stringResource(it) }
    Column(
        modifier = Modifier.fillMaxWidth().clickable(onClick = { onOpen(order) }).padding(vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp)
    ) {
        PlanNameStatusRow(
            name = planDisplayName(order),
            status = result,
            statusColor = stateRoleColor(planStateColorRole(order.state)),
            nameStyle = MaterialTheme.typography.titleMedium
        )
        order.repo?.takeIf { showRepo }?.let { repo ->
            Text(
                text = repo,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                style = MaterialTheme.typography.bodySmall
            )
        }
        order.started?.let { started ->
            Text(
                text = formatDateText(started, locale, zone),
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                style = MaterialTheme.typography.bodySmall
            )
        }
        order.durationSeconds?.let { seconds ->
            Text(
                text = planDurationText(seconds),
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                style = MaterialTheme.typography.bodySmall
            )
        }
    }
}
