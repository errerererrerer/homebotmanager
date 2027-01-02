package com.errerererrerer.roost.approvals

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.colorResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.errerererrerer.roost.AppContainer
import com.errerererrerer.roost.R
import com.errerererrerer.roost.formatDateText
import com.errerererrerer.roost.formatTimeText
import com.errerererrerer.roost.pairing.Pairing
import com.errerererrerer.roost.security.ApprovalPrompt
import com.errerererrerer.roost.theme.RoostCard
import com.errerererrerer.roost.theme.SecondaryButton
import com.errerererrerer.roost.theme.SectionTitle
import java.time.ZoneId

private data class PendingApproval(val question: Question, val decision: Decision)

@Composable
private fun timeText(epochSeconds: Long): String {
    val locale = LocalConfiguration.current.locales[0]
    val zone = ZoneId.systemDefault()
    return stringResource(
        R.string.decision_time,
        formatDateText(epochSeconds, locale, zone),
        formatTimeText(epochSeconds, locale, zone)
    )
}

@Composable
private fun fieldValue(field: QuestionField): String = when {
    field.name != "restart" -> field.value
    field.value == "yes" -> stringResource(R.string.decision_yes)
    field.value == "no" -> stringResource(R.string.decision_no)
    else -> field.value
}

@Composable
private fun QuestionDetails(question: Question, botLabel: String) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(text = question.title, style = MaterialTheme.typography.titleMedium)
        Text(
            text = stringResource(R.string.decision_from, botLabel, timeText(question.askedAt)),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        if (question.warning.isNotEmpty()) {
            Text(
                text = question.warning,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.error
            )
        }
        question.fields.forEach { field ->
            val label = fieldLabel(field.name)?.let { stringResource(it) } ?: field.name
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(
                    text = stringResource(R.string.decision_field, label, fieldValue(field)),
                    style = MaterialTheme.typography.bodyMedium
                )
                if (field.note.isNotEmpty()) {
                    Text(
                        text = field.note,
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            }
        }
    }
}

private fun openTextLabel(question: Question): Int =
    if (question.format == "diff") R.string.decision_open_change else R.string.decision_open_plan

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun QuestionCard(
    question: Question,
    botLabel: String,
    sentDecision: Decision?,
    decisionsDisabled: Boolean,
    onOpenText: () -> Unit,
    onDecision: (Decision) -> Unit
) {
    RoostCard(modifier = Modifier.fillMaxWidth()) {
        QuestionDetails(question, botLabel)
        if (question.text.isNotEmpty()) {
            TextButton(onClick = onOpenText) {
                Text(text = stringResource(openTextLabel(question)))
            }
        }
        if (sentDecision != null) {
            Text(
                text = stringResource(sentDecisionText(sentDecision)),
                style = MaterialTheme.typography.bodyMedium
            )
        } else {
            FlowRow(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Button(
                    onClick = { onDecision(Decision.APPROVE) },
                    enabled = !decisionsDisabled,
                    modifier = Modifier.heightIn(min = 48.dp)
                ) {
                    Text(text = stringResource(R.string.approval_approve))
                }
                SecondaryButton(
                    text = stringResource(R.string.approval_reject),
                    onClick = { onDecision(Decision.REJECT) },
                    modifier = Modifier.heightIn(min = 48.dp),
                    enabled = !decisionsDisabled
                )
            }
        }
    }
}

