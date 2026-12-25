import ActivityKit
import AppIntents
import Foundation

/// Live Activity / Dynamic Island state shared between HeliumDive and HeliumDiveWidgets.
public struct DiveActivityAttributes: ActivityAttributes {
    public struct ContentState: Codable, Hashable {
        public enum Phase: String, Codable, Hashable {
            case idle
            case listening
            case working
            case confirming
            case done
            case stopped
            case error
        }

        public var phase: Phase
        public var statusText: String
        public var detailText: String
        public var voiceOn: Bool
        public var confirmId: String?

        public init(
            phase: Phase,
            statusText: String,
            detailText: String = "",
            voiceOn: Bool = false,
            confirmId: String? = nil
        ) {
            self.phase = phase
            self.statusText = statusText
            self.detailText = detailText
            self.voiceOn = voiceOn
            self.confirmId = confirmId
        }
    }

    public var sessionName: String

    public init(sessionName: String = "HeliumDive") {
        self.sessionName = sessionName
    }
}

/// Shared App Group IPC between Dynamic Island AppIntents and the main app process.
public enum DiveIPC {
    public static let appGroup = "group.app.heliumdive"
    public static let darwinActionPosted = "app.heliumdive.dynamicIslandAction"
    private static let keyAction = "pending_action"
    private static let keyConfirmId = "pending_confirm_id"
    private static let keyTimestamp = "pending_action_ts"

    public enum Action: String {
        case stop
        case confirmAllow = "confirm_allow"
        case confirmDeny = "confirm_deny"
    }

    public static func post(_ action: Action, confirmId: String? = nil) {
        let defaults = UserDefaults(suiteName: appGroup) ?? .standard
        defaults.set(action.rawValue, forKey: keyAction)
        defaults.set(confirmId, forKey: keyConfirmId)
        defaults.set(Date().timeIntervalSince1970, forKey: keyTimestamp)
        defaults.synchronize()

        let center = CFNotificationCenterGetDarwinNotifyCenter()
        CFNotificationCenterPostNotification(
            center,
            CFNotificationName(darwinActionPosted as CFString),
            nil,
            nil,
            true
        )
    }

    public static func consume() -> (action: Action, confirmId: String?)? {
        let defaults = UserDefaults(suiteName: appGroup) ?? .standard
        guard let raw = defaults.string(forKey: keyAction),
              let action = Action(rawValue: raw)
        else { return nil }
        let confirmId = defaults.string(forKey: keyConfirmId)
        let ts = defaults.double(forKey: keyTimestamp)
        defaults.removeObject(forKey: keyAction)
        defaults.removeObject(forKey: keyConfirmId)
        defaults.removeObject(forKey: keyTimestamp)
        guard Date().timeIntervalSince1970 - ts < 60 else { return nil }
        return (action, confirmId)
    }
}

/// Interactive Dynamic Island buttons (iOS 17+ LiveActivityIntent).
public struct StopDiveIntent: LiveActivityIntent {
    public static var title: LocalizedStringResource = "작업 멈추기"
    public static var openAppWhenRun: Bool = false

    public init() {}

    public func perform() async throws -> some IntentResult {
        DiveIPC.post(.stop)
        return .result()
    }
}

public struct ConfirmActionIntent: LiveActivityIntent {
    public static var title: LocalizedStringResource = "동작 확인 응답"
    public static var openAppWhenRun: Bool = false

    @Parameter(title: "허용 여부")
    public var allow: Bool

    @Parameter(title: "확인 ID")
    public var confirmId: String

    public init() {
        self.allow = false
        self.confirmId = ""
    }

    public init(allow: Bool, confirmId: String) {
        self.allow = allow
        self.confirmId = confirmId
    }

    public func perform() async throws -> some IntentResult {
        DiveIPC.post(allow ? .confirmAllow : .confirmDeny, confirmId: confirmId)
        return .result()
    }
}
