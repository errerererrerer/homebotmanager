package com.errerererrerer.roost.status

import android.content.Context
import android.content.pm.PackageManager
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** Raise it when the app needs something new from the server. The server has `OLDEST_APP` for the other way. */
const val OLDEST_SERVER = "1.0.0"

@Serializable
data class ServerInfo(
    val version: String? = null,
    @SerialName("oldest_app") val oldestApp: String? = null
)

enum class OldPart { APP, SERVER }

/** One side is too old for the other one and has to be updated to at least [needed]. */
data class VersionProblem(val oldPart: OldPart, val needed: String)

/** Servers before 1.0 do not send [server] at all. A version that cannot be read is no reason for a warning. */
fun versionProblem(server: ServerInfo?, appVersion: String?): VersionProblem? = when {
    isOlder(appVersion, server?.oldestApp) ->
        VersionProblem(OldPart.APP, requireNotNull(server?.oldestApp))
    server == null || isOlder(server.version, OLDEST_SERVER) ->
        VersionProblem(OldPart.SERVER, OLDEST_SERVER)
    else -> null
}

private val versionPattern = Regex("^(\\d{1,6})\\.(\\d{1,6})\\.(\\d{1,6})$")

private fun isOlder(version: String?, needed: String?): Boolean {
    val have = versionNumbers(version) ?: return false
    val want = versionNumbers(needed) ?: return false
    val different = have.zip(want).firstOrNull { (a, b) -> a != b } ?: return false
    return different.first < different.second
}

private fun versionNumbers(version: String?): List<Int>? =
    version?.let { versionPattern.matchEntire(it) }?.groupValues?.drop(1)?.map { it.toInt() }

fun appVersionName(context: Context): String? = try {
    context.packageManager.getPackageInfo(context.packageName, 0).versionName
} catch (_: PackageManager.NameNotFoundException) {
    null
}
