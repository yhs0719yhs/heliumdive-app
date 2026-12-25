import Foundation

/// Serializes device steps, runs independent `Safety.review`, enforces Dynamic Island confirmation
/// with TOCTOU target re-verification, and handles `done` shortcut turns.
public final class Engine: @unchecked Sendable {
    public static let stoppedMsg = "The user has stopped this request. Do nothing more and finish without a comment."
    public static let finishedMsg = "The request is complete and the user was told. Finish without a comment."
    private static let ambiguousApps: Set<String> = ["카메라", "사진", "메일", "camera", "photos", "mail"]
    private static let openRegex = try! NSRegularExpression(
        pattern: "^\\s*(.{1,30}?)\\s*(앱|어플)?\\s*(좀\\s*)?(열어|켜|실행해|띄워|실행)\\s*(줘|주세요|봐|줄래)?\\s*[.!?~]*\\s*$"
    )

    private let ictrl: ICtrlClient
    public var onConfirm: ((String, Step) async -> Bool)?
    public var onSendScreen: ((String, Data) async -> Void)?
    public var onFinish: ((String) async -> Bool)?
    public var onStep: ((Step) -> Void)?

    private let lock = NSLock()
    private var _active = false
    private var finished = false
    private var run = 0
    private var holds: Set<String> = []
    private var actGate = AsyncGate()

    public init(ictrl: ICtrlClient) {
        self.ictrl = ictrl
    }

    public var active: Bool {
        lock.lock()
        defer { lock.unlock() }
        return _active
    }

    /// From here on steps are carried out, until `stop()`.
    public func begin() {
        lock.lock()
        _active = true
        finished = false
        run += 1
        lock.unlock()
    }

    private var currentRun: Int {
        lock.lock()
        defer { lock.unlock() }
        return run
    }

