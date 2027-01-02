package com.errerererrerer.roost.setup

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import com.errerererrerer.roost.R

/** The question that is open over the screen. */
internal sealed interface SetupQuestion {
    data object NewBot : SetupQuestion
    data object NewRepo : SetupQuestion
    data class RemoveBot(val bot: SetupBot) : SetupQuestion
    data class RestoreBot(val bot: RemovedBot) : SetupQuestion
    data class DeleteBot(val bot: RemovedBot) : SetupQuestion
    data class RepoAccess(val repo: SetupRepo) : SetupQuestion
    data class RepoKey(val repo: SetupRepo) : SetupQuestion
    data class RemoveRepo(val repo: SetupRepo) : SetupQuestion
    data class RenameKey(val key: SetupKey) : SetupQuestion
    data class RemoveKey(val key: SetupKey) : SetupQuestion
}

@Composable
internal fun SetupDialogs(
    question: SetupQuestion,
    setup: Setup,
    onDismiss: () -> Unit,
    onConfirm: (SetupCommand) -> Unit
) {
    when (question) {
        SetupQuestion.NewBot -> NewBotDialog(setup, onDismiss, onConfirm)
        SetupQuestion.NewRepo -> NewRepoDialog(setup, onDismiss, onConfirm)
        is SetupQuestion.RemoveBot -> RemoveBotDialog(question.bot, setup, onDismiss, onConfirm)
        is SetupQuestion.RestoreBot -> QuestionDialog(
            title = stringResource(R.string.setup_bot_restore_title, question.bot.label),
            confirm = stringResource(R.string.setup_bot_restore),
            onConfirm = { onConfirm(restoreBot(question.bot)) },
            onDismiss = onDismiss
        ) { Text(text = stringResource(R.string.setup_bot_restore_message)) }
        is SetupQuestion.DeleteBot -> QuestionDialog(
            title = stringResource(R.string.setup_bot_delete_title, question.bot.label),
            confirm = stringResource(R.string.setup_bot_delete),
            onConfirm = { onConfirm(deleteBot(question.bot)) },
            onDismiss = onDismiss
        ) {
            Text(
                text = stringResource(R.string.setup_bot_delete_message),
                color = MaterialTheme.colorScheme.error
            )
        }
        is SetupQuestion.RepoAccess -> RepoAccessDialog(question.repo, setup, onDismiss, onConfirm)
        is SetupQuestion.RepoKey -> RepoKeyDialog(question.repo, setup, onDismiss, onConfirm)
        is SetupQuestion.RemoveRepo -> QuestionDialog(
            title = stringResource(R.string.setup_repo_remove_title, question.repo.name),
            confirm = stringResource(R.string.setup_repo_remove),
            onConfirm = { onConfirm(removeRepo(question.repo)) },
            onDismiss = onDismiss
        ) { Text(text = stringResource(R.string.setup_repo_remove_message)) }
        is SetupQuestion.RenameKey -> RenameKeyDialog(question.key, onDismiss, onConfirm)
        is SetupQuestion.RemoveKey -> QuestionDialog(
            title = stringResource(R.string.setup_key_remove_title, question.key.name),
            confirm = stringResource(R.string.setup_key_remove),
            onConfirm = { onConfirm(removeKey(question.key)) },
            onDismiss = onDismiss
        ) { Text(text = stringResource(R.string.setup_key_remove_message)) }
    }
}

@Composable
private fun QuestionDialog(
    title: String,
    confirm: String,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
    enabled: Boolean = true,
    content: @Composable () -> Unit
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(text = title) },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(8.dp)
            ) { content() }
        },
        confirmButton = {
            TextButton(onClick = onConfirm, enabled = enabled) { Text(text = confirm) }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(text = stringResource(R.string.cancel)) }
        }
    )
}