@Composable
private fun DecidedCard(decided: DecidedQuestion) {
    RoostCard(modifier = Modifier.fillMaxWidth()) {
        Text(text = decided.title, style = MaterialTheme.typography.titleSmall)
        val result = stringResource(decisionResultText(decided.decision))
        val place = decisionPlaceText(decided.by)?.let { stringResource(it) }
        Text(
            text = if (place == null) result else stringResource(R.string.decision_result_place, result, place),
            style = MaterialTheme.typography.bodyMedium
        )
        Text(
            text = timeText(decided.at),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
    }
}

/** The whole plan or the whole difference, line by line, because it can have thousands of lines. */
@Composable
private fun QuestionText(question: Question, onBack: () -> Unit, modifier: Modifier = Modifier) {
    BackHandler(onBack = onBack)
    val lines = remember(question.sha256) { question.text.lines() }
    Column(
        modifier = modifier.fillMaxSize().padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        SecondaryButton(text = stringResource(R.string.decision_back), onClick = onBack)
        SectionTitle(text = question.title)
        LazyColumn(modifier = Modifier.weight(1f)) {
            items(lines) { line ->
                val kind = textLineKind(line, question.format)
                val background = when (kind) {
                    TextLineKind.ADDED -> colorResource(R.color.roost_diff_added)
                    TextLineKind.REMOVED -> colorResource(R.color.roost_diff_removed)
                    TextLineKind.PLAIN, TextLineKind.HEADER -> Color.Transparent
                }
                Text(
                    text = line,
                    modifier = Modifier.fillMaxWidth().background(background),
                    style = MaterialTheme.typography.bodySmall,
                    fontFamily = if (question.format == "diff") FontFamily.Monospace else null,
                    color = if (kind == TextLineKind.HEADER) {
                        MaterialTheme.colorScheme.onSurfaceVariant
                    } else {
                        Color.Unspecified
                    }
                )
            }
        }
    }
}

@Composable
private fun ApprovalDialog(
    pending: PendingApproval,
    botLabel: String,
    onDismiss: () -> Unit,
    onConfirm: () -> Unit
) {
    val (titleRes, confirmRes) = when (pending.decision) {
        Decision.APPROVE -> R.string.approval_approve_title to R.string.approval_approve
        Decision.REJECT -> R.string.approval_reject_title to R.string.approval_reject
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(text = stringResource(titleRes)) },
        text = {
            Column(modifier = Modifier.verticalScroll(rememberScrollState())) {
                QuestionDetails(pending.question, botLabel)
            }
        },
        confirmButton = {
            TextButton(onClick = onConfirm) {
                Text(text = stringResource(confirmRes))
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text(text = stringResource(R.string.cancel))
            }
        }
    )
}

private fun sentDecisionText(decision: Decision): Int = when (decision) {
    Decision.APPROVE -> R.string.approval_sent_approve
    Decision.REJECT -> R.string.approval_sent_reject
}

@Composable
fun ApprovalsScreen(
    pairing: Pairing,
    container: AppContainer,
    activity: FragmentActivity,
    botLabels: Map<String, String>,
    modifier: Modifier = Modifier
) {
    val viewModel: ApprovalsViewModel = viewModel(key = "approvals_${pairing.deviceId}") {
        ApprovalsViewModel(container.signedClient(pairing))
    }
    val state by viewModel.state.collectAsStateWithLifecycle()
    val lifecycleOwner = LocalLifecycleOwner.current
    LaunchedEffect(lifecycleOwner, viewModel) {
        lifecycleOwner.repeatOnLifecycle(Lifecycle.State.STARTED) {
            viewModel.watch()
        }
    }
    val pending = remember { mutableStateOf<PendingApproval?>(null) }
    val openedText = rememberSaveable { mutableStateOf<String?>(null) }
    val approvalPrompt = remember(activity) { ApprovalPrompt(activity) }
    val unlockTitle = stringResource(R.string.approval_unlock_title)
    val open = state.questions?.open.orEmpty()
    val recent = state.questions?.recent.orEmpty()

    val opened = open.firstOrNull { it.id == openedText.value }
    if (opened != null) {
        QuestionText(question = opened, onBack = { openedText.value = null }, modifier = modifier)
        return
    }

    LazyColumn(
        modifier = modifier.fillMaxSize().padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        val error = state.error
        if (error != null) {
            item {
                Text(
                    text = stringResource(approvalErrorText(error)),
                    color = MaterialTheme.colorScheme.error
                )
            }
        }
        if (state.questions == null) {
            if (state.loading) {
                item { CircularProgressIndicator() }
            }
        } else if (open.isEmpty()) {
            item { Text(text = stringResource(R.string.approvals_empty)) }
        }
        items(open, key = { "open-${it.id}" }) { question ->
            QuestionCard(
                question = question,
                botLabel = botLabels[question.bot] ?: question.bot,
                sentDecision = state.sent[question.id],
                decisionsDisabled = state.deciding != null,
                onOpenText = { openedText.value = question.id },
                onDecision = { decision ->
                    pending.value = PendingApproval(question, decision)
                }
            )
        }
        if (recent.isNotEmpty()) {
            item { SectionTitle(text = stringResource(R.string.decisions_recent)) }
            items(recent, key = { "recent-${it.id}" }) { DecidedCard(it) }
        }
        item {
            SecondaryButton(
                text = stringResource(R.string.refresh),
                onClick = viewModel::refresh,
                enabled = !state.loading
            )
        }
    }

    val currentPending = pending.value
    if (currentPending != null) {
        ApprovalDialog(
            pending = currentPending,
            botLabel = botLabels[currentPending.question.bot] ?: currentPending.question.bot,
            onDismiss = { pending.value = null },
            onConfirm = {
                pending.value = null
                viewModel.decide(currentPending.question, currentPending.decision) { signature ->
                    approvalPrompt.unlock(signature, unlockTitle)
                }
            }
        )
    }
}
