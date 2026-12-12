package org.z4um41.zaum.core

import java.security.MessageDigest
import java.util.Locale
import kotlin.math.truncate
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.longOrNull

class CanonicalJSONException(message: String) : IllegalArgumentException(message)

/**
 * Deterministic canonical JSON serializer & SHA-256 helper matching Python
 * `witness.store.canonical_json` (`json.dumps(..., sort_keys=True, ensure_ascii=False, separators=(",", ":"))`)
 * and Swift `CanonicalJSON.swift`.
 */
object CanonicalJSON {
    private const val MAX_SAFE_INTEGER: Double = 9_007_199_254_740_991.0

    fun numberPrimitive(value: Double): JsonPrimitive {
        if (!value.isFinite()) {
            throw CanonicalJSONException("Cannot canonically serialize non-finite float $value")
        }
        if (value == 0.0) {
            return JsonPrimitive(0L)
        }
        if (truncate(value) == value && value >= -MAX_SAFE_INTEGER && value <= MAX_SAFE_INTEGER) {
            return JsonPrimitive(value.toLong())
        }
        return JsonPrimitive(value)
    }

    fun serialize(element: JsonElement): String {
        val sb = StringBuilder()
        writeElement(element, sb)
        return sb.toString()
    }

    fun serializeBytes(element: JsonElement): ByteArray =
        serialize(element).toByteArray(Charsets.UTF_8)

    fun sha256Hex(bytes: ByteArray): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(bytes)
        val out = StringBuilder(digest.size * 2)
        for (b in digest) {
            out.append(String.format(Locale.US, "%02x", b))
        }
        return out.toString()
    }

    fun sha256Hex(text: String): String = sha256Hex(text.toByteArray(Charsets.UTF_8))

    private fun writeElement(element: JsonElement, sb: StringBuilder) {
        when (element) {
            is JsonNull -> sb.append("null")
            is JsonPrimitive -> writePrimitive(element, sb)
            is JsonArray -> {
                sb.append('[')
                element.forEachIndexed { idx, item ->
                    if (idx > 0) sb.append(',')
                    writeElement(item, sb)
                }
                sb.append(']')
            }
            is JsonObject -> {
                sb.append('{')
                val sortedKeys = element.keys.sorted()
                sortedKeys.forEachIndexed { idx, key ->
                    if (idx > 0) sb.append(',')
                    writeEscapedString(key, sb)
                    sb.append(':')
                    writeElement(element[key] ?: JsonNull, sb)
                }
                sb.append('}')
            }
        }
    }

    private fun writePrimitive(primitive: JsonPrimitive, sb: StringBuilder) {
        if (primitive.isString) {
            writeEscapedString(primitive.content, sb)
            return
        }
        primitive.booleanOrNull?.let { b ->
            sb.append(if (b) "true" else "false")
            return
        }
        primitive.longOrNull?.let { l ->
            sb.append(l)
            return
        }
        primitive.doubleOrNull?.let { d ->
            if (!d.isFinite()) {
                throw CanonicalJSONException("Cannot canonically serialize non-finite float $d")
            }
            if (d == 0.0) {
                sb.append('0')
            } else if (truncate(d) == d && d >= -MAX_SAFE_INTEGER && d <= MAX_SAFE_INTEGER) {
                sb.append(d.toLong())
            } else {
                sb.append(d.toString())
            }
            return
        }
        sb.append(primitive.content)
    }

    private fun writeEscapedString(value: String, sb: StringBuilder) {
        sb.append('"')
        for (ch in value) {
            when (ch) {
                '"' -> sb.append("\\\"")
                '\\' -> sb.append("\\\\")
                '\b' -> sb.append("\\b")
                '\u000C' -> sb.append("\\f")
                '\n' -> sb.append("\\n")
                '\r' -> sb.append("\\r")
                '\t' -> sb.append("\\t")
                else -> {
                    val code = ch.code
                    if (code < 0x20) {
                        sb.append(String.format(Locale.US, "\\u%04x", code))
                    } else {
                        sb.append(ch)
                    }
                }
            }
        }
        sb.append('"')
    }
}
