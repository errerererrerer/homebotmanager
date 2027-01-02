package com.errerererrerer.roost.setup

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.errerererrerer.roost.AppContainer
import com.errerererrerer.roost.R
import com.errerererrerer.roost.approvals.ApprovalError
import com.errerererrerer.roost.approvals.approvalErrorText
import com.errerererrerer.roost.pairing.Pairing
import com.errerererrerer.roost.security.ApprovalPrompt
import com.errerererrerer.roost.theme.SecondaryButton
import com.errerererrerer.roost.theme.SectionTitle

private const val SHOWN_REQUESTS = 3

private enum class SetupSection(val title: Int) {
    BOTS(R.string.setup_bots),
    REPOS(R.string.setup_repos),
    KEYS(R.string.setup_keys)
}

/** The bots, repositories and keys of the PC. Every change is confirmed with the fingerprint and done by the PC. */
@Composable
fun SetupScreen(
    pairing: Pairing,
    container: AppContainer,
    activity: FragmentActivity,
    onBotsChanged: () -> Unit,
    onBack: () -> Unit,
    modifier: Modifier = Modifier
) {
    val viewModel: SetupViewModel = viewModel(key = "setup_${pairing.deviceId}") {
        SetupViewModel(container.signedClient(pairing))
    }
    val state by viewModel.state.collectAsStateWithLifecycle()
    val lifecycleOwner = LocalLifecycleOwner.current
    val approvalPrompt = remember(activity) { ApprovalPrompt(activity) }
    val unlockTitle = stringResource(R.string.steer_unlock_title)
    var question by remember { mutableStateOf<SetupQuestion?>(null) }
    val setup = state.setup
    val send: (SetupCommand) -> Unit = { command ->
        question = null
        viewModel.send(command) { signature -> approvalPrompt.unlock(signature, unlockTitle) }
    }

    LaunchedEffect(lifecycleOwner, viewModel) {
        lifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) { viewModel.watch() }
    }
    LaunchedEffect(setup?.bots, setup?.repos) {
        if (setup != null) onBotsChanged()
    }
    BackHandler(onBack = onBack)

    Column(modifier = modifier.fillMaxSize()) {
        SetupTopBar(onBack)
        SetupContent(
            state = state,
            actions = SetupActions(enabled = !state.sending, ask = { question = it }, send = send),
            onRefresh = viewModel::refresh,
            modifier = Modifier.weight(1f)
        )
    }
    val open = question
    if (open != null && setup != null) {
        SetupDialogs(question = open, setup = setup, onDismiss = { question = null }, onConfirm = send)
    }
}

@Composable
private fun SetupTopBar(onBack: () -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().padding(8.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        IconButton(onClick = onBack) {
            Icon(
                painter = painterResource(R.drawable.ic_back),
                contentDescription = stringResource(R.string.setup_back)
            )
        }
        Text(
            text = stringResource(R.string.setup_title),
            modifier = Modifier.weight(1f),
            style = MaterialTheme.typography.headlineSmall
        )
    }
}

@Composable
private fun SectionChips(selected: SetupSection, onSelect: (SetupSection) -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
        horizontalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        SetupSection.entries.forEach { section ->
            FilterChip(
                selected = section == selected,
                onClick = { onSelect(section) },
                label = { Text(text = stringResource(section.title)) }
            )
        }
    }
}

@Composable
private fun SetupContent(
    state: SetupState,
    actions: SetupActions,
    onRefresh: () -> Unit,
    modifier: Modifier = Modifier
) {
    var section by rememberSaveable { mutableStateOf(SetupSection.BOTS) }
    val setup = state.setup
    val now = System.currentTimeMillis() / 1000

    LazyColumn(
        modifier = modifier.fillMaxSize().padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        val error = state.error
        if (error != null) {
            item {
                // The server starts again after a change of the bots, so for a moment nothing answers.
                val restarting = error == ApprovalError.OFFLINE && setup?.busy == true
                Text(
                    text = stringResource(if (restarting) R.string.setup_restarting else approvalErrorText(error)),
                    color = if (restarting) {
                        MaterialTheme.colorScheme.onSurfaceVariant
                    } else {
                        MaterialTheme.colorScheme.error
                    }
                )
            }
        }
        if (state.unavailable) {
            item { Text(text = stringResource(R.string.setup_unavailable)) }
        } else if (setup == null && state.loading) {
            item { CircularProgressIndicator() }
        }
        if (setup != null) {
            if (setup.requests.isNotEmpty()) {
                item {
                    ProgressCard(setup.requests.take(SHOWN_REQUESTS)) { progressLabel(setup, it) }
                }
            }
            item { SectionChips(section) { section = it } }
            when (section) {
                SetupSection.BOTS -> botSection(setup, actions)
                SetupSection.REPOS -> repoSection(setup, actions)
                SetupSection.KEYS -> keySection(setup, now, actions)
            }
        }
        item {
            SecondaryButton(
                text = stringResource(R.string.refresh),
                onClick = onRefresh,
                enabled = !state.loading
            )
        }
    }
}

/** The name that the owner knows, instead of the id of a bot or a key. */
internal fun progressLabel(setup: Setup, request: SetupProgress): String {
    val what = request.what
    return setup.bots.firstOrNull { it.name == what }?.label
        ?: setup.archive.firstOrNull { it.id == what || it.name == what }?.label
        ?: setup.keys.firstOrNull { it.id == what }?.name
        ?: what
}

private fun LazyListScope.botSection(setup: Setup, actions: SetupActions) {
    if (setup.bots.isEmpty()) {
        item { Text(text = stringResource(R.string.setup_bots_empty)) }
    }
    items(setup.bots, key = { "bot-${it.name}" }) { BotCard(it, actions) }
    item {
        SecondaryButton(
            text = stringResource(R.string.setup_bot_add),
            onClick = { actions.ask(SetupQuestion.NewBot) },
            enabled = actions.enabled && addableTypes(setup).isNotEmpty()
        )
    }
    if (setup.archive.isNotEmpty()) {
        item { SectionTitle(text = stringResource(R.string.setup_archive)) }
        items(setup.archive, key = { "removed-${it.id}" }) { RemovedBotCard(it, actions) }
    }
}

private fun LazyListScope.repoSection(setup: Setup, actions: SetupActions) {
    if (setup.repos.isEmpty()) {
        item { Text(text = stringResource(R.string.setup_repos_empty)) }
    }
    items(setup.repos, key = { "repo-${it.name}" }) { RepoCard(it, setup, actions) }
    item {
        SecondaryButton(
            text = stringResource(R.string.setup_repo_add),
            onClick = { actions.ask(SetupQuestion.NewRepo) },
            enabled = actions.enabled
        )
    }
}

private fun LazyListScope.keySection(setup: Setup, now: Long, actions: SetupActions) {
    item { Text(text = stringResource(R.string.setup_keys_hint)) }
    if (setup.keys.isEmpty()) {
        item { Text(text = stringResource(R.string.setup_keys_empty)) }
    }
    items(setup.keys, key = { "key-${it.id}" }) { KeyCard(it, now, actions) }
}
