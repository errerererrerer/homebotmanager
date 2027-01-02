package com.errerererrerer.roost.approvals

import com.errerererrerer.roost.R
import com.errerererrerer.roost.http.ApiResult
import com.errerererrerer.roost.http.SignedClient
import com.errerererrerer.roost.security.UnlockResult
import java.security.Signature

enum class ApprovalError {
    OFFLINE,
    UNPAIRED,
    SERVER,
    NO_KEY,
    UNLOCK_UNAVAILABLE,
    CHANGED,
    GONE,
    ALREADY_DECIDED,
    NOT_RUNNING
}

sealed interface ApprovedResult {
    data object Sent : ApprovedResult
    data object Cancelled : ApprovedResult
    data class Failed(val error: ApprovalError) : ApprovedResult
}

/** Sends one request signed with the key behind the fingerprint. */
suspend fun SignedClient.sendApproved(
    path: String,
    body: String,
    unlock: suspend (Signature) -> UnlockResult
): ApprovedResult {
    val signature = approvalSignature() ?: return ApprovedResult.Failed(ApprovalError.NO_KEY)
    return when (val unlocked = unlock(signature)) {
        UnlockResult.Cancelled -> ApprovedResult.Cancelled
        UnlockResult.Unavailable -> ApprovedResult.Failed(ApprovalError.UNLOCK_UNAVAILABLE)
        is UnlockResult.Unlocked -> when (val result = postApproved(path, body, unlocked.signature)) {
            is ApiResult.Success -> ApprovedResult.Sent
            ApiResult.Offline -> ApprovedResult.Failed(ApprovalError.OFFLINE)
            is ApiResult.Refused -> ApprovedResult.Failed(refusalError(result))
        }
    }
}

private fun refusalError(result: ApiResult.Refused): ApprovalError = when {
    result.status == 409 && result.detail == "question changed" -> ApprovalError.CHANGED
    result.status == 409 && result.detail == "already decided" -> ApprovalError.ALREADY_DECIDED
    result.status == 409 && result.detail == "expired" -> ApprovalError.GONE
    result.status == 409 && result.detail == "not running" -> ApprovalError.NOT_RUNNING
    result.status == 404 -> ApprovalError.GONE
    result.status == 401 -> ApprovalError.UNPAIRED
    else -> ApprovalError.SERVER
}

internal fun approvalErrorText(error: ApprovalError): Int = when (error) {
    ApprovalError.OFFLINE -> R.string.approval_error_offline
    ApprovalError.UNPAIRED -> R.string.approval_error_unpaired
    ApprovalError.SERVER -> R.string.approval_error_server
    ApprovalError.NO_KEY -> R.string.approval_error_no_key
    ApprovalError.UNLOCK_UNAVAILABLE -> R.string.approval_error_unlock_unavailable
    ApprovalError.CHANGED -> R.string.approval_error_changed
    ApprovalError.GONE -> R.string.approval_error_gone
    ApprovalError.ALREADY_DECIDED -> R.string.approval_error_already_decided
    ApprovalError.NOT_RUNNING -> R.string.steer_not_running
}
