package org.z4um41.zaum.core

import java.time.Instant
import java.util.Base64
import java.util.UUID
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString

data class VoiceTranscriptItem(
    val id: String = UUID.randomUUID().toString(),
    val role: Role,
    val text: String,
    val audioData: ByteArray? = null,
    val audioMime: String? = null,
    val timestamp: Instant = Instant.now(),
) {
    enum class Role {
        YOU,
        ZAUM,
        SYSTEM,
    }

    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is VoiceTranscriptItem) return false
        return id == other.id &&
            role == other.role &&
            text == other.text &&
            audioData.contentEquals(other.audioData) &&
            audioMime == other.audioMime &&
            timestamp == other.timestamp
    }

    override fun hashCode(): Int {
        var result = id.hashCode()
        result = 31 * result + role.hashCode()
        result = 31 * result + text.hashCode()
        result = 31 * result + (audioData?.contentHashCode() ?: 0)
        result = 31 * result + (audioMime?.hashCode() ?: 0)
        result = 31 * result + timestamp.hashCode()
        return result
    }
}

sealed class VoiceConnectionState {
    data object Disconnected : VoiceConnectionState()
    data object Connecting : VoiceConnectionState()
    data class Live(val mode: String) : VoiceConnectionState()
    data class Failed(val reason: String) : VoiceConnectionState()
}

/**
 * WebSocket client for `/ws/voice` (speaks-first greeting, text/audio turns,
 * barge-in `interrupt` -> `clear`, and `audio/mpeg` ElevenLabs or `audio/wav` mock payloads).
 */
