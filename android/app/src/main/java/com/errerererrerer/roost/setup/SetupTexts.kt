package com.errerererrerer.roost.setup

import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import com.errerererrerer.roost.R
import com.errerererrerer.roost.formatDateText
import java.time.ZoneId

/** What a type of bot is for, or null for a type that this version does not know. */
fun typeText(type: String): Int? = when (type) {
    "coder" -> R.string.setup_type_coder
    "reviewer" -> R.string.setup_type_reviewer
    "planner" -> R.string.setup_type_planner
    "admin" -> R.string.setup_type_admin
    "dailywork" -> R.string.setup_type_dailywork
    else -> null
}

fun actionText(action: String): Int? = when (action) {
    "bot_add" -> R.string.setup_action_bot_add
    "bot_remove" -> R.string.setup_action_bot_remove
    "bot_restore" -> R.string.setup_action_bot_restore
    "bot_delete" -> R.string.setup_action_bot_delete
    "repo_add" -> R.string.setup_action_repo_add
    "repo_remove" -> R.string.setup_action_repo_remove
    "repo_use" -> R.string.setup_action_repo_use
    "repo_set" -> R.string.setup_action_repo_set
    "repo_update" -> R.string.setup_action_repo_update
    "repo_key" -> R.string.setup_action_repo_key
    "key_name" -> R.string.setup_action_key_name
    "key_remove" -> R.string.setup_action_key_remove
    "key_check" -> R.string.setup_action_key_check
    else -> null
}

fun progressText(state: String): Int = when (state) {
    "waiting" -> R.string.setup_state_waiting
    "running" -> R.string.setup_state_running
    "done" -> R.string.setup_state_done
    else -> R.string.setup_state_failed
}

/** Something failed, or it was done and the owner has to know more about it. */
fun hasReason(request: SetupProgress): Boolean = request.state == "failed" || request.code.isNotEmpty()

/** Why something did not work, or null for an unknown reason; then the words of the PC are shown. */
fun reasonText(code: String): Int? = when (code) {
    "order" -> R.string.setup_reason_order
    "working" -> R.string.setup_reason_working
    "model" -> R.string.setup_reason_model
    "unknown" -> R.string.setup_reason_unknown
    "exists" -> R.string.setup_reason_exists
    "needs" -> R.string.setup_reason_needs
    "dependents" -> R.string.setup_reason_dependents
    "many" -> R.string.setup_reason_many
    "folder" -> R.string.setup_reason_folder
    "address" -> R.string.setup_reason_address
    "nobody" -> R.string.setup_reason_nobody
    "name" -> R.string.setup_reason_name
    "offline" -> R.string.setup_reason_offline
    "github" -> R.string.setup_reason_github
    "start" -> R.string.setup_reason_start
    "docker" -> R.string.setup_reason_docker
    "server" -> R.string.setup_reason_server
    "interrupted" -> R.string.setup_reason_interrupted
    "undone" -> R.string.setup_reason_undone
    "back" -> R.string.setup_reason_back
    "missing" -> R.string.setup_reason_missing
    "off" -> R.string.setup_reason_off
    "empty" -> R.string.setup_reason_empty
    "expired" -> R.string.setup_reason_expired
    "compose" -> R.string.setup_reason_compose
    else -> null
}

fun keyStateText(state: KeyState): Int = when (state) {
    KeyState.UNCHECKED -> R.string.setup_key_unchecked
    KeyState.WORKS -> R.string.setup_key_works
    KeyState.OFFLINE -> R.string.setup_key_offline
    KeyState.ENDS_SOON -> R.string.setup_key_ends_soon
    KeyState.ENDED -> R.string.setup_key_ended
    KeyState.REFUSED -> R.string.setup_key_refused
}

@Composable
internal fun typeLabel(type: String): String = typeText(type)?.let { stringResource(it) } ?: type

@Composable
internal fun dateText(epochSeconds: Long): String =
    formatDateText(epochSeconds, LocalConfiguration.current.locales[0], ZoneId.systemDefault())
