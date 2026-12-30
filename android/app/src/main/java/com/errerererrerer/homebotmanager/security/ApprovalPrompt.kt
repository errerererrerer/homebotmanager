package com.errerererrerer.homebotmanager.security

import android.os.Build
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import com.errerererrerer.homebotmanager.R
import java.security.Signature
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

sealed interface UnlockResult {
    data class Unlocked(val signature: Signature) : UnlockResult
    data object Cancelled : UnlockResult
    data object Unavailable : UnlockResult
}

fun allowedAuthenticators(sdk: Int): Int {
    val biometric = BiometricManager.Authenticators.BIOMETRIC_STRONG
    return if (sdk >= Build.VERSION_CODES.R) {
        biometric or BiometricManager.Authenticators.DEVICE_CREDENTIAL
    } else {
        biometric
    }
}

fun unlockError(code: Int): UnlockResult = when (code) {
    BiometricPrompt.ERROR_USER_CANCELED,
    BiometricPrompt.ERROR_NEGATIVE_BUTTON,
    BiometricPrompt.ERROR_CANCELED -> UnlockResult.Cancelled
    else -> UnlockResult.Unavailable
}

class ApprovalPrompt(private val activity: FragmentActivity) {
    suspend fun unlock(signature: Signature, title: String): UnlockResult =
        suspendCancellableCoroutine { continuation ->
            val completed = AtomicBoolean(false)

            fun complete(result: UnlockResult) {
                if (completed.compareAndSet(false, true) && continuation.isActive) {
                    continuation.resume(result)
                }
            }

            val callback = object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    val unlockedSignature = result.cryptoObject?.signature
                    complete(
                        if (unlockedSignature == null) {
                            UnlockResult.Unavailable
                        } else {
                            UnlockResult.Unlocked(unlockedSignature)
                        }
                    )
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    complete(unlockError(errorCode))
                }

                override fun onAuthenticationFailed() {
                    // A failed attempt does not finish the authentication prompt.
                }
            }
            val prompt = BiometricPrompt(
                activity,
                ContextCompat.getMainExecutor(activity),
                callback
            )
            continuation.invokeOnCancellation { prompt.cancelAuthentication() }

            val authenticators = allowedAuthenticators(Build.VERSION.SDK_INT)
            val promptInfoBuilder = BiometricPrompt.PromptInfo.Builder()
                .setTitle(title)
                .setAllowedAuthenticators(authenticators)
            if (authenticators and BiometricManager.Authenticators.DEVICE_CREDENTIAL == 0) {
                promptInfoBuilder.setNegativeButtonText(activity.getString(R.string.cancel))
            }
            prompt.authenticate(
                promptInfoBuilder.build(),
                BiometricPrompt.CryptoObject(signature)
            )
        }
}
