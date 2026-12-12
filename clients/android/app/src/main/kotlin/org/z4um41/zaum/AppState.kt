package org.z4um41.zaum

import android.content.Context
import android.media.MediaPlayer
import android.speech.tts.TextToSpeech
import java.io.File
import java.util.Locale
import java.util.UUID
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import org.z4um41.zaum.core.APIConfiguration
import org.z4um41.zaum.core.ActionDecision
import org.z4um41.zaum.core.ConsoleSnapshot
import org.z4um41.zaum.core.FileDeviceKeyStore
import org.z4um41.zaum.core.OutsideSleepState
import org.z4um41.zaum.core.SomaChainState
import org.z4um41.zaum.core.SomaLatestResponse
import org.z4um41.zaum.core.SomaObservationQueue
import org.z4um41.zaum.core.SomaSigner
import org.z4um41.zaum.core.VoiceFaceClient
import org.z4um41.zaum.core.ZaumAPIClient

class AppState(
    private val context: Context,
) {
    private val prefs = context.getSharedPreferences("zaum_android_prefs", Context.MODE_PRIVATE)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    val sensorCollector = SomaSensorCollector(context)
    val voiceClient = VoiceFaceClient()

    private val _apiBaseUrl = MutableStateFlow(prefs.getString(KEY_API_URL, DEFAULT_API_URL) ?: DEFAULT_API_URL)
    val apiBaseUrl: StateFlow<String> = _apiBaseUrl.asStateFlow()

    private val _faceBaseUrl = MutableStateFlow(prefs.getString(KEY_FACE_URL, DEFAULT_FACE_URL) ?: DEFAULT_FACE_URL)
    val faceBaseUrl: StateFlow<String> = _faceBaseUrl.asStateFlow()

    private val _bearerToken = MutableStateFlow(prefs.getString(KEY_TOKEN, "") ?: "")
    val bearerToken: StateFlow<String> = _bearerToken.asStateFlow()

    private val _deviceId = MutableStateFlow(loadOrCreateDeviceId())
    val deviceId: StateFlow<String> = _deviceId.asStateFlow()

    private val _isPaired = MutableStateFlow(prefs.getBoolean(KEY_PAIRED, false) && _bearerToken.value.isNotBlank())
    val isPaired: StateFlow<Boolean> = _isPaired.asStateFlow()

    private val _consoleSnapshot = MutableStateFlow<ConsoleSnapshot?>(null)
    val consoleSnapshot: StateFlow<ConsoleSnapshot?> = _consoleSnapshot.asStateFlow()

    private val _somaLatest = MutableStateFlow<SomaLatestResponse?>(null)
    val somaLatest: StateFlow<SomaLatestResponse?> = _somaLatest.asStateFlow()

    private val _chainState = MutableStateFlow(SomaChainState())
    val chainState: StateFlow<SomaChainState> = _chainState.asStateFlow()

    private val _latestSensorSample = MutableStateFlow<SomaSensorSnapshot?>(null)
    val latestSensorSample: StateFlow<SomaSensorSnapshot?> = _latestSensorSample.asStateFlow()

    private val _statusMessage = MutableStateFlow<String?>(null)
    val statusMessage: StateFlow<String?> = _statusMessage.asStateFlow()

    private val _errorMessage = MutableStateFlow<String?>(null)
    val errorMessage: StateFlow<String?> = _errorMessage.asStateFlow()

    private val _isBusy = MutableStateFlow(false)
    val isBusy: StateFlow<Boolean> = _isBusy.asStateFlow()

    private var apiClient: ZaumAPIClient? = null
    private var somaQueue: SomaObservationQueue? = null
    private var mediaPlayer: MediaPlayer? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false

    init {
        sensorCollector.start()
        initAudioAndSigner()
        if (_isPaired.value) {
            rebuildClient()
            refreshConsole()
            refreshSomaState()
        }
    }

    private fun loadOrCreateDeviceId(): String {
        val existing = prefs.getString(KEY_DEVICE_ID, null)
        if (!existing.isNullOrBlank()) return existing
        val created = "android-${UUID.randomUUID().toString().take(8).lowercase(Locale.US)}"
        prefs.edit().putString(KEY_DEVICE_ID, created).apply()
        return created
    }

    private fun initAudioAndSigner() {
        tts = TextToSpeech(context) { status ->
            ttsReady = status == TextToSpeech.SUCCESS
            if (ttsReady) {
                tts?.language = Locale.US
            }
        }
        voiceClient.onAssistantSpeech = { text, audioData, audioMime ->
            if (audioData != null && audioData.isNotEmpty()) {
                playAudioBytes(audioData, audioMime)
            } else if (text.isNotBlank() && ttsReady) {
                tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "zaum-voice")
            }
        }

        runCatching {
            val keyStore = FileDeviceKeyStore(File(context.filesDir, "keys"))
            val signer = SomaSigner(keyStore)
            val queue = SomaObservationQueue(
                deviceId = _deviceId.value,
                signer = signer,
                file = File(context.filesDir, "soma-queue.json"),
            )
            somaQueue = queue
            _chainState.value = queue.snapshot()
        }.onFailure { err ->
            _errorMessage.value = "Ed25519 signer unavailable on this API level: ${err.message}"
        }
    }

    private fun playAudioBytes(bytes: ByteArray, mime: String?) {
        scope.launch(Dispatchers.Main.immediate) {
            runCatching {
                mediaPlayer?.release()
                val ext = if (mime?.contains("mpeg", ignoreCase = true) == true) "mp3" else "wav"
                val tmp = File(context.cacheDir, "zaum_reply.$ext")
                tmp.writeBytes(bytes)
                val player = MediaPlayer()
                player.setDataSource(tmp.absolutePath)
                player.setOnCompletionListener { it.release() }
                player.prepare()
                player.start()
                mediaPlayer = player
            }
        }
    }

    fun stopPlayback() {
        runCatching {
            mediaPlayer?.stop()
            mediaPlayer?.release()
            mediaPlayer = null
            tts?.stop()
        }
    }

    fun pairAndConnect(apiUrl: String, faceUrl: String, token: String) {
        val cleanApi = apiUrl.trim().trimEnd('/')
        val cleanFace = faceUrl.trim().trimEnd('/')
        val cleanToken = token.trim()
        if (cleanApi.isEmpty() || cleanToken.isEmpty()) {
            _errorMessage.value = "API URL and Owner Bearer Token are required."
            return
        }
        scope.launch {
            _isBusy.value = true
            _errorMessage.value = null
            _statusMessage.value = "Checking ZAUM API health..."
            try {
                val cfg = APIConfiguration(
                    apiBaseUrl = cleanApi,
                    faceBaseUrl = cleanFace.ifEmpty { cleanApi },
                    bearerToken = cleanToken,
                )
                val client = ZaumAPIClient(cfg)
                val health = client.healthz()
                val console = client.fetchConsole()
                val resolvedFace = cleanFace.ifEmpty { console.faceUrl ?: DEFAULT_FACE_URL }

                prefs.edit()
                    .putString(KEY_API_URL, cleanApi)
                    .putString(KEY_FACE_URL, resolvedFace)
                    .putString(KEY_TOKEN, cleanToken)
                    .putBoolean(KEY_PAIRED, true)
                    .apply()

                _apiBaseUrl.value = cleanApi
                _faceBaseUrl.value = resolvedFace
                _bearerToken.value = cleanToken
                _isPaired.value = true
                _consoleSnapshot.value = console
                apiClient = ZaumAPIClient(
                    APIConfiguration(cleanApi, resolvedFace, cleanToken),
                )
                _statusMessage.value = "Connected (${health.status})."
                refreshSomaState()
            } catch (e: Exception) {
                _errorMessage.value = e.message ?: "Pairing failed"
            } finally {
                _isBusy.value = false
            }
        }
    }

    fun unpair() {
        voiceClient.disconnect()
        stopPlayback()
        prefs.edit().putBoolean(KEY_PAIRED, false).apply()
        _isPaired.value = false
        apiClient = null
        _statusMessage.value = "Disconnected."
    }

    private fun rebuildClient() {
        apiClient = ZaumAPIClient(
            APIConfiguration(
                apiBaseUrl = _apiBaseUrl.value,
                faceBaseUrl = _faceBaseUrl.value,
                bearerToken = _bearerToken.value,
            ),
        )
    }

    fun refreshConsole() {
        val client = apiClient ?: return
        scope.launch {
            _isBusy.value = true
            _errorMessage.value = null
            try {
                _consoleSnapshot.value = client.fetchConsole()
            } catch (e: Exception) {
                _errorMessage.value = e.message ?: "Failed to load console"
            } finally {
                _isBusy.value = false
            }
        }
    }

    fun decideAction(requestId: String, decision: ActionDecision, grantStanding: Boolean) {
        val client = apiClient ?: return
        scope.launch {
            _isBusy.value = true
            _errorMessage.value = null
            try {
                client.decideAction(
                    requestId = requestId,
                    decision = decision,
                    grantStanding = grantStanding,
                    reason = "Android owner console decision",
                )
                _statusMessage.value = "Action $requestId -> ${decision.wireValue}"
                _consoleSnapshot.value = client.fetchConsole()
            } catch (e: Exception) {
                _errorMessage.value = e.message ?: "Decision failed"
            } finally {
                _isBusy.value = false
            }
        }
    }

    fun setOutsideSleepState(being: String, state: OutsideSleepState) {
        val client = apiClient ?: return
        scope.launch {
            _isBusy.value = true
            _errorMessage.value = null
            try {
                client.setOutsideState(
                    being = being,
                    state = state,
                    reason = "Android owner console toggle",
                )
                _statusMessage.value = "$being -> ${state.wireValue}"
                _consoleSnapshot.value = client.fetchConsole()
            } catch (e: Exception) {
                _errorMessage.value = e.message ?: "State update failed"
            } finally {
                _isBusy.value = false
            }
        }
    }

    fun recordSomaObservation() {
        val queue = somaQueue
        if (queue == null) {
            _errorMessage.value = "Soma signer not initialized."
            return
        }
        val sample = sensorCollector.sample(foregroundActive = true)
        _latestSensorSample.value = sample
        runCatching {
            val signed = queue.appendObservation(
                phoneState = sample.phoneState,
                couplingState = sample.couplingState,
                personState = sample.personState,
                worldState = sample.worldState,
            )
            _chainState.value = queue.snapshot()
            _statusMessage.value = "Signed seq #${_chainState.value.lastSeq} (${signed.observationHash.take(12)}...)"
            _errorMessage.value = null
        }.onFailure { err ->
            _errorMessage.value = err.message ?: "Failed to sign observation"
        }
    }

    fun syncSomaObservations() {
        val client = apiClient ?: return
        val queue = somaQueue ?: return
        val batch = queue.pendingBatch()
        if (batch == null) {
            _statusMessage.value = "No pending soma observations to sync."
            return
        }
        scope.launch {
            _isBusy.value = true
            _errorMessage.value = null
            try {
                val resp = client.ingestSomaBatch(batch)
                queue.acknowledgeSynced(batch.observations.size)
                _chainState.value = queue.snapshot()
                _statusMessage.value = "Synced ${resp.accepted} accepted, ${resp.replayed} replayed."
                _somaLatest.value = client.fetchSomaState(deviceId = _deviceId.value)
            } catch (e: Exception) {
                _errorMessage.value = e.message ?: "Soma sync failed"
            } finally {
                _isBusy.value = false
            }
        }
    }

    fun refreshSomaState() {
        val client = apiClient ?: return
        scope.launch {
            runCatching {
                _somaLatest.value = client.fetchSomaState(deviceId = _deviceId.value)
            }
        }
    }

    fun connectVoice() {
        voiceClient.connect(_faceBaseUrl.value)
    }

    fun disconnectVoice() {
        stopPlayback()
        voiceClient.disconnect()
    }

    fun interruptVoice() {
        stopPlayback()
        voiceClient.interrupt()
    }

    fun close() {
        sensorCollector.stop()
        voiceClient.disconnect()
        stopPlayback()
        tts?.shutdown()
        scope.cancel()
    }

    companion object {
        private const val DEFAULT_API_URL = "http://10.0.2.2:8000"
        private const val DEFAULT_FACE_URL = "http://10.0.2.2:8090"
        private const val KEY_API_URL = "api_base_url"
        private const val KEY_FACE_URL = "face_base_url"
        private const val KEY_TOKEN = "bearer_token"
        private const val KEY_DEVICE_ID = "device_id"
        private const val KEY_PAIRED = "paired"
    }
}
