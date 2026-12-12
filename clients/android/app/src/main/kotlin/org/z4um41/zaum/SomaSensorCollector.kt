package org.z4um41.zaum

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.BatteryManager
import java.time.Instant
import kotlin.math.abs
import kotlin.math.sqrt
import org.z4um41.zaum.core.CouplingMode
import org.z4um41.zaum.core.CouplingState
import org.z4um41.zaum.core.PersonState
import org.z4um41.zaum.core.PersonStatus
import org.z4um41.zaum.core.PhoneState
import org.z4um41.zaum.core.WorldState
import org.z4um41.zaum.core.ZaumDateFormatter

data class SomaSensorSnapshot(
    val phoneState: PhoneState,
    val couplingState: CouplingState,
    val personState: PersonState,
    val worldState: WorldState,
)

/**
 * Collects Android hardware sensor readings (accelerometer, barometer, ambient temperature,
 * relative humidity, ambient light) and battery state, explicitly separating Phone,
 * Phone-to-Person Coupling, Person, and World states.
 */
class SomaSensorCollector(
    private val context: Context,
) : SensorEventListener {
    private val sensorManager = context.getSystemService(Context.SENSOR_SERVICE) as? SensorManager

    @Volatile private var accelDelta: Double = 0.0
    @Volatile private var pressureHpa: Double? = null
    @Volatile private var ambientTempC: Double? = null
    @Volatile private var humidityPct: Double? = null
    @Volatile private var lightLux: Double? = null
    @Volatile private var unobservedSinceIso: String? = null
    private var started = false

    fun start() {
        if (started || sensorManager == null) return
        started = true
        val sensorTypes = listOf(
            Sensor.TYPE_ACCELEROMETER,
            Sensor.TYPE_PRESSURE,
            Sensor.TYPE_AMBIENT_TEMPERATURE,
            Sensor.TYPE_RELATIVE_HUMIDITY,
            Sensor.TYPE_LIGHT,
        )
        for (type in sensorTypes) {
            val sensor = sensorManager.getDefaultSensor(type) ?: continue
            sensorManager.registerListener(this, sensor, SensorManager.SENSOR_DELAY_NORMAL)
        }
    }

    fun stop() {
        if (!started) return
        started = false
        sensorManager?.unregisterListener(this)
    }

    override fun onSensorChanged(event: SensorEvent) {
        when (event.sensor.type) {
            Sensor.TYPE_ACCELEROMETER -> {
                if (event.values.size >= 3) {
                    val x = event.values[0].toDouble()
                    val y = event.values[1].toDouble()
                    val z = event.values[2].toDouble()
                    val mag = sqrt(x * x + y * y + z * z)
                    accelDelta = abs(mag - SensorManager.GRAVITY_EARTH.toDouble())
                }
            }
            Sensor.TYPE_PRESSURE -> {
                val hpa = event.values.firstOrNull()?.toDouble()
                if (hpa != null && hpa > 0.0 && hpa.isFinite()) {
                    pressureHpa = hpa
                }
            }
            Sensor.TYPE_AMBIENT_TEMPERATURE -> {
                val temp = event.values.firstOrNull()?.toDouble()
                if (temp != null && temp.isFinite()) {
                    ambientTempC = temp
                }
            }
            Sensor.TYPE_RELATIVE_HUMIDITY -> {
                val hum = event.values.firstOrNull()?.toDouble()
                if (hum != null && hum in 0.0..100.0) {
                    humidityPct = hum
                }
            }
            Sensor.TYPE_LIGHT -> {
                val lux = event.values.firstOrNull()?.toDouble()
                if (lux != null && lux >= 0.0 && lux.isFinite()) {
                    lightLux = lux
                }
            }
        }
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {
        // No-op
    }

    fun sample(foregroundActive: Boolean = true, now: Instant = Instant.now()): SomaSensorSnapshot {
        val batteryIntent = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val status = batteryIntent?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val charging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
            status == BatteryManager.BATTERY_STATUS_FULL
        val level = batteryIntent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = batteryIntent?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
        val batteryPct = if (level >= 0 && scale > 0) {
            ((level * 100.0) / scale).coerceIn(0.0, 100.0)
        } else {
            null
        }

        val motion = when {
            accelDelta > 1.8 -> "walking"
            accelDelta > 0.35 -> "handling"
            else -> "stationary"
        }

        val signals = mutableListOf<String>()
        if (foregroundActive) signals.add("foreground_ui")
        if (charging) signals.add("charging")
        signals.add("motion:$motion")

        val coupling: CouplingState
        val person: PersonState

        when {
            charging && motion == "stationary" -> {
                val since = unobservedSinceIso ?: ZaumDateFormatter.isoUtcString(now).also {
                    unobservedSinceIso = it
                }
                coupling = CouplingState(
                    mode = CouplingMode.CHARGING_DESK,
                    pAttached = 0.15,
                    signals = signals,
                )
                person = PersonState(
                    status = PersonStatus.UNOBSERVED,
                    activity = null,
                    locationConfidence = 0.25,
                    unobservedSince = since,
                )
            }
            foregroundActive -> {
                unobservedSinceIso = null
                coupling = CouplingState(
                    mode = CouplingMode.IN_HAND,
                    pAttached = 0.90,
                    distanceM = 0.35,
                    signals = signals,
                )
                person = PersonState(
                    status = PersonStatus.OBSERVED,
                    activity = if (motion == "stationary") "active_screen" else motion,
                    locationConfidence = 0.85,
                )
            }
            motion == "walking" -> {
                unobservedSinceIso = null
                coupling = CouplingState(
                    mode = CouplingMode.ON_BODY,
                    pAttached = 0.82,
                    distanceM = 0.1,
                    signals = signals,
                )
                person = PersonState(
                    status = PersonStatus.INFERRED,
                    activity = "walking",
                    locationConfidence = 0.72,
                )
            }
            else -> {
                val since = unobservedSinceIso ?: ZaumDateFormatter.isoUtcString(now).also {
                    unobservedSinceIso = it
                }
                coupling = CouplingState(
                    mode = CouplingMode.NEARBY_STATIONARY,
                    pAttached = 0.40,
                    signals = signals,
                )
                person = PersonState(
                    status = PersonStatus.UNOBSERVED,
                    activity = null,
                    locationConfidence = 0.35,
                    unobservedSince = since,
                )
            }
        }

        val phone = PhoneState(
            motion = motion,
            charging = charging,
            batteryPct = batteryPct,
            thermalBiasC = 0.0,
        )
        val world = WorldState(
            pressureHpa = pressureHpa,
            tempC = ambientTempC,
            humidityPct = humidityPct,
            lux = lightLux,
        )
        return SomaSensorSnapshot(
            phoneState = phone,
            couplingState = coupling,
            personState = person,
            worldState = world,
        )
    }
}
