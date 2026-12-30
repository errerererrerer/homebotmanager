package com.errerererrerer.homebotmanager.http

import java.io.IOException
import java.net.HttpURLConnection
import java.net.URI
import java.net.URISyntaxException
import java.util.Locale
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

sealed interface ApiResult {
    data class Success(val body: String) : ApiResult
    data class Refused(val status: Int, val detail: String) : ApiResult
    data object Offline : ApiResult
}

fun interface Transport {
    suspend fun send(
        method: String,
        path: String,
        headers: Map<String, String>,
        body: ByteArray
    ): ApiResult
}

class ServerClient(
    private val address: ServerAddress,
    private val dispatcher: CoroutineDispatcher,
    private val readTimeoutMillis: Int = 30_000
) : Transport {
    override suspend fun send(
        method: String,
        path: String,
        headers: Map<String, String>,
        body: ByteArray
    ): ApiResult = withContext(dispatcher) {
        var connection: HttpURLConnection? = null
        try {
            val url = URI(address.baseUrl + path).toURL()
            val opened = url.openConnection() as HttpURLConnection
            connection = opened
            opened.apply {
                requestMethod = method.uppercase(Locale.ROOT)
                connectTimeout = 10_000
                readTimeout = readTimeoutMillis
                instanceFollowRedirects = false
                useCaches = false
                headers.forEach { (name, value) -> setRequestProperty(name, value) }
                if (requestMethod == "POST") {
                    if (headers.keys.none { it.equals("Content-Type", ignoreCase = true) }) {
                        setRequestProperty("Content-Type", "application/json")
                    }
                    doOutput = true
                    setFixedLengthStreamingMode(body.size)
                    outputStream.use { it.write(body) }
                }
            }

            val status = opened.responseCode
            val stream = if (status in 200..299) opened.inputStream else opened.errorStream
            val responseBody = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() } ?: ""
            if (status in 200..299) {
                ApiResult.Success(responseBody)
            } else {
                ApiResult.Refused(status, responseDetail(responseBody))
            }
        } catch (_: IOException) {
            ApiResult.Offline
        } catch (_: URISyntaxException) {
            ApiResult.Offline
        } finally {
            connection?.disconnect()
        }
    }
}

private fun responseDetail(body: String): String {
    if (body.isEmpty()) return ""
    return try {
        val json = Json.parseToJsonElement(body) as? JsonObject ?: return ""
        val detail = json["detail"] as? JsonPrimitive ?: return ""
        if (detail.isString) detail.content else ""
    } catch (_: IllegalArgumentException) {
        ""
    }
}
