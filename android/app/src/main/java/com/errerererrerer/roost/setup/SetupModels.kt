package com.errerererrerer.roost.setup

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** The longest name of a bot or a key that the PC takes. */
const val MAX_NAME_LENGTH = 40

/** A type of bot and the types that it cannot work without. */
@Serializable
data class SetupType(
    val type: String,
    val single: Boolean = false,
    val needs: List<String> = emptyList()
)

/** One bot of the PC, and the bots that would stop working without it. */
@Serializable
data class SetupBot(
    val name: String,
    val type: String,
    val label: String,
    val dependents: List<String> = emptyList()
)

/** A bot in the archive; [hinders] says why it cannot come back now, and is empty when it can. */
@Serializable
data class RemovedBot(
    val id: String,
    val name: String,
    val type: String,
    val label: String,
    val at: Long = 0L,
    val bytes: Long = 0L,
    val hinders: String = ""
)

@Serializable
data class SetupRepo(
    val name: String,
    val github: String = "",
    val current: Boolean = false,
    @SerialName("read_only") val readOnly: Boolean = false,
    val bots: List<String> = emptyList(),
    val key: String = "",
    val orders: Boolean = true
)

@Serializable
data class KeyAccess(
    val name: String,
    val read: Boolean = false,
    val write: Boolean = false
)

/** What GitHub said about a key the last time. */
@Serializable
data class KeyCheck(
    val at: Long = 0L,
    val state: String = "",
    val expires: Long? = null,
    val repos: List<KeyAccess> = emptyList(),
    val visible: List<String> = emptyList()
)

/** A key for GitHub without its value, which never leaves the PC. */
@Serializable
data class SetupKey(
    val id: String,
    val name: String,
    val repos: List<String> = emptyList(),
    val default: Boolean = false,
    val added: Long = 0L,
    val check: KeyCheck? = null
)

/** How far the PC is with something that the owner asked for. */
@Serializable
data class SetupProgress(
    val id: String,
    val action: String,
    val what: String = "",
    val state: String = "",
    val code: String = "",
    val text: String = "",
    val at: Long = 0L
)

/** Everything that the PC shows about its bots, repositories and keys. */
@Serializable
data class Setup(
    val available: Boolean,
    val types: List<SetupType> = emptyList(),
    val bots: List<SetupBot> = emptyList(),
    val archive: List<RemovedBot> = emptyList(),
    val repos: List<SetupRepo> = emptyList(),
    val keys: List<SetupKey> = emptyList(),
    val requests: List<SetupProgress> = emptyList()
) {
    /** Something is still to be done on the PC, so the screen asks more often. */
    val busy: Boolean get() = requests.any { it.state == "waiting" || it.state == "running" }

    fun botLabel(name: String): String = bots.firstOrNull { it.name == name }?.label ?: name
}

private val setupJson = Json { ignoreUnknownKeys = true }

fun parseSetup(body: String): Setup? = try {
    setupJson.decodeFromString(Setup.serializer(), body)
} catch (_: IllegalArgumentException) {
    null
}

/** One operation that the owner confirms with the fingerprint. Only the fields that it needs are sent. */
data class SetupCommand(
    val action: String,
    val target: String = "",
    val type: String = "",
    val name: String = "",
    val others: Boolean = false,
    val key: String = "",
    val bots: List<String>? = null,
    val readOnly: Boolean? = null
) {
    fun body(): String {
        val fields = linkedMapOf<String, JsonElement>("action" to JsonPrimitive(action))
        if (target.isNotEmpty()) fields["target"] = JsonPrimitive(target)
        if (type.isNotEmpty()) fields["type"] = JsonPrimitive(type)
        if (name.isNotEmpty()) fields["name"] = JsonPrimitive(name)
        if (others) fields["others"] = JsonPrimitive(true)
        if (key.isNotEmpty()) fields["key"] = JsonPrimitive(key)
        if (bots != null) fields["bots"] = JsonArray(bots.map { JsonPrimitive(it) })
        if (readOnly != null) fields["read_only"] = JsonPrimitive(readOnly)
        return JsonObject(fields).toString()
    }
}

