import Foundation

public struct Target: Equatable, Sendable {
    public var name: String
    public var id: String
    public var app: String
    public var elementType: String
    public var button: Bool
    public var clickable: Bool
    public var toggle: Bool
    public var editable: Bool
    public var password: Bool
    public var dialog: String
    public var own: Bool
    public var known: Bool
    public var blockedBy: String
    /// Stands for the whole screen when it is not known what is at the place, so that a change is noticed.
    public var screen: String

    public init(
        name: String = "",
        id: String = "",
        app: String = "",
        elementType: String = "",
        button: Bool = false,
        clickable: Bool = false,
        toggle: Bool = false,
        editable: Bool = false,
        password: Bool = false,
        dialog: String = "",
        own: Bool = false,
        known: Bool = true,
        blockedBy: String = "",
        screen: String = ""
    ) {
        self.name = name
        self.id = id
        self.app = app
        self.elementType = elementType
        self.button = button
        self.clickable = clickable
        self.toggle = toggle
        self.editable = editable
        self.password = password
        self.dialog = dialog
        self.own = own
        self.known = known
        self.blockedBy = blockedBy
        self.screen = screen
    }
}

public enum SafetyBlocked: LocalizedError {
    case reason(String)
    public var errorDescription: String? {
        switch self {
        case .reason(let message): return message
        }
    }
}

/// Independent check of every step before iCTRL touches the screen.
/// Mirrors `heliumdive/safety.py` and `android/.../Safety.kt` without trusting the model's `risky` flag.
public enum Safety {
    private static let riskyPattern = try! NSRegularExpression(
        pattern:
            "보내기|전송|발송|답장|게시|등록|제출|발행|공유|업로드|삭제|제거|지우기|비우기|초기화|포맷|탈퇴|해지|차단|" +
            "결제|구매|구입|주문|송금|이체|충전|구독|동의|수락|승인|허용|설치|덮어쓰기|바꾸기|로그아웃|전화 ?걸기|통화|" +
            "휴지통으로|신청|예약|저장 ?안 ?함|저장하지 않|don.t save|place (your )?order|move to (the )?(trash|bin)|" +
            "\\b(send|submit|post|publish|share|upload|reply|delete|remove|erase|discard|reset|format|uninstall|install|" +
            "pay|buy|purchase|checkout|order now|subscribe|transfer|agree|accept|allow|approve|confirm|authorize|" +
            "overwrite|replace|sign out|log ?out|empty|call|block)\\b",
        options: [.caseInsensitive]
    )
    private static let harmlessPattern = try! NSRegularExpression(
        pattern: "(동의|허용|수락) ?안 ?함|(동의|허용|수락)하지 않|이름 바꾸기|설치된|통화 ?(기록|목록)|\\brename\\b",
        options: [.caseInsensitive]
    )
    private static let riskyIdPattern = try! NSRegularExpression(
        pattern: "(^|[_/.-])(btn_?)?(send|delete|remove|pay|buy|purchase|order|submit|post|publish|transfer|confirm|agree|allow|install|uninstall|call)(_|$|btn|button)",
        options: [.caseInsensitive]
    )
    private static let yesPattern = try! NSRegularExpression(
        pattern: "^(확인|예|네|계속|ok|yes|continue)$",
        options: [.caseInsensitive]
    )
    private static let messengersPattern = try! NSRegularExpression(
        pattern: "kakaotalk|iwilab\\.kakao|mobilemail|mobilesms|discord|telegram|telegra\\.Telegraph|slack|tinyspeck\\.chatlyio|" +
            "teams|line|whatsapp|signal|instagram|facebook|twitter|atebits\\.Tweetie2|linkedin|wechat|tencent\\.xin|" +
            "snapchat|toyopagroup\\.picaboo|threads|burbn\\.barcelona|outlook|gmail",
        options: [.caseInsensitive]
    )
    private static let settingsPattern = try! NSRegularExpression(
        pattern: "com\\.apple\\.Preferences|com\\.apple\\.AppStore|com\\.apple\\.springboard",
        options: [.caseInsensitive]
    )
    private static let searchPattern = try! NSRegularExpression(
        pattern: "검색|받는 ?사람|수신|참조|search|recipient|^(to|cc)\\b",
        options: [.caseInsensitive]
    )
    private static let terminalPattern = try! NSRegularExpression(
        pattern: "ish|termius|blink|a-shell|prompt",
        options: [.caseInsensitive]
    )

