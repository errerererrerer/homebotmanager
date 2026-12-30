package com.errerererrerer.homebotmanager.approvals

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.errerererrerer.homebotmanager.AppContainer
import com.errerererrerer.homebotmanager.R
import com.errerererrerer.homebotmanager.pairing.Pairing
import com.errerererrerer.homebotmanager.security.ApprovalPrompt

private data class PendingApproval(val order: Order, val decision: Decision)

@Composable
private fun OrderDetails(order: Order) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(text = order.plan, style = MaterialTheme.typography.titleMedium)
        order.groups.forEachIndexed { index, group ->
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(text = group.title, style = MaterialTheme.typography.titleSmall)
                order.summary.getOrNull(index)?.let { description ->
                    Text(text = description, style = MaterialTheme.typography.bodyMedium)
                }
            }
        }
    }
}

@Composable
private fun OrderCard(
    order: Order,
    sentDecision: Decision?,
    decisionsDisabled: Boolean,
    onDecision: (Decision) -> Unit
) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            OrderDetails(order)
            if (sentDecision != null) {
                Text(
                    text = stringResource(sentDecisionText(sentDecision)),
                    style = MaterialTheme.typography.bodyMedium
                )
            } else {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        onClick = { onDecision(Decision.APPROVE) },
                        enabled = !decisionsDisabled
                    ) {
                        Text(text = stringResource(R.string.approval_approve))
                    }
                    Button(
                        onClick = { onDecision(Decision.REJECT) },
                        enabled = !decisionsDisabled
                    ) {
                        Text(text = stringResource(R.string.approval_reject))
                    }
                }
            }
        }
    }
}

@Composable
private fun ApprovalDialog(
    pending: PendingApproval,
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
                OrderDetails(pending.order)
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

private fun approvalErrorText(error: ApprovalError): Int = when (error) {
    ApprovalError.OFFLINE -> R.string.approval_error_offline
    ApprovalError.UNPAIRED -> R.string.approval_error_unpaired
    ApprovalError.SERVER -> R.string.approval_error_server
    ApprovalError.NO_KEY -> R.string.approval_error_no_key
    ApprovalError.UNLOCK_UNAVAILABLE -> R.string.approval_error_unlock_unavailable
    ApprovalError.CHANGED -> R.string.approval_error_changed
    ApprovalError.GONE -> R.string.approval_error_gone
    ApprovalError.ALREADY_DECIDED -> R.string.approval_error_already_decided
}

@Composable
fun ApprovalsScreen(
    pairing: Pairing,
    container: AppContainer,
    activity: FragmentActivity,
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
    val approvalPrompt = remember(activity) { ApprovalPrompt(activity) }
    val unlockTitle = stringResource(R.string.approval_unlock_title)

    LazyColumn(
        modifier = modifier.fillMaxSize().padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        item {
            Text(
                text = stringResource(R.string.approvals_title),
                style = MaterialTheme.typography.headlineSmall
            )
        }
        if (state.loading) {
            item { CircularProgressIndicator() }
        }
        val orders = state.orders
        if (orders != null) {
            if (orders.isEmpty()) {
                item { Text(text = stringResource(R.string.approvals_empty)) }
            } else {
                items(orders, key = { it.id }) { order ->
                    OrderCard(
                        order = order,
                        sentDecision = state.sent[order.id],
                        decisionsDisabled = state.deciding != null,
                        onDecision = { decision ->
                            pending.value = PendingApproval(order, decision)
                        }
                    )
                }
            }
        }
        val error = state.error
        if (error != null) {
            item {
                Text(
                    text = stringResource(approvalErrorText(error)),
                    color = MaterialTheme.colorScheme.error
                )
            }
        }
        item {
            Button(onClick = viewModel::refresh, enabled = !state.loading) {
                Text(text = stringResource(R.string.refresh))
            }
        }
    }

    val currentPending = pending.value
    if (currentPending != null) {
        ApprovalDialog(
            pending = currentPending,
            onDismiss = { pending.value = null },
            onConfirm = {
                pending.value = null
                viewModel.decide(currentPending.order, currentPending.decision) { signature ->
                    approvalPrompt.unlock(signature, unlockTitle)
                }
            }
        )
    }
}
