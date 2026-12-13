package org.z4um41.zaum.core

import java.io.File
import java.security.KeyFactory
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.PublicKey
import java.security.Signature
import java.security.spec.PKCS8EncodedKeySpec
import java.security.spec.X509EncodedKeySpec
import java.time.Instant
import java.util.Base64
import kotlinx.serialization.Serializable

interface DeviceKeyStore {
    fun loadOrCreateKeyPair(): KeyPair
}

class InMemoryDeviceKeyStore(
    initialKeyPair: KeyPair? = null,
) : DeviceKeyStore {
    private var keyPair: KeyPair? = initialKeyPair

    @Synchronized
    override fun loadOrCreateKeyPair(): KeyPair {
        val existing = keyPair
        if (existing != null) return existing
        val created = generateEd25519KeyPair()
        keyPair = created
        return created
    }
}

/**
 * File-backed PKCS#8 + X.509 SPKI Ed25519 key store for app-private storage.
 */
class FileDeviceKeyStore(
    private val directory: File,
    private val keyName: String = "device-ed25519",
) : DeviceKeyStore {
    @Synchronized
    override fun loadOrCreateKeyPair(): KeyPair {
        val privFile = File(directory, "$keyName.pk8")
        val pubFile = File(directory, "$keyName.spki")
        if (privFile.isFile && pubFile.isFile) {
            val kf = KeyFactory.getInstance("Ed25519")
            val priv = kf.generatePrivate(PKCS8EncodedKeySpec(privFile.readBytes()))
            val pub = kf.generatePublic(X509EncodedKeySpec(pubFile.readBytes()))
            return KeyPair(pub, priv)
        }
        directory.mkdirs()
        val created = generateEd25519KeyPair()
        privFile.writeBytes(created.private.encoded)
        pubFile.writeBytes(created.public.encoded)
        return created
    }
}

fun generateEd25519KeyPair(): KeyPair {
    val kpg = KeyPairGenerator.getInstance("Ed25519")
    return kpg.generateKeyPair()
}

object Ed25519PEM {
    /**
     * Encode an Ed25519 X.509 SubjectPublicKeyInfo public key into standard PEM format.
     */
    fun encodePublicKey(publicKey: PublicKey): String {
        val der = publicKey.encoded
        val b64 = Base64.getEncoder().encodeToString(der)
        val lines = b64.chunked(64)
        return buildString {
            append("-----BEGIN PUBLIC KEY-----\n")
            lines.forEach { line ->
                append(line)
                append('\n')
            }
            append("-----END PUBLIC KEY-----\n")
        }
    }
}

class SomaSigner(
    private val keyPair: KeyPair,
) {
    constructor(keyStore: DeviceKeyStore = InMemoryDeviceKeyStore()) : this(keyStore.loadOrCreateKeyPair())

    val publicKeyPem: String = Ed25519PEM.encodePublicKey(keyPair.public)

    fun signObservation(window: SomaObservationWindow): SignedSomaObservation {
        val obsJson = window.toJsonElement()
        val canonBytes = CanonicalJSON.serializeBytes(obsJson)
        val obsHash = CanonicalJSON.sha256Hex(canonBytes)
        val signer = Signature.getInstance("Ed25519")
        signer.initSign(keyPair.private)
        signer.update(canonBytes)
        val signatureBytes = signer.sign()
        return SignedSomaObservation(
            devicePubkeyPem = publicKeyPem,
            observation = obsJson,
            observationHash = obsHash,
            deviceSignatureB64 = Base64.getEncoder().encodeToString(signatureBytes),
        )
    }

    fun verifyLocal(signed: SignedSomaObservation): Boolean {
        val canonBytes = CanonicalJSON.serializeBytes(signed.observation)
        if (CanonicalJSON.sha256Hex(canonBytes) != signed.observationHash) {
            return false
        }
        val sigBytes = Base64.getDecoder().decode(signed.deviceSignatureB64)
        val verifier = Signature.getInstance("Ed25519")
        verifier.initVerify(keyPair.public)
        verifier.update(canonBytes)
        return verifier.verify(sigBytes)
    }
}

@Serializable
data class SomaChainState(
    val lastSeq: Int = 0,
    val lastHash: String? = null,
    val pending: List<SignedSomaObservation> = emptyList(),
)

/**
 * Persistent offline chain & queue ensuring monotonic `seq` and `prev_device_hash`
 * continuity across app restarts.
 */
class SomaObservationQueue(
    private val deviceId: String,
    private val signer: SomaSigner,
    private val file: File? = null,
) {
    private var state: SomaChainState = if (file != null && file.isFile) {
        ZaumJson.decodeFromString(SomaChainState.serializer(), file.readText(Charsets.UTF_8))
    } else {
        SomaChainState()
    }

    @Synchronized
    fun snapshot(): SomaChainState = state

    @Synchronized
    fun appendObservation(
        recordedAt: Instant = Instant.now(),
        phoneState: PhoneState,
        couplingState: CouplingState,
        personState: PersonState,
        worldState: WorldState = WorldState(),
        radioState: RadioState? = null,
    ): SignedSomaObservation {
        val nextSeq = state.lastSeq + 1
        val window = SomaObservationWindow(
            deviceId = deviceId,
            seq = nextSeq,
            prevDeviceHash = state.lastHash,
            recordedAt = ZaumDateFormatter.isoUtcString(recordedAt),
            phoneState = phoneState,
            couplingState = couplingState,
            personState = personState,
            worldState = worldState,
            radioState = radioState,
        )
        val signed = signer.signObservation(window)
        state = state.copy(
            lastSeq = nextSeq,
            lastHash = signed.observationHash,
            pending = state.pending + signed,
        )
        persist()
        return signed
    }

    @Synchronized
    fun pendingBatch(maxCount: Int = 256): SomaIngestBatch? {
        if (state.pending.isEmpty()) return null
        return SomaIngestBatch(observations = state.pending.take(maxCount))
    }

    @Synchronized
    fun acknowledgeSynced(count: Int) {
        if (count <= 0) return
        val dropCount = minOf(count, state.pending.size)
        state = state.copy(pending = state.pending.drop(dropCount))
        persist()
    }

    private fun persist() {
        val target = file ?: return
        target.parentFile?.mkdirs()
        val encoded = ZaumJson.encodeToString(SomaChainState.serializer(), state)
        val tmp = File(target.parentFile, "${target.name}.tmp")
        tmp.writeText(encoded, Charsets.UTF_8)
        if (!tmp.renameTo(target)) {
            target.writeText(encoded, Charsets.UTF_8)
            tmp.delete()
        }
    }
}
