import Foundation
import Observation
#if canImport(CoreMotion) && os(iOS)
import CoreMotion
#endif
#if canImport(UIKit) && os(iOS)
import UIKit
#endif

public struct SomaSnapshotDraft: Equatable, Sendable {
    public var phoneState: PhoneState
    public var couplingState: CouplingState
    public var personState: PersonState
    public var worldState: WorldState
    public var radioState: RadioState

    public init(
        phoneState: PhoneState,
        couplingState: CouplingState,
        personState: PersonState,
        worldState: WorldState,
        radioState: RadioState = RadioState()
    ) {
        self.phoneState = phoneState
        self.couplingState = couplingState
        self.personState = personState
        self.worldState = worldState
        self.radioState = radioState
    }
}

/// Models phone state vs. phone<->person coupling vs. person state vs. world instruments without inventing certainty.
@MainActor
@Observable
public final class SomaSensorCollector {
    public private(set) var motionLabel: String = "unknown"
    public private(set) var batteryPct: Double?
    public private(set) var isCharging: Bool = false
    public private(set) var thermalBiasC: Double = 0.0
    public private(set) var pressureHpa: Double?
    public private(set) var relativeAltitudeM: Double?
    public private(set) var isMonitoring: Bool = false
    public private(set) var lastStationarySince: Date?

#if canImport(CoreMotion) && os(iOS)
    private let activityManager = CMMotionActivityManager()
    private let altimeter = CMAltimeter()
#endif

    public init() {}

    public func startMonitoring() {
        guard !isMonitoring else { return }
        isMonitoring = true
        refreshDeviceStatus()

#if canImport(CoreMotion) && os(iOS)
        if CMMotionActivityManager.isActivityAvailable() {
            activityManager.startActivityUpdates(to: .main) { [weak self] activity in
                guard let self, let activity else { return }
                if activity.walking {
                    self.motionLabel = "walking"
                    self.lastStationarySince = nil
                } else if activity.running {
                    self.motionLabel = "running"
                    self.lastStationarySince = nil
                } else if activity.cycling {
                    self.motionLabel = "cycling"
                    self.lastStationarySince = nil
                } else if activity.automotive {
                    self.motionLabel = "automotive"
                    self.lastStationarySince = nil
                } else if activity.stationary {
                    self.motionLabel = "stationary"
                    if self.lastStationarySince == nil {
                        self.lastStationarySince = Date()
                    }
                } else {
                    self.motionLabel = "unknown"
                }
            }
        }
        if CMAltimeter.isRelativeAltitudeAvailable() {
            altimeter.startRelativeAltitudeUpdates(to: .main) { [weak self] data, _ in
                guard let self, let data else { return }
                // CoreMotion reports kPa -> convert to hPa (1 kPa = 10 hPa).
                self.pressureHpa = data.pressure.doubleValue * 10.0
                self.relativeAltitudeM = data.relativeAltitude.doubleValue
            }
        }
#endif
    }

    public func stopMonitoring() {
        guard isMonitoring else { return }
        isMonitoring = false
#if canImport(CoreMotion) && os(iOS)
        activityManager.stopActivityUpdates()
        altimeter.stopRelativeAltitudeUpdates()
#endif
    }

    public func refreshDeviceStatus() {
#if canImport(UIKit) && os(iOS)
        UIDevice.current.isBatteryMonitoringEnabled = true
        let level = UIDevice.current.batteryLevel
        batteryPct = level >= 0 ? Double(level * 100.0) : nil
        let bState = UIDevice.current.batteryState
        isCharging = (bState == .charging || bState == .full)
#endif
        switch ProcessInfo.processInfo.thermalState {
        case .nominal: thermalBiasC = 0.0
        case .fair: thermalBiasC = 1.5
        case .serious: thermalBiasC = 4.0
        case .critical: thermalBiasC = 7.0
        @unknown default: thermalBiasC = 0.0
        }
    }

    public func captureDraft(inForeground: Bool = true, now: Date = Date()) -> SomaSnapshotDraft {
        refreshDeviceStatus()

        let phone = PhoneState(
            altitudeM: relativeAltitudeM,
            motion: motionLabel,
            charging: isCharging,
            batteryPct: batteryPct,
            thermalBiasC: thermalBiasC
        )

        let coupling: CouplingState
        let person: PersonState

        if isCharging && motionLabel == "stationary" && !inForeground {
            let unobsSince = lastStationarySince ?? now
            coupling = CouplingState(
                mode: .chargingDesk,
                pAttached: 0.15,
                signals: ["charging", "stationary", "background"]
            )
            person = PersonState(
                status: .unobserved,
                activity: nil,
                locationConfidence: 0.25,
                unobservedSince: ZaumDateFormatter.isoUTCString(from: unobsSince)
            )
        } else if inForeground {
            coupling = CouplingState(
                mode: .inHand,
                pAttached: 0.92,
                distanceM: 0.35,
                signals: ["foreground_ui", "motion:\(motionLabel)"]
            )
            person = PersonState(
                status: .observed,
                activity: motionLabel == "unknown" ? "interacting" : motionLabel,
                locationConfidence: 0.85,
                unobservedSince: nil
            )
        } else if motionLabel == "walking" || motionLabel == "running" || motionLabel == "cycling" {
            coupling = CouplingState(
                mode: .onBody,
                pAttached: 0.88,
                distanceM: 0.1,
                signals: ["motion:\(motionLabel)"]
            )
            person = PersonState(
                status: .inferred,
                activity: motionLabel,
                locationConfidence: 0.75,
                unobservedSince: nil
            )
        } else {
            coupling = CouplingState(
                mode: .unknown,
                pAttached: 0.5,
                signals: ["motion:\(motionLabel)"]
            )
            person = PersonState(
                status: .unobserved,
                activity: nil,
                locationConfidence: 0.3,
                unobservedSince: ZaumDateFormatter.isoUTCString(from: lastStationarySince ?? now)
            )
        }

        let world = WorldState(pressureHpa: pressureHpa)
        // iOS withholds raw cell tower IDs, Wi-Fi scan lists, and GNSS constellation details;
        // record them explicitly as "unavailable" rather than omitting them.
        let radio = RadioState(
            cell: .unavailable,
            wifi: .unavailable,
            bluetooth: .unavailable,
            satellite: .unavailable
        )
        return SomaSnapshotDraft(
            phoneState: phone,
            couplingState: coupling,
            personState: person,
            worldState: world,
            radioState: radio
        )
    }
}