class VoiceFaceClient(
    private val httpClient: OkHttpClient = defaultWebSocketClient(),
) {
    private val _connectionState = MutableStateFlow<VoiceConnectionState>(VoiceConnectionState.Disconnected)
    val connectionState: StateFlow<VoiceConnectionState> = _connectionState.asStateFlow()

    private val _transcript = MutableStateFlow<List<VoiceTranscriptItem>>(emptyList())
    val transcript: StateFlow<List<VoiceTranscriptItem>> = _transcript.asStateFlow()

    @Volatile
    var onAssistantSpeech: ((text: String, audioData: ByteArray?, audioMime: String?) -> Unit)? = null

    @Volatile
    private var webSocket: WebSocket? = null

    fun connect(faceBaseUrl: String) {
        disconnect()
        val wsUrl = try {
            webSocketUrl(faceBaseUrl)
        } catch (e: ZaumAPIException) {
            _connectionState.value = VoiceConnectionState.Failed(e.message ?: "Invalid URL")
            return
        }
        _connectionState.value = VoiceConnectionState.Connecting
        val request = Request.Builder().url(wsUrl).build()
        webSocket = httpClient.newWebSocket(
            request,
            object : WebSocketListener() {
                override fun onMessage(webSocket: WebSocket, text: String) {
                    handleRawMessage(text)
                }

                override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                    handleRawMessage(bytes.utf8())
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    webSocket.close(1000, null)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    if (this@VoiceFaceClient.webSocket === webSocket) {
                        this@VoiceFaceClient.webSocket = null
                        _connectionState.value = VoiceConnectionState.Disconnected
                    }
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    if (this@VoiceFaceClient.webSocket === webSocket) {
                        this@VoiceFaceClient.webSocket = null
                        _connectionState.value = VoiceConnectionState.Failed(
                            t.message ?: response?.message ?: "WebSocket connection failed",
                        )
                    }
                }
            },
        )
    }

    fun disconnect() {
        val active = webSocket
        webSocket = null
        active?.close(1000, "client disconnect")
        _connectionState.value = VoiceConnectionState.Disconnected
    }

    fun sendText(text: String, txnId: String = UUID.randomUUID().toString()): Boolean {
        val trimmed = text.trim()
        val active = webSocket ?: return false
        if (trimmed.isEmpty()) return false
        _transcript.update { it + VoiceTranscriptItem(role = VoiceTranscriptItem.Role.YOU, text = trimmed) }
        val payload = JsonObject(
            mapOf(
                "type" to JsonPrimitive("text"),
                "text" to JsonPrimitive(trimmed),
                "txn_id" to JsonPrimitive(txnId),
            ),
        )
        return active.send(CanonicalJSON.serialize(payload))
    }

    fun sendAudio(
        audio: ByteArray,
        mimeType: String = "audio/wav",
        txnId: String = UUID.randomUUID().toString(),
    ): Boolean {
        val active = webSocket ?: return false
        if (audio.isEmpty()) return false
        _transcript.update {
            it + VoiceTranscriptItem(
                role = VoiceTranscriptItem.Role.YOU,
                text = "[Audio turn: ${audio.size} bytes]",
            )
        }
        val payload = JsonObject(
            mapOf(
                "type" to JsonPrimitive("audio"),
                "audio_b64" to JsonPrimitive(Base64.getEncoder().encodeToString(audio)),
                "mime_type" to JsonPrimitive(mimeType),
                "txn_id" to JsonPrimitive(txnId),
            ),
        )
        return active.send(CanonicalJSON.serialize(payload))
    }

    fun interrupt(): Boolean {
        val active = webSocket ?: return false
        return active.send("""{"type":"interrupt"}""")
    }

    internal fun handleRawMessage(rawText: String) {
        val event = runCatching {
            ZaumJson.decodeFromString(VoiceEvent.serializer(), rawText)
        }.getOrNull() ?: return
        handleEvent(event)
    }

    internal fun handleEvent(event: VoiceEvent) {
        when (event.type) {
            "greeting" -> {
                _connectionState.value = VoiceConnectionState.Live(mode = event.mode ?: "live")
                val greetingText = event.text?.takeIf { it.isNotBlank() }
                    ?: event.greeting?.takeIf { it.isNotBlank() }
                if (greetingText != null) {
                    val audio = event.audioB64?.let { runCatching { Base64.getDecoder().decode(it) }.getOrNull() }
                    val mime = event.audioMime
                    _transcript.update {
                        it + VoiceTranscriptItem(
                            role = VoiceTranscriptItem.Role.ZAUM,
                            text = greetingText,
                            audioData = audio,
                            audioMime = mime,
                        )
                    }
                    onAssistantSpeech?.invoke(greetingText, audio, mime)
                }
            }
            "reply" -> {
                val replyText = event.text.orEmpty()
                val audio = event.audioB64?.let { runCatching { Base64.getDecoder().decode(it) }.getOrNull() }
                val mime = event.audioMime
                if (replyText.isNotEmpty() || audio != null) {
                    _transcript.update {
                        it + VoiceTranscriptItem(
                            role = VoiceTranscriptItem.Role.ZAUM,
                            text = replyText.ifEmpty { "[Audio reply: ${mime ?: "audio"}]" },
                            audioData = audio,
                            audioMime = mime,
                        )
                    }
                    onAssistantSpeech?.invoke(replyText, audio, mime)
                }
            }
            "clear" -> {
                _transcript.update {
                    it + VoiceTranscriptItem(role = VoiceTranscriptItem.Role.SYSTEM, text = "Interrupted")
                }
            }
        }
    }

    companion object {
        fun webSocketUrl(faceBaseUrl: String): String {
            val trimmed = faceBaseUrl.trim().trimEnd('/')
            val wsPrefix = when {
                trimmed.startsWith("https://", ignoreCase = true) -> "wss://" + trimmed.substring(8)
                trimmed.startsWith("http://", ignoreCase = true) -> "ws://" + trimmed.substring(7)
                trimmed.startsWith("wss://", ignoreCase = true) || trimmed.startsWith("ws://", ignoreCase = true) -> trimmed
                else -> throw ZaumAPIException.InvalidUrl(faceBaseUrl)
            }
            return if (wsPrefix.endsWith("/ws/voice")) wsPrefix else "$wsPrefix/ws/voice"
        }

        fun defaultWebSocketClient(): OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.MILLISECONDS)
            .pingInterval(20, TimeUnit.SECONDS)
            .build()
    }
}
