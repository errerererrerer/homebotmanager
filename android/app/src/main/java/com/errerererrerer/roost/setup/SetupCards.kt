package com.errerererrerer.roost.setup

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R
import com.errerererrerer.roost.status.StateColorRole
import com.errerererrerer.roost.status.stateRoleColor
import com.errerererrerer.roost.theme.RoostCard
import com.errerererrerer.roost.theme.SecondaryButton
import com.errerererrerer.roost.theme.StateLabel

/** What the cards may start: a question with more to choose, or an operation that needs only the fingerprint. */
internal class SetupActions(
    val enabled: Boolean,
    val ask: (SetupQuestion) -> Unit,
    val send: (SetupCommand) -> Unit
)

@Composable
private fun Caption(text: String) {
    Text(
        text = text,
        style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Buttons(content: @Composable () -> Unit) {
    FlowRow(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) { content() }
}

@Composable
private fun CardButton(text: Int, enabled: Boolean, onClick: () -> Unit) {
    SecondaryButton(text = stringResource(text), onClick = onClick, enabled = enabled)
}

@Composable
internal fun BotCard(bot: SetupBot, actions: SetupActions) {
    RoostCard(modifier = Modifier.fillMaxWidth()) {
        Text(text = bot.label, style = MaterialTheme.typography.titleMedium)
        Caption(typeLabel(bot.type))
        CardButton(R.string.setup_bot_remove, actions.enabled) { actions.ask(SetupQuestion.RemoveBot(bot)) }
    }
}

@Composable
internal fun RemovedBotCard(bot: RemovedBot, actions: SetupActions) {
    RoostCard(modifier = Modifier.fillMaxWidth()) {
        Text(text = bot.label, style = MaterialTheme.typography.titleMedium)
        Caption(typeLabel(bot.type))
        Caption(stringResource(R.string.setup_bot_removed_at, dateText(bot.at), megabytes(bot.bytes)))
        if (bot.hinders.isNotEmpty()) {
            val reason = if (bot.hinders == "exists") R.string.setup_hinders_exists else R.string.setup_hinders_needs
            Text(text = stringResource(reason), style = MaterialTheme.typography.bodyMedium)
        }
        Buttons {
            CardButton(R.string.setup_bot_restore, actions.enabled && bot.hinders.isEmpty()) {
                actions.ask(SetupQuestion.RestoreBot(bot))
            }
            CardButton(R.string.setup_bot_delete, actions.enabled) { actions.ask(SetupQuestion.DeleteBot(bot)) }
        }
    }
}

@Composable
private fun repoKeyText(repo: SetupRepo, setup: Setup): String {
    val own = setup.keys.firstOrNull { it.id == repo.key }
    val common = setup.keys.firstOrNull { it.default }
    return when {
        own != null -> stringResource(R.string.setup_repo_uses_key, own.name)
        common != null -> stringResource(R.string.setup_repo_uses_common_key, common.name)
        else -> stringResource(R.string.setup_repo_no_key)
    }
}

@Composable
internal fun RepoCard(repo: SetupRepo, setup: Setup, actions: SetupActions) {
    RoostCard(modifier = Modifier.fillMaxWidth()) {
        Text(text = repo.name, style = MaterialTheme.typography.titleMedium)
        if (repo.github.isNotEmpty()) Caption(repo.github)
        if (repo.current) {
            StateLabel(
                text = stringResource(R.string.setup_repo_current),
                color = stateRoleColor(StateColorRole.TERTIARY)
            )
        }
        when {
            repo.readOnly -> Text(text = stringResource(R.string.setup_repo_is_read_only))
            !repo.orders -> Text(text = stringResource(R.string.setup_repo_no_orders))
        }
        Caption(stringResource(R.string.setup_repo_bots, repo.bots.joinToString(", ") { setup.botLabel(it) }))
        Caption(repoKeyText(repo, setup))
        Buttons {
            if (!repo.current) {
                CardButton(R.string.setup_repo_use, actions.enabled) { actions.send(useRepo(repo)) }
            }
            CardButton(R.string.setup_repo_access, actions.enabled) { actions.ask(SetupQuestion.RepoAccess(repo)) }
            CardButton(R.string.setup_repo_key, actions.enabled) { actions.ask(SetupQuestion.RepoKey(repo)) }
            CardButton(R.string.setup_repo_update, actions.enabled) { actions.send(updateRepo(repo)) }
            CardButton(R.string.setup_repo_remove, actions.enabled) { actions.ask(SetupQuestion.RemoveRepo(repo)) }
        }
    }
}

private fun keyColor(state: KeyState): StateColorRole = when (state) {
    KeyState.WORKS -> StateColorRole.TERTIARY
    KeyState.ENDS_SOON, KeyState.ENDED, KeyState.REFUSED -> StateColorRole.ERROR
    KeyState.UNCHECKED, KeyState.OFFLINE -> StateColorRole.ON_SURFACE_VARIANT
}

@Composable
private fun accessText(access: KeyAccess): String = stringResource(
    when {
        access.write -> R.string.setup_key_access_write
        access.read -> R.string.setup_key_access_read
        else -> R.string.setup_key_access_none
    },
    access.name
)

@Composable
private fun KeyCheckDetails(key: SetupKey, now: Long) {
    val check = key.check ?: return
    val expires = check.expires
    if (expires != null) {
        val days = (daysLeft(key, now) ?: 0L).coerceAtLeast(0L)
        Caption(stringResource(R.string.setup_key_expires, dateText(expires), days))
    } else if (check.state == "ok") {
        Caption(stringResource(R.string.setup_key_no_expiry))
    }
    check.repos.forEach { Caption(accessText(it)) }
    if (check.at > 0L) Caption(stringResource(R.string.setup_key_checked_at, dateText(check.at)))
}

@Composable
internal fun KeyCard(key: SetupKey, now: Long, actions: SetupActions) {
    val state = keyState(key, now)
    RoostCard(modifier = Modifier.fillMaxWidth()) {
        Text(text = key.name, style = MaterialTheme.typography.titleMedium)
        StateLabel(text = stringResource(keyStateText(state)), color = stateRoleColor(keyColor(state)))
        if (key.repos.isNotEmpty()) Caption(stringResource(R.string.setup_key_repos, key.repos.joinToString(", ")))
        if (key.default) Caption(stringResource(R.string.setup_key_is_common))
        if (key.repos.isEmpty() && !key.default) Caption(stringResource(R.string.setup_key_unused))
        KeyCheckDetails(key, now)
        Buttons {
            CardButton(R.string.setup_key_check, actions.enabled) { actions.send(checkKey(key)) }
            CardButton(R.string.setup_key_rename, actions.enabled) { actions.ask(SetupQuestion.RenameKey(key)) }
            CardButton(
                if (key.default) R.string.setup_key_not_common else R.string.setup_key_make_common,
                actions.enabled
            ) { actions.send(assignKey("", if (key.default) "" else key.id)) }
            CardButton(R.string.setup_key_remove, actions.enabled) { actions.ask(SetupQuestion.RemoveKey(key)) }
        }
    }
}

/** What happened with the things that the owner asked for, the newest first. */
@Composable
internal fun ProgressCard(requests: List<SetupProgress>, label: (SetupProgress) -> String) {
    RoostCard(modifier = Modifier.fillMaxWidth()) {
        requests.forEach { request ->
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                val action = actionText(request.action)?.let { stringResource(it) } ?: request.action
                Text(
                    text = stringResource(R.string.setup_progress, action, label(request)),
                    style = MaterialTheme.typography.bodyMedium
                )
                StateLabel(
                    text = stringResource(progressText(request.state)),
                    color = stateRoleColor(
                        when (request.state) {
                            "done" -> StateColorRole.TERTIARY
                            "failed" -> StateColorRole.ERROR
                            else -> StateColorRole.ON_SURFACE_VARIANT
                        }
                    )
                )
                if (hasReason(request)) {
                    Text(
                        text = reasonText(request.code)?.let { stringResource(it) } ?: request.text,
                        style = MaterialTheme.typography.bodyMedium,
                        color = stateRoleColor(
                            if (request.state == "failed") StateColorRole.ERROR else StateColorRole.ON_SURFACE_VARIANT
                        )
                    )
                }
            }
        }
    }
}
