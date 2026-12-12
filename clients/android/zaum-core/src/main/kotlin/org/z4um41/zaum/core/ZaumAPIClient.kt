package org.z4um41.zaum.core

import java.net.URLEncoder
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.DeserializationStrategy
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody

@Serializable
data class ProblemDetail(
    val type: String,
    val title: String,
    val status: Int,
    val detail: String,
    val instance: String? = null,
)

sealed class ZaumAPIException(message: String) : Exception(message) {
    class InvalidUrl(val raw: String) : ZaumAPIException("Invalid ZAUM URL: $raw")
    class HttpError(val code: Int, val body: String) : ZaumAPIException("HTTP $code: $body")
    class Problem(val problem: ProblemDetail) : ZaumAPIException("${problem.title} (${problem.status}): ${problem.detail}")
}

data class APIConfiguration(
    val apiBaseUrl: String,
    val faceBaseUrl: String,
    val bearerToken: String,
) {
    val originHeaderValue: String
        get() {
            val parsed = apiBaseUrl.toHttpUrlOrNull() ?: return apiBaseUrl.trimEnd('/')
            val defaultPort = (parsed.scheme == "http" && parsed.port == 80) ||
                (parsed.scheme == "https" && parsed.port == 443)
            return if (defaultPort) {
                "${parsed.scheme}://${parsed.host}"
            } else {
                "${parsed.scheme}://${parsed.host}:${parsed.port}"
            }
        }
}

class ZaumAPIClient(
    val config: APIConfiguration,
    private val httpClient: OkHttpClient = defaultHttpClient(),
) {
    @Serializable
    private data class DecisionPayload(
        val operation: String,
        val decision: String,
        @SerialName("grant_standing") val grantStanding: Boolean,
        val reason: String,
    )

    @Serializable
    private data class OutsideStatePayload(
        val operation: String,
        val state: String,
        val reason: String,
    )

    suspend fun healthz(): HealthResponse =
        request(
            method = "GET",
            path = "/healthz",
            authenticated = false,
            deserializer = HealthResponse.serializer(),
        )

    suspend fun fetchConsole(): ConsoleSnapshot =
        request(
            method = "GET",
            path = "/v1/console",
            authenticated = true,
            deserializer = ConsoleSnapshot.serializer(),
        )

    suspend fun decideAction(
        requestId: String,
        decision: ActionDecision,
        grantStanding: Boolean,
        reason: String,
    ): JsonObject {
        val encodedId = urlEncodeSegment(requestId)
        val payload = DecisionPayload(
            operation = "android-dec-$encodedId-${System.currentTimeMillis()}",
            decision = decision.wireValue,
            grantStanding = grantStanding,
            reason = reason,
        )
        val bodyJson = ZaumJson.encodeToString(DecisionPayload.serializer(), payload)
        return request(
            method = "POST",
            path = "/v1/outside/action-requests/$encodedId/decision",
            bodyJson = bodyJson,
            authenticated = true,
            deserializer = JsonObject.serializer(),
        )
    }

    suspend fun setOutsideState(
        being: String,
        state: OutsideSleepState,
        reason: String,
    ): JsonObject {
        val encodedBeing = urlEncodeSegment(being)
        val payload = OutsideStatePayload(
            operation = "android-state-$encodedBeing-${System.currentTimeMillis()}",
            state = state.wireValue,
            reason = reason,
        )
        val bodyJson = ZaumJson.encodeToString(OutsideStatePayload.serializer(), payload)
        return request(
            method = "PUT",
            path = "/v1/beings/$encodedBeing/outside-state",
            bodyJson = bodyJson,
            authenticated = true,
            deserializer = JsonObject.serializer(),
        )
    }

    suspend fun ingestSomaBatch(batch: SomaIngestBatch): SomaIngestResponse {
        val bodyJson = CanonicalJSON.serialize(batch.toJsonElement())
        return request(
            method = "POST",
            path = "/v1/soma/observations",
            bodyJson = bodyJson,
            authenticated = true,
            deserializer = SomaIngestResponse.serializer(),
        )
    }

    suspend fun fetchSomaState(deviceId: String? = null): SomaLatestResponse {
        val query = if (deviceId != null) mapOf("device_id" to deviceId) else emptyMap()
        return request(
            method = "GET",
            path = "/v1/soma/state",
            queryParams = query,
            authenticated = true,
            deserializer = SomaLatestResponse.serializer(),
        )
    }

    private suspend fun <T> request(
        method: String,
        path: String,
        queryParams: Map<String, String> = emptyMap(),
        bodyJson: String? = null,
        authenticated: Boolean,
        deserializer: DeserializationStrategy<T>,
    ): T = withContext(Dispatchers.IO) {
        val url = buildUrl(path, queryParams)
        val reqBuilder = Request.Builder()
            .url(url)
            .header("Accept", "application/json")

        if (authenticated) {
            reqBuilder.header("Authorization", "Bearer ${config.bearerToken}")
        }

        if (method == "GET" || method == "HEAD") {
            reqBuilder.method(method, null)
        } else {
            reqBuilder.header("Origin", config.originHeaderValue)
            val requestBody = (bodyJson ?: "{}").toRequestBody(JSON_MEDIA_TYPE)
            reqBuilder.method(method, requestBody)
        }

        httpClient.newCall(reqBuilder.build()).execute().use { response ->
            val responseText = response.body?.string().orEmpty()
            if (!response.isSuccessful) {
                val problem = runCatching {
                    ZaumJson.decodeFromString(ProblemDetail.serializer(), responseText)
                }.getOrNull()
                if (problem != null) {
                    throw ZaumAPIException.Problem(problem)
                }
                throw ZaumAPIException.HttpError(response.code, responseText)
            }
            ZaumJson.decodeFromString(deserializer, responseText)
        }
    }

    private fun buildUrl(path: String, queryParams: Map<String, String>): HttpUrl {
        val base = config.apiBaseUrl.trimEnd('/')
        val full = "$base$path"
        val parsed = full.toHttpUrlOrNull() ?: throw ZaumAPIException.InvalidUrl(full)
        if (queryParams.isEmpty()) return parsed
        val builder = parsed.newBuilder()
        queryParams.forEach { (k, v) -> builder.addQueryParameter(k, v) }
        return builder.build()
    }

    private fun urlEncodeSegment(raw: String): String =
        URLEncoder.encode(raw, Charsets.UTF_8.name()).replace("+", "%20")

    companion object {
        private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()

        fun defaultHttpClient(): OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(15, TimeUnit.SECONDS)
            .writeTimeout(15, TimeUnit.SECONDS)
            .build()
    }
}