fun addBot(type: String, name: String, others: Boolean) =
    SetupCommand("bot_add", type = type, name = name.trim(), others = others)

fun removeBot(bot: SetupBot) =
    SetupCommand("bot_remove", target = bot.name, others = bot.dependents.isNotEmpty())

fun restoreBot(bot: RemovedBot) = SetupCommand("bot_restore", target = bot.id)

fun deleteBot(bot: RemovedBot) = SetupCommand("bot_delete", target = bot.id)

fun addRepo(address: String, key: String) = SetupCommand("repo_add", name = address.trim(), key = key)

fun removeRepo(repo: SetupRepo) = SetupCommand("repo_remove", target = repo.name)

fun useRepo(repo: SetupRepo) = SetupCommand("repo_use", target = repo.name)

fun updateRepo(repo: SetupRepo) = SetupCommand("repo_update", target = repo.name)

fun setRepo(repo: SetupRepo, bots: List<String>, readOnly: Boolean) =
    SetupCommand("repo_set", target = repo.name, bots = bots, readOnly = readOnly)

/** An empty repository means all repositories without a key of their own; an empty key takes the key away. */
fun assignKey(repo: String, key: String) = SetupCommand("repo_key", target = repo, key = key)

fun renameKey(key: SetupKey, name: String) = SetupCommand("key_name", target = key.id, name = name.trim())

fun removeKey(key: SetupKey) = SetupCommand("key_remove", target = key.id)

fun checkKey(key: SetupKey) = SetupCommand("key_check", target = key.id)

/** The types that can be added now: not one of which there is a bot already and can be only one. The app shows the others with the reason. */
fun addableTypes(setup: Setup): List<SetupType> =
    setup.types.filter { type -> !type.single || setup.bots.none { it.type == type.type } }

/** The types that have to be made together with this one, in the order of the PC. */
fun missingTypes(setup: Setup, type: String): List<String> {
    val needed = mutableSetOf<String>()
    fun collect(name: String) {
        setup.types.firstOrNull { it.type == name }?.needs.orEmpty().forEach { if (needed.add(it)) collect(it) }
    }
    collect(type)
    return setup.types.map { it.type }.filter { name ->
        name in needed && name != type && setup.bots.none { it.type == name }
    }
}

private val repoAddress = Regex(
    "(?:https://github\\.com/)?[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][A-Za-z0-9._-]*?(?:\\.git)?/?"
)

/** The PC checks it again; this only spares a fingerprint for a typing error. */
fun isRepoAddress(text: String): Boolean = repoAddress.matches(text.trim())

/** A key must never be typed in on the phone, so a text that looks like one is refused before it is sent. */
fun looksLikeKey(text: String): Boolean =
    Regex("gh[a-z]_[A-Za-z0-9]{20}|github_pat_[A-Za-z0-9_]{20}").containsMatchIn(text)

fun isName(text: String): Boolean =
    text.isNotBlank() && text.trim().length <= MAX_NAME_LENGTH && !looksLikeKey(text)

enum class KeyState { UNCHECKED, WORKS, OFFLINE, ENDS_SOON, ENDED, REFUSED }

private const val DAY = 86_400L
private const val SOON_DAYS = 14L

/** Whole days until the key ends, or null when GitHub does not say it. */
fun daysLeft(key: SetupKey, now: Long): Long? = key.check?.expires?.let { Math.floorDiv(it - now, DAY) }

fun keyState(key: SetupKey, now: Long): KeyState {
    val check = key.check ?: return KeyState.UNCHECKED
    val expires = check.expires
    return when {
        check.state == "refused" -> KeyState.REFUSED
        expires != null && expires <= now -> KeyState.ENDED
        expires != null && expires - now <= SOON_DAYS * DAY -> KeyState.ENDS_SOON
        check.state == "offline" -> KeyState.OFFLINE
        else -> KeyState.WORKS
    }
}

/** Whole megabytes, at least one, for the size of a bot in the archive. */
fun megabytes(bytes: Long): Long = ((bytes + 500_000L) / 1_000_000L).coerceAtLeast(1L)
