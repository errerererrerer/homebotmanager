package com.errerererrerer.homebotmanager.security

import androidx.biometric.BiometricManager.Authenticators.BIOMETRIC_STRONG
import androidx.biometric.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import androidx.biometric.BiometricPrompt
import org.junit.Assert.assertEquals
import org.junit.Test

class ApprovalPromptTest {
    @Test
    fun allowedAuthenticatorsMatchSdk() {
        assertEquals(BIOMETRIC_STRONG, allowedAuthenticators(28))
        assertEquals(BIOMETRIC_STRONG, allowedAuthenticators(29))
        assertEquals(BIOMETRIC_STRONG or DEVICE_CREDENTIAL, allowedAuthenticators(30))
        assertEquals(BIOMETRIC_STRONG or DEVICE_CREDENTIAL, allowedAuthenticators(37))
    }

    @Test
    fun unlockErrorsMapToResults() {
        assertEquals(UnlockResult.Cancelled, unlockError(BiometricPrompt.ERROR_USER_CANCELED))
        assertEquals(UnlockResult.Cancelled, unlockError(BiometricPrompt.ERROR_NEGATIVE_BUTTON))
        assertEquals(UnlockResult.Cancelled, unlockError(BiometricPrompt.ERROR_CANCELED))
        assertEquals(UnlockResult.Unavailable, unlockError(BiometricPrompt.ERROR_NO_BIOMETRICS))
        assertEquals(UnlockResult.Unavailable, unlockError(BiometricPrompt.ERROR_LOCKOUT))
        assertEquals(UnlockResult.Unavailable, unlockError(999))
    }
}