    /// Whether the request with this number is still the one to work on. A step that is left over from
    /// a stopped request must not come alive in the next one.
    private func alive(_ number: Int) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return _active && run == number
    }

    public func stop() {
        lock.lock()
        _active = false
        lock.unlock()
    }

    public func stopped() async {
        await actGate.waitAndRelease()
    }

    public func hold(_ on: Bool, who: String) {
        lock.lock()
        if on { holds.insert(who) } else { holds.remove(who) }
        lock.unlock()
    }

    public func capture() async throws -> Data {
        try await ictrl.captureScreenshot()
    }

    public func look() async -> String {
        let run = currentRun
        await actGate.acquire()
        let result: String
        if !alive(run) {
            result = Self.stoppedMsg
        } else if isFinished {
            result = Self.finishedMsg
        } else {
            result = await answer("Here is the screen.", run)
        }
        await actGate.release()
        return result
    }

    public func act(_ steps: [Step], done: String) async -> String {
        let run = currentRun
        await actGate.acquire()
        let result = await runAct(steps, done: done, run)
        await actGate.release()
        return result
    }

    private func runAct(_ steps: [Step], done: String, _ run: Int) async -> String {
        if !alive(run) { return Self.stoppedMsg }
        if isFinished { return Self.finishedMsg }

        var note = "All steps were done."
        var complete = false
        var asked = false
        var opened = false
        var reacted = false
        var still = true

        for (idx, step) in steps.enumerated() {
            let number = idx + 1
            do {
                if opened && step.x != nil {
                    throw SafetyBlocked.reason("the app has opened, but its screen was not shown yet.")
                }
                let result = try await performOne(step, run)
                asked = result.asked || asked
                reacted = result.changed || reacted
                still = result.still
                if step.action == "open_app" { opened = true }
                complete = (number == steps.count)
                continue
            } catch let blocked as SafetyBlocked {
                note = "Step \(number) was refused: \(blocked.localizedDescription)"
            } catch EngineError.interrupted {
                note = "Step \(number) was interrupted."
            } catch EngineError.declined {
                note = "Step \(number) was declined by the user. Do not try it again in any way. Finish, or ask what they want instead."
            } catch {
                note = "Step \(number) failed: \(error.localizedDescription)"
            }
            break
        }

        if !alive(run) { return Self.stoppedMsg }
        if complete && !(reacted || opened) {
            note = "All steps were done, but nothing on the screen has changed."
        }
        if complete && !done.isEmpty && (reacted || opened) && still && !asked && alive(run) && !isHeld {
            if await onFinish?(done) == true {
                markFinished()
                return Self.finishedMsg
            }
        }
        return await answer(note, run)
    }

    private func answer(_ note: String, _ run: Int) async -> String {
        do {
            let image = try await capture()
            if !alive(run) { return Self.stoppedMsg }
            await onSendScreen?("[screen] \(note)", image)
            return "\(note) The new screenshot is in the newest [screen] message."
        } catch {
            return "\(note) Screenshot failed: \(error.localizedDescription)"
        }
    }

    private func performOne(_ step: Step, _ run: Int) async throws -> (asked: Bool, changed: Bool, still: Bool) {
        try await goOn(run)

        if step.action == "type", step.x != nil, step.y != nil {
            let tapRes = try await performOne(step.with(action: "tap", enter: false, risky: false), run)
            let typeRes = try await performOne(step.with(x: .some(nil), y: .some(nil)), run)
            return (tapRes.asked || typeRes.asked, tapRes.changed || typeRes.changed, typeRes.still)
        }
        if step.action == "type" && step.enter {
            let typeRes = try await performOne(step.with(enter: false, risky: false), run)
            let enterRes = try await performOne(Step(action: "key", text: "enter", risky: step.risky, why: step.why), run)
            return (typeRes.asked || enterRes.asked, typeRes.changed || enterRes.changed, enterRes.still)
        }

        onStep?(step)
        if step.action == "wait" {
            let ticks = Int(step.seconds * 10)
            for _ in 0..<ticks {
                try await goOn(run)
                try await Task.sleep(nanoseconds: 100_000_000)
            }
            return (false, true, true)
        }

        let target = step.action == "open_app" ? Target() : await inspect(step)
        try await goOn(run) // the lookup can take a moment

        let reason = try Safety.review(step: step, target: target)
        if let reason {
            let allowed = await onConfirm?(reason, step) ?? false
            if !alive(run) { throw EngineError.interrupted }
            if !allowed { throw EngineError.declined }
            if step.action != "open_app" {
                try await returnTo(target, for: step, run)
            }
        }

        try await goOn(run)
        let reply = try await dispatch(step)
        ictrl.didPerform(step)
        let settle = reply["settle"] as? [String: Any]
        let changed = (settle?["screen_changed"] as? Bool) ?? true
        let still = (settle?["stable"] as? Bool) ?? true
        return (reason != nil, changed, still)
    }

    private func inspect(_ step: Step) async -> Target {
        if let x = step.x, let y = step.y {
            return await ictrl.inspectPoint(x: x, y: y)
        }
        return await ictrl.inspectFocused()
    }

    /// After the user has allowed a step: it must still hit what they were asked about.
    private func returnTo(_ target: Target, for step: Step, _ run: Int) async throws {
        try await Task.sleep(nanoseconds: 500_000_000) // the question in the Dynamic Island is closing
        var now = await inspect(step)
        if now.own && !target.own && !target.app.isEmpty && target.app != "com.apple.springboard" {
            // The question was answered in HeliumDive's window, which now covers the app.
            if !alive(run) { throw EngineError.interrupted }
            _ = try await ictrl.call("activate_app", params: ["bundle_id": target.app])
            now = await inspect(step)
        }
        if now != target {
            throw SafetyBlocked.reason("the screen changed while the user was deciding, nothing was done")
        }
    }

    private func dispatch(_ step: Step) async throws -> [String: Any] {
        switch step.action {
        case "tap":
            let pt = ictrl.toPoints(x: step.x!, y: step.y!)
            return try await ictrl.call("tap", params: ["x": pt.x, "y": pt.y])
        case "long_press":
            let pt = ictrl.toPoints(x: step.x!, y: step.y!)
            return try await ictrl.call("long_press", params: ["x": pt.x, "y": pt.y, "duration": 0.7])
        case "swipe":
            let p1 = ictrl.toPoints(x: step.x!, y: step.y!)
            let p2 = ictrl.toPoints(x: step.x2!, y: step.y2!)
            return try await ictrl.call("drag", params: [
                "points": [["x": p1.x, "y": p1.y], ["x": p2.x, "y": p2.y]],
                "duration": 0.4,
            ])
        case "scroll":
            let sideways = ["left", "right"].contains(step.direction)
            if !sideways && step.x == 500 && step.y == 500 {
                return try await ictrl.call("page", params: ["direction": step.direction])
            }
            // The finger goes the other way. This also reaches a list that fills only a part of the screen.
            let place = ictrl.toPoints(x: step.x ?? 500, y: step.y ?? 500)
            let size = ictrl.pageSizePoints()
            let finger = ["up": "down", "down": "up", "left": "right", "right": "left"][step.direction] ?? "up"
            let half = (sideways ? size.width : size.height) * 0.2
            var start = place
            switch finger {
            case "up": start.y = min(place.y + half, size.height - 40)
            case "down": start.y = max(place.y - half, 60)
            case "left": start.x = min(place.x + half, size.width - 25)
            default: start.x = max(place.x - half, 25)
            }
            return try await ictrl.call("swipe", params: [
                "x": start.x, "y": start.y, "direction": finger, "distance": half * 2,
            ])
        case "type":
            return try await ictrl.call("type", params: [
                "text": step.text,
                "clear": step.clear,
                "submit": step.enter,
            ])
        case "key":
            switch step.text {
            case "home": return try await ictrl.call("home")
            case "enter": return try await ictrl.call("type", params: ["text": "", "submit": true])
            case "back":
                let size = ictrl.pageSizePoints()
                return try await ictrl.call("swipe", params: ["x": 8, "y": size.height * 0.5, "direction": "right", "distance": size.width * 0.65])
            case "notifications":
                let size = ictrl.pageSizePoints()
                return try await ictrl.call("swipe", params: ["x": size.width * 0.5, "y": 8, "direction": "down", "distance": size.height * 0.6])
            case "recents":
                let size = ictrl.pageSizePoints()
                return try await ictrl.call("swipe", params: ["x": size.width * 0.5, "y": size.height - 8, "direction": "up", "distance": size.height * 0.35])
            default:
                throw StepError.invalid("unsupported key: \(step.text)")
            }
        case "open_app":
            return try await ictrl.open(step.text)
        default:
            throw StepError.invalid("unknown action: \(step.action)")
        }
    }

    private var isFinished: Bool {
        lock.lock()
        defer { lock.unlock() }
        return finished
    }

    private func markFinished() {
        lock.lock()
        finished = true
        lock.unlock()
    }

    private var isHeld: Bool {
        lock.lock()
        defer { lock.unlock() }
        return !holds.isEmpty
    }

    /// Waits while the user is speaking, and throws when the request has been stopped.
    private func goOn(_ run: Int) async throws {
        while isHeld && alive(run) {
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        if !alive(run) { throw EngineError.interrupted }
    }

    /// Shortcut to open an unambiguous app without spending a model turn.
    public static func appToOpen(_ request: String) -> String? {
        let range = NSRange(request.startIndex..., in: request)
        guard let match = openRegex.firstMatch(in: request, range: range),
              let r = Range(match.range(at: 1), in: request)
        else { return nil }
        let cleaned = String(request[r])
            .replacingOccurrences(of: "\\s*(앱|어플)?[을를]?$", with: "", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleaned.isEmpty, !ambiguousApps.contains(cleaned.lowercased()), !Safety.isRiskyName(cleaned) else {
            return nil
        }
        return cleaned
    }
}

private enum EngineError: Error {
    case interrupted
    case declined
}

private actor AsyncGate {
    private var locked = false
    private var waiters: [CheckedContinuation<Void, Never>] = []

    func acquire() async {
        if !locked {
            locked = true
            return
        }
        await withCheckedContinuation { waiters.append($0) }
    }

    func release() {
        if let next = waiters.first {
            waiters.removeFirst()
            next.resume()
        } else {
            locked = false
        }
    }

    func waitAndRelease() async {
        await acquire()
        release()
    }
}