@Composable
private fun ChoiceRow(text: String, selected: Boolean, reason: String? = null, onSelect: () -> Unit) {
    val enabled = reason == null
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 48.dp)
            .selectable(selected = selected, enabled = enabled, role = Role.RadioButton, onClick = onSelect),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        RadioButton(selected = selected, onClick = null, enabled = enabled)
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = text,
                color = if (enabled) Color.Unspecified else MaterialTheme.colorScheme.onSurfaceVariant
            )
            if (reason != null) {
                Text(
                    text = reason,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        }
    }
}

@Composable
private fun NameField(value: String, label: String, onChange: (String) -> Unit) {
    OutlinedTextField(
        value = value,
        onValueChange = { onChange(it.take(MAX_NAME_LENGTH)) },
        modifier = Modifier.fillMaxWidth(),
        label = { Text(text = label) },
        singleLine = true
    )
}

@Composable
private fun NewBotDialog(setup: Setup, onDismiss: () -> Unit, onConfirm: (SetupCommand) -> Unit) {
    val types = addableTypes(setup)
    var chosen by rememberSaveable { mutableStateOf(types.firstOrNull()?.type.orEmpty()) }
    var name by rememberSaveable { mutableStateOf("") }
    val missing = missingTypes(setup, chosen)
    val nameFits = name.isBlank() || isName(name)
    QuestionDialog(
        title = stringResource(R.string.setup_bot_add),
        confirm = stringResource(R.string.setup_bot_add_confirm),
        enabled = types.any { it.type == chosen } && nameFits,
        onConfirm = { onConfirm(addBot(chosen, name, missing.isNotEmpty())) },
        onDismiss = onDismiss
    ) {
        setup.types.forEach { type ->
            val reason = if (type in types) null else stringResource(R.string.setup_bot_add_only_one)
            ChoiceRow(typeLabel(type.type), type.type == chosen, reason) { chosen = type.type }
        }
        NameField(name, stringResource(R.string.setup_bot_name)) { name = it }
        if (!nameFits) {
            Text(
                text = stringResource(R.string.setup_reason_name),
                color = MaterialTheme.colorScheme.error
            )
        }
        if (missing.isNotEmpty()) {
            Text(text = stringResource(R.string.setup_bot_add_missing))
            missing.forEach { Text(text = typeLabel(it)) }
        }
        Text(
            text = stringResource(R.string.setup_bot_add_message),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
    }
}

@Composable
private fun RemoveBotDialog(
    bot: SetupBot,
    setup: Setup,
    onDismiss: () -> Unit,
    onConfirm: (SetupCommand) -> Unit
) {
    QuestionDialog(
        title = stringResource(R.string.setup_bot_remove_title, bot.label),
        confirm = stringResource(R.string.setup_bot_remove),
        onConfirm = { onConfirm(removeBot(bot)) },
        onDismiss = onDismiss
    ) {
        Text(text = stringResource(R.string.setup_bot_remove_message))
        if (bot.dependents.isNotEmpty()) {
            Text(
                text = stringResource(
                    R.string.setup_bot_remove_dependents,
                    bot.dependents.joinToString(", ") { setup.botLabel(it) }
                ),
                color = MaterialTheme.colorScheme.error
            )
        }
    }
}

@Composable
private fun KeyChoices(setup: Setup, selected: String, onSelect: (String) -> Unit) {
    ChoiceRow(stringResource(R.string.setup_repo_key_default), selected.isEmpty()) { onSelect("") }
    setup.keys.forEach { key ->
        ChoiceRow(key.name, selected == key.id) { onSelect(key.id) }
    }
}

@Composable
private fun NewRepoDialog(setup: Setup, onDismiss: () -> Unit, onConfirm: (SetupCommand) -> Unit) {
    var address by rememberSaveable { mutableStateOf("") }
    var key by rememberSaveable { mutableStateOf("") }
    val fits = isRepoAddress(address) && !looksLikeKey(address)
    val connected = setup.repos.map { it.github }.toSet()
    val suggested = setup.keys.flatMap { it.check?.visible.orEmpty() }.distinct().filter { it !in connected }
    QuestionDialog(
        title = stringResource(R.string.setup_repo_add),
        confirm = stringResource(R.string.setup_repo_add_confirm),
        enabled = fits,
        onConfirm = { onConfirm(addRepo(address, key)) },
        onDismiss = onDismiss
    ) {
        OutlinedTextField(
            value = address,
            onValueChange = { address = it.take(200) },
            modifier = Modifier.fillMaxWidth(),
            label = { Text(text = stringResource(R.string.setup_repo_address)) },
            singleLine = true,
            isError = address.isNotBlank() && !fits
        )
        if (suggested.isNotEmpty()) {
            Text(text = stringResource(R.string.setup_repo_suggested))
            suggested.take(8).forEach { name ->
                Text(
                    text = name,
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 48.dp)
                        .clickable { address = name },
                    color = MaterialTheme.colorScheme.primary
                )
            }
        }
        Text(text = stringResource(R.string.setup_repo_key))
        KeyChoices(setup, key) { key = it }
        Text(
            text = stringResource(R.string.setup_repo_add_message),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
    }
}

@Composable
private fun RepoAccessDialog(
    repo: SetupRepo,
    setup: Setup,
    onDismiss: () -> Unit,
    onConfirm: (SetupCommand) -> Unit
) {
    var chosen by rememberSaveable(repo.name) { mutableStateOf(ArrayList(repo.bots)) }
    var readOnly by rememberSaveable(repo.name) { mutableStateOf(repo.readOnly) }
    QuestionDialog(
        title = stringResource(R.string.setup_repo_access_title, repo.name),
        confirm = stringResource(R.string.setup_save),
        enabled = chosen.isNotEmpty() && (chosen.toSet() != repo.bots.toSet() || readOnly != repo.readOnly),
        onConfirm = { onConfirm(setRepo(repo, chosen, readOnly)) },
        onDismiss = onDismiss
    ) {
        Text(text = stringResource(R.string.setup_repo_access_bots))
        setup.bots.forEach { bot ->
            val selected = bot.name in chosen
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 48.dp)
                    .toggleable(value = selected, role = Role.Checkbox) { checked ->
                        chosen = ArrayList(if (checked) chosen + bot.name else chosen - bot.name)
                    },
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Checkbox(checked = selected, onCheckedChange = null)
                Text(text = bot.label, modifier = Modifier.weight(1f))
            }
        }
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = 48.dp)
                .toggleable(value = readOnly, role = Role.Switch) { readOnly = it },
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(text = stringResource(R.string.setup_repo_read_only), modifier = Modifier.weight(1f))
            Switch(checked = readOnly, onCheckedChange = null)
        }
        Text(
            text = stringResource(R.string.setup_repo_access_message),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
    }
}

@Composable
private fun RepoKeyDialog(
    repo: SetupRepo,
    setup: Setup,
    onDismiss: () -> Unit,
    onConfirm: (SetupCommand) -> Unit
) {
    var key by rememberSaveable(repo.name) { mutableStateOf(repo.key) }
    QuestionDialog(
        title = stringResource(R.string.setup_repo_key_title, repo.name),
        confirm = stringResource(R.string.setup_save),
        enabled = key != repo.key,
        onConfirm = { onConfirm(assignKey(repo.name, key)) },
        onDismiss = onDismiss
    ) { KeyChoices(setup, key) { key = it } }
}

@Composable
private fun RenameKeyDialog(key: SetupKey, onDismiss: () -> Unit, onConfirm: (SetupCommand) -> Unit) {
    var name by rememberSaveable(key.id) { mutableStateOf(key.name) }
    QuestionDialog(
        title = stringResource(R.string.setup_key_rename),
        confirm = stringResource(R.string.setup_save),
        enabled = isName(name) && name.trim() != key.name,
        onConfirm = { onConfirm(renameKey(key, name)) },
        onDismiss = onDismiss
    ) { NameField(name, stringResource(R.string.setup_key_name)) { name = it } }
}
