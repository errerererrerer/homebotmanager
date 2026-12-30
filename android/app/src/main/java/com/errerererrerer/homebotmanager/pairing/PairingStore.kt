package com.errerererrerer.homebotmanager.pairing

import android.content.Context
import android.content.SharedPreferences
import com.errerererrerer.homebotmanager.http.ServerAddress
import com.errerererrerer.homebotmanager.http.parseServerAddress
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.withContext

private val deviceIdPattern = Regex("[0-9a-f]{32}")

internal fun isValidDeviceId(value: String): Boolean = deviceIdPattern.matches(value)

data class Pairing(val address: ServerAddress, val deviceId: String)

interface PairingStore {
    suspend fun load(): Pairing?
    suspend fun save(pairing: Pairing)
    suspend fun clear()
}

class PreferencesPairingStore(
    private val context: Context,
    private val dispatcher: CoroutineDispatcher
) : PairingStore {
    private fun preferences(): SharedPreferences = context.getSharedPreferences("pairing", Context.MODE_PRIVATE)

    override suspend fun load(): Pairing? = withContext(dispatcher) {
        val prefs = preferences()
        val addressText = prefs.getString("address", null) ?: return@withContext null
        val deviceId = prefs.getString("device_id", null) ?: return@withContext null
        val address = parseServerAddress(addressText) ?: return@withContext null
        if (!isValidDeviceId(deviceId)) return@withContext null
        Pairing(address, deviceId)
    }

    override suspend fun save(pairing: Pairing) {
        withContext(dispatcher) {
            check(
                preferences().edit()
                    .putString("address", pairing.address.baseUrl)
                    .putString("device_id", pairing.deviceId)
                    .commit()
            ) { "Could not save pairing" }
        }
    }

    override suspend fun clear() {
        withContext(dispatcher) {
            check(preferences().edit().clear().commit()) { "Could not clear pairing" }
        }
    }
}
