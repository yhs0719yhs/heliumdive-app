import Foundation

public struct Step: Equatable, Sendable {
    public let action: String
    public let x: Int?
    public let y: Int?
    public let x2: Int?
    public let y2: Int?
    public let text: String
    public let clear: Bool
    public let enter: Bool
    public let direction: String
    public let seconds: Double
    public let risky: Bool
    public let why: String

    public static let actions = ["tap", "long_press", "swipe", "scroll", "type", "key", "open_app", "wait"]
    public static let keys = ["back", "home", "recents", "notifications", "enter"]
    public static let directions = ["up", "down", "left", "right"]

    public init(
        action: String,
        x: Int? = nil,
        y: Int? = nil,
        x2: Int? = nil,
        y2: Int? = nil,
        text: String = "",
        clear: Bool = false,
        enter: Bool = false,
        direction: String = "down",
        seconds: Double = 1.0,
        risky: Bool = false,
        why: String = ""
    ) {
        self.action = action
        self.x = x
        self.y = y
        self.x2 = x2
        self.y2 = y2
        self.text = text
        self.clear = clear
        self.enter = enter
        self.direction = direction
        self.seconds = seconds
        self.risky = risky
        self.why = why
    }

    public func with(
        action: String? = nil,
        x: Int?? = nil,
        y: Int?? = nil,
        enter: Bool? = nil,
        risky: Bool? = nil
    ) -> Step {
        Step(
            action: action ?? self.action,
            x: x ?? self.x,
            y: y ?? self.y,
            x2: x2,
            y2: y2,
            text: text,
            clear: clear,
            enter: enter ?? self.enter,
            direction: direction,
            seconds: seconds,
            risky: risky ?? self.risky,
            why: why
        )
    }

    /// Expanded JSON Schema (no `$ref`, because `agy` does not resolve `$ref` for tool parameters).
    public static let schema: [String: Any] = {
        func coord(_ desc: String) -> [String: Any] {
            ["type": "integer", "minimum": 0, "maximum": 999, "description": desc]
        }
        return [
            "type": "object",
            "required": ["action"],
            "properties": [
                "action": ["type": "string", "enum": actions],
                "x": coord("Target, or swipe start. scroll: the middle if left out"),
                "y": coord("Target, or swipe start"),
                "x2": coord("Swipe end"),
                "y2": coord("Swipe end"),
                "text": [
                    "type": "string",
                    "description": "Text for type; app name or URL for open_app; for key one of: \(keys.joined(separator: ", "))",
                ],
                "clear": ["type": "boolean", "description": "type: replace the field's current content"],
                "enter": ["type": "boolean", "description": "type: press Return/Search afterwards"],
                "direction": ["type": "string", "enum": directions, "description": "scroll: which part of the content to see"],
                "seconds": ["type": "number", "minimum": 0, "maximum": 10, "description": "wait"],
                "risky": ["type": "boolean", "description": "Sends, deletes, pays, agrees, calls or cannot be undone"],
                "why": ["type": "string", "description": "A few words on the purpose, in the user's language"],
            ],
        ]
    }()

    public static func from(_ json: [String: Any]) throws -> Step {
        func intVal(_ key: String) throws -> Int? {
            guard let raw = json[key] else { return nil }
            let n: Double
            if let d = raw as? Double { n = d }
            else if let i = raw as? Int { n = Double(i) }
            else if let num = raw as? NSNumber { n = num.doubleValue }
            else { return nil }
            guard n >= 0, n <= 999 else {
                throw StepError.invalid("\(key) must be 0-999")
            }
            return Int(n)
        }
        let action = (json["action"] as? String) ?? ""
        guard actions.contains(action) else {
            throw StepError.invalid("action must be one of \(actions.joined(separator: ", "))")
        }
        let middle: Int? = action == "scroll" ? 500 : nil
        let x = (try intVal("x")) ?? middle
        let y = (try intVal("y")) ?? middle
        let x2 = try intVal("x2")
        let y2 = try intVal("y2")
        let text = (json["text"] as? String) ?? ""
        let clear = (json["clear"] as? Bool) ?? false
        let enter = (json["enter"] as? Bool) ?? false
        let direction = (json["direction"] as? String) ?? "down"
        let rawSec = (json["seconds"] as? Double) ?? (json["seconds"] as? NSNumber)?.doubleValue ?? 1.0
        let seconds = max(0.0, min(10.0, rawSec))
        let risky = (json["risky"] as? Bool) ?? false
        let why = (json["why"] as? String) ?? ""

        let placed = x != nil && y != nil
        if ["tap", "long_press", "swipe"].contains(action) && !placed {
            throw StepError.invalid("\(action) needs x and y")
        }
        if action == "swipe" && (x2 == nil || y2 == nil) {
            throw StepError.invalid("swipe needs x2 and y2")
        }
        if action == "scroll" && !directions.contains(direction) {
            throw StepError.invalid("direction must be one of \(directions.joined(separator: ", "))")
        }
        if action == "key" && !keys.contains(text) {
            throw StepError.invalid("key needs text, one of \(keys.joined(separator: ", "))")
        }
        if action == "open_app" && text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            throw StepError.invalid("open_app needs the app name or URL in text")
        }
        return Step(
            action: action, x: x, y: y, x2: x2, y2: y2,
            text: text, clear: clear, enter: enter,
            direction: direction, seconds: seconds, risky: risky, why: why
        )
    }
}

public enum StepError: LocalizedError {
    case invalid(String)
    public var errorDescription: String? {
        switch self {
        case .invalid(let msg): return msg
        }
    }
}