    private static func matches(_ regex: NSRegularExpression, _ text: String) -> Bool {
        let range = NSRange(text.startIndex..., in: text)
        return regex.firstMatch(in: text, range: range) != nil
    }

    private static func replace(_ regex: NSRegularExpression, _ text: String, with replacement: String) -> String {
        let range = NSRange(text.startIndex..., in: text)
        return regex.stringByReplacingMatches(in: text, range: range, withTemplate: replacement)
    }

    public static func isRiskyName(_ name: String) -> Bool {
        matches(riskyPattern, replace(harmlessPattern, name, with: ""))
    }

    private static func pressReason(_ target: Target) -> String? {
        let name = target.name.trimmingCharacters(in: .whitespacesAndNewlines)
        if (name.count <= 60 || target.button) && isRiskyName(name) {
            return "'\(name.prefix(40))' 버튼을 누릅니다"
        }
        if !target.id.isEmpty && matches(riskyIdPattern, target.id) {
            let label = name.isEmpty ? target.id : name
            return "'\(label.prefix(40))' 버튼을 누릅니다"
        }
        if matches(yesPattern, name) && isRiskyName(target.dialog) {
            return "'\(target.dialog.prefix(60))' 창에서 '\(name)'을 누릅니다"
        }
        if target.toggle && matches(settingsPattern, target.app) {
            return "'\(name.prefix(40))' 설정을 바꿉니다"
        }
        if name.isEmpty && target.clickable && !target.editable && matches(messengersPattern, target.app) {
            return "메신저에서 이름 없는 버튼을 누릅니다"
        }
        return nil
    }

    private static func enterReason(_ target: Target) -> String? {
        if matches(terminalPattern, target.app) {
            return "터미널에서 명령을 실행합니다"
        }
        if matches(messengersPattern, target.app) && !matches(searchPattern, "\(target.name) \(target.id)") {
            return "메시지가 전송될 수 있습니다"
        }
        return nil
    }

    /// Returns a confirmation reason (in Korean) when the user must approve, or `nil` if safe.
    /// Throws `SafetyBlocked` when the step must never execute.
    public static func review(step: Step, target: Target) throws -> String? {
        // These only leave the window. Without them a request that starts in HeliumDive could not go anywhere.
        let leaves = step.action == "key" && ["home", "recents", "notifications"].contains(step.text)
        if target.own && !leaves {
            throw SafetyBlocked.reason(
                "HeliumDive's own window is in front and may not be operated. Open the app that is needed with open_app first."
            )
        }
        if target.blockedBy == "captcha" {
            throw SafetyBlocked.reason("CAPTCHA/anti-bot check detected. Ask the user to solve it.")
        }
        switch step.action {
        case "type":
            if target.password {
                throw SafetyBlocked.reason("This is a password field. The user has to fill it in themselves.")
            }
            if !target.known || !target.editable {
                throw SafetyBlocked.reason(
                    "It is not known whether a text field has the focus, or it could be a password field. Tap the field and retry."
                )
            }
            // iCTRL types with key presses, so a line break is the Return key.
            if step.text.unicodeScalars.contains(where: { $0 == "\n" || $0 == "\r" }), let reason = enterReason(target) {
                return reason
            }
        case "tap", "long_press":
            if !target.known {
                return "무엇을 누르는지 확인할 수 없습니다"
            }
            if let reason = pressReason(target) {
                return reason
            }
        case "key":
            if step.text == "enter" {
                if !target.known && target.app.isEmpty { return "어느 앱에서 Enter를 누르는지 확인할 수 없습니다" }
                if let reason = enterReason(target) { return reason }
            }
        default:
            break
        }
        if step.risky {
            let trimmed = step.why.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? "되돌리기 어려운 동작입니다" : String(trimmed.prefix(80))
        }
        return nil
    }
}
