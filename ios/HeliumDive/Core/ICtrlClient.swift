import CoreGraphics
import CryptoKit
import Foundation

/// Stored iCTRL v1 pairing record (matches `OpenMinis/iCTRL/Scripts/ictrl_rpc.py`).
public struct ICtrlRecord: Codable, Sendable {
    public let tok: String
    public let keyHex: String
    public let deviceId: String?
    public let host: String

    public init(tok: String, keyHex: String, deviceId: String?, host: String) {
        self.tok = tok
        self.keyHex = keyHex
        self.deviceId = deviceId
        self.host = host
    }
}

public enum ICtrlError: LocalizedError {
    case notPaired
    case unreachable(String)
    case macMismatch
    case rpc(Int, String)
    case badResponse(String)

    public var errorDescription: String? {
        switch self {
        case .notPaired: return "iCTRL과 페어링되어 있지 않습니다. 먼저 1단계에서 연결해 주세요."
        case .unreachable(let msg): return "iCTRL(8200 포트)에 연결할 수 없습니다. \(msg)"
        case .macMismatch: return "iCTRL 응답 서명이 맞지 않습니다. 통신이 변조되었을 수 있습니다."
        case .rpc(let code, let msg): return "iCTRL 오류 (\(code)): \(msg)"
        case .badResponse(let msg): return "iCTRL 응답 형식 오류: \(msg)"
        }
    }
}

/// Wire-compatible Swift client for `OpenMinis/iCTRL` protocol v1:
/// - `GET /whoami`
/// - `POST /pair` (X25519 key wrap)
/// - `POST /rpc` (HMAC-SHA256 PRF-CTR encrypted JSON-RPC 2.0 envelope)
public final class ICtrlClient: @unchecked Sendable {
    private static let labelMac = Data("ictrl-v1|mac".utf8)
    private static let labelEncReq = Data("ictrl-v1|enc-req".utf8)
    private static let labelEncResp = Data("ictrl-v1|enc-resp".utf8)
    private static let labelPair = Data("ictrl-pair".utf8)
    private static let labelWrap = Data("ictrl-wrap".utf8)

    private let keychain: KeychainStore
    private let account = "ictrl-record"
    private let session: URLSession
    private var nextId = 0
    private let lock = NSLock()
    private var lastScale: Double = 2.0
    private var lastPointWidth: Double = 393.0
    private var lastPointHeight: Double = 852.0
    private var seen: (app: String, node: ScreenNode)? // what the last inspected place was
    private var tapped: (app: String, node: ScreenNode)? // the same once it was tapped

    public var host: String {
        didSet { UserDefaults.standard.set(host, forKey: "ictrl_host") }
    }

    public init(keychain: KeychainStore, host: String? = nil) {
        self.keychain = keychain
        self.host = host ?? UserDefaults.standard.string(forKey: "ictrl_host") ?? "127.0.0.1:8200"
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 30
        config.connectionProxyDictionary = [:] // Never send loopback/LAN iCTRL calls through a proxy.
        self.session = URLSession(configuration: config)
    }

    public var record: ICtrlRecord? {
        guard let data = keychain.loadData(account: account) else { return nil }
        return try? JSONDecoder().decode(ICtrlRecord.self, from: data)
    }

    public var isPaired: Bool { record != nil }

    public func forgetPairing() {
        keychain.delete(account: account)
    }

    /// Checks whether the runner is reachable (`GET /whoami`).
    public func whoami() async throws -> [String: Any] {
        guard let url = URL(string: "http://\(host)/whoami") else {
            throw ICtrlError.unreachable("주소가 올바르지 않습니다.")
        }
        var req = URLRequest(url: url, timeoutInterval: 5)
        req.httpMethod = "GET"
        let (data, _) = try await session.data(for: req)
        return (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
    }

    /// X25519 LAN/localhost pairing (blocks until user taps Allow on the iCTRL prompt).
    /// Returns the 8-hex key fingerprint to verify against the on-device prompt.
    public func pair(clientName: String = "HeliumDive", onFingerprint: (String) -> Void = { _ in }) async throws -> ICtrlRecord {
        let info = try? await whoami()
        let deviceId = info?["device_id"] as? String

        let priv = Curve25519.KeyAgreement.PrivateKey()
        let pub = priv.publicKey.rawRepresentation
        let fp = Data(SHA256.hash(data: pub)).prefix(4).hexString
        onFingerprint(fp)

        let body: [String: Any] = [
            "client_name": clientName,
            "pub": pub.base64EncodedString(),
        ]
        let (status, json) = try await postJSON(path: "/pair", object: body, timeout: 90)
        guard status == 200,
              let devPubB64 = json["pub"] as? String,
              let devPubData = Data(base64Encoded: devPubB64),
              let tokenCtHex = json["token_ct"] as? String,
              let tokenCt = Data(hexString: tokenCtHex)
        else {
            throw ICtrlError.rpc(status, "페어링이 거절되었거나 실패했습니다: \(json)")
        }

        let devPub = try Curve25519.KeyAgreement.PublicKey(rawRepresentation: devPubData)
        let shared = try priv.sharedSecretFromKeyAgreement(with: devPub)
        let sharedBytes = shared.withUnsafeBytes { Data($0) }
        let kWrap = hmacSHA256(key: sharedBytes, data: Self.labelPair + pub + devPubData)
        let pad = hmacSHA256(key: kWrap, data: Self.labelWrap)
        let key = Data(zip(tokenCt, pad).map { $0 ^ $1 })
        let tok = Data(SHA256.hash(data: key)).prefix(4).hexString

        let rec = ICtrlRecord(tok: tok, keyHex: key.hexString, deviceId: deviceId, host: host)
        try keychain.saveData(try JSONEncoder().encode(rec), account: account)
        return rec
    }

    /// Sends one encrypted JSON-RPC 2.0 request to `POST /rpc`.
    public func call(_ method: String, params: [String: Any] = [:], timeout: TimeInterval = 35) async throws -> [String: Any] {
        guard let rec = record,
              let key = Data(hexString: rec.keyHex),
              let tokBytes = Data(hexString: rec.tok),
              tokBytes.count == 4
        else {
            throw ICtrlError.notPaired
        }

        let rpcId: Int = {
            lock.lock()
            defer { lock.unlock() }
            nextId += 1
            return nextId
        }()

        let payload: [String: Any] = [
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
            "id": rpcId,
        ]
        let body = try JSONSerialization.data(withJSONObject: payload)
        var nonce = Data(count: 16)
        _ = nonce.withUnsafeMutableBytes { SecRandomCopyBytes(kSecRandomDefault, 16, $0.baseAddress!) }
        let ts = UInt64(Date().timeIntervalSince1970)
        var tsBE = ts.bigEndian
        let tsBytes = Data(bytes: &tsBE, count: 8)

        let kEnc = hmacSHA256(key: key, data: Self.labelEncReq + nonce)
        let kMac = hmacSHA256(key: key, data: Self.labelMac + nonce)
        let ct = prfCtrXor(key: kEnc, nonce: nonce, data: body)
        let signed = Data("v1".utf8) + tokBytes + tsBytes + nonce + ct
        let tag = hmacSHA256(key: kMac, data: signed)

        let envelope: [String: Any] = [
            "v": 1,
            "tok": rec.tok,
            "ts": ts,
            "nonce": nonce.hexString,
            "ct": ct.base64EncodedString(),
            "tag": tag.hexString,
        ]

        let (status, resp) = try await postJSON(path: "/rpc", object: envelope, timeout: timeout)
        if status == 401 {
            throw ICtrlError.notPaired
        }
        guard status == 200,
              let respCtB64 = resp["ct"] as? String,
              let respCt = Data(base64Encoded: respCtB64),
              let respTagHex = resp["tag"] as? String,
              let respTag = Data(hexString: respTagHex)
        else {
            let errMsg = (resp["error"] as? [String: Any])?["message"] as? String ?? "\(resp)"
            throw ICtrlError.rpc(status, errMsg)
        }

        let expected = hmacSHA256(key: kMac, data: Data("resp".utf8) + nonce + respCt)
        guard constantTimeEqual(expected, respTag) else {
            throw ICtrlError.macMismatch
        }

        let kEncResp = hmacSHA256(key: key, data: Self.labelEncResp + nonce)
        let plain = prfCtrXor(key: kEncResp, nonce: nonce, data: respCt)
        guard let decoded = try JSONSerialization.jsonObject(with: plain) as? [String: Any] else {
            throw ICtrlError.badResponse("JSON 객체가 아닙니다.")
        }
        if let err = decoded["error"] as? [String: Any] {
            let code = (err["code"] as? Int) ?? -1
            let msg = (err["message"] as? String) ?? "unknown error"
            throw ICtrlError.rpc(code, msg)
        }
        return (decoded["result"] as? [String: Any]) ?? decoded
    }

    // -- high-level screen helpers --

    public func captureScreenshot(quality: Double = 0.65, scale: Double = 2.0) async throws -> Data {
        let res = try await call("screenshot", params: ["format": "jpeg", "quality": quality, "scale": scale])
        guard let b64 = res["data"] as? String, let jpeg = Data(base64Encoded: b64) else {
            throw ICtrlError.badResponse("스크린샷 데이터가 비어 있습니다.")
        }
        updateScreenMetrics(from: res)
        return jpeg
    }

    private func updateScreenMetrics(from res: [String: Any]) {
        lock.lock()
        if let sc = (res["scale"] as? NSNumber)?.doubleValue, sc > 0 { lastScale = sc }
        if let pw = (res["point_width"] as? NSNumber)?.doubleValue, pw > 0 { lastPointWidth = pw }
        if let ph = (res["point_height"] as? NSNumber)?.doubleValue, ph > 0 { lastPointHeight = ph }
        lock.unlock()
    }

    /// Converts normalized model coordinates (0-999) to iOS point coordinates using the latest screenshot metadata.
    public func toPoints(x: Int, y: Int) -> (x: Double, y: Double) {
        lock.lock()
        let w = lastPointWidth
        let h = lastPointHeight
        lock.unlock()
        let px = (Double(x) + 0.5) / 1000.0 * w
        let py = (Double(y) + 0.5) / 1000.0 * h
        return (px, py)
    }

    public func pageSizePoints() -> (width: Double, height: Double) {
        lock.lock()
        defer { lock.unlock() }
        return (lastPointWidth, lastPointHeight)
    }

    private struct Screen {
        let app: String
        let blockedBy: String
        let keyboard: Bool
        /// Nothing is missing from the tree, as far as iCTRL says.
        let whole: Bool
        let tree: ScreenTree?
        let mark: String
    }

    private func readScreen() async throws -> Screen {
        var params: [String: Any] = ["visible_only": true, "max_children": 100]
        var source = try await call("page_source", params: params, timeout: 15)
        if (source["system_alert"] as? Bool) == true {
            // The alert belongs to the system and lies over the app, whose tree does not show it.
            params["bundle_id"] = "com.apple.springboard"
            source = try await call("page_source", params: params, timeout: 15)
        } else if (source["tree_growth"] as? Bool) == true {
            // A shortened reading of a long list. Asking for more elements gives the real tree.
            params["max_children"] = 500
            source = try await call("page_source", params: params, timeout: 20)
        }
        func flag(_ name: String) -> Bool { (source[name] as? Bool) ?? false }
        let app = (source["bundle_id"] as? String) ?? ""
        let text = (source["source"] as? String) ?? ""
        let warning = (source["warning"] as? String) ?? ""
        let usable = !text.isEmpty && !flag("ax_unresponsive") && !flag("tree_growth") && !flag("truncated")
            && !flag("overlay_suspected")
            && !warning.contains("Could not determine the foreground app")
        let count = (source["total_returned"] as? NSNumber)?.intValue ?? -1
        let tree = usable ? ScreenTree(source: text, count: count) : nil
        let emptyPage = tree?.nodes.indices.contains { index in
            tree!.nodes[index].type == "WebView"
                && !(index + 1 < tree!.nodes.count && tree!.nodes[index + 1].depth > tree!.nodes[index].depth)
        } ?? false
        return Screen(
            app: app,
            blockedBy: (source["blocked_by"] as? String) ?? "",
            keyboard: ((source["keyboard"] as? [String: Any])?["visible"] as? Bool) ?? false,
            whole: warning.isEmpty && !emptyPage,
            tree: tree,
            mark: String(text.hashValue)
        )
    }

    private func complete(_ target: Target?, _ screen: Screen) -> Target {
        var result = target ?? Target(app: screen.app, known: false, screen: screen.mark)
        result.own = screen.app == (Bundle.main.bundleIdentifier ?? "app.heliumdive")
        result.blockedBy = screen.blockedBy
        return result
    }

    /// What a tap at this place (0-999) would press.
    public func inspectPoint(x: Int, y: Int) async -> Target {
        let place = toPoints(x: x, y: y)
        remember(nil)
        guard let screen = try? await readScreen() else { return Target(known: false) }
        let hit = screen.tree?.target(at: CGPoint(x: place.x, y: place.y), app: screen.app)
        if let hit { remember((screen.app, hit.node)) }
        return complete(hit?.target, screen)
    }

    /// The field that text would go to. `editable` is false when there is none.
    public func inspectFocused() async -> Target {
        guard let screen = try? await readScreen() else { return Target(known: false) }
        guard let tree = screen.tree else { return complete(nil, screen) }
        guard screen.keyboard else { return complete(Target(app: screen.app), screen) }
        let last: ScreenNode? = {
            lock.lock()
            defer { lock.unlock() }
            return tapped?.app == screen.app ? tapped?.node : nil
        }()
        return complete(tree.focused(app: screen.app, lastTap: last, wholePage: screen.whole), screen)
    }

    private func remember(_ hit: (app: String, node: ScreenNode)?) {
        lock.lock()
        seen = hit
        lock.unlock()
    }

    /// Has to be told about every step that was carried out, to know where the focus can be.
    public func didPerform(_ step: Step) {
        lock.lock()
        defer { lock.unlock() }
        switch step.action {
        case "tap": tapped = seen
        case "type": if step.enter || step.text.unicodeScalars.contains(where: { $0 == "\n" || $0 == "\r" }) { tapped = nil }
        case "scroll", "wait": break
        default: tapped = nil
        }
        seen = nil
    }

    /// Opens an app by its name or bundle ID, or a web address.
    public func open(_ name: String) async throws -> [String: Any] {
        let wanted = name.trimmingCharacters(in: .whitespacesAndNewlines)
        let lower = wanted.lowercased()
        if lower.hasPrefix("https://") || lower.hasPrefix("http://") {
            return try await call("open_url", params: ["url": wanted])
        }
        if lower.hasPrefix("www.") {
            return try await call("open_url", params: ["url": "https://\(wanted)"])
        }
        var others: [AppNames.Found] = []
        var found = AppNames.certain(wanted)
        if found == nil {
            for country in [nil, "kr"] as [String?] {
                var params: [String: Any] = ["text": wanted]
                if let country { params["country"] = country }
                let apps = AppNames.read((try? await call("resolve_app", params: params)) ?? [:])
                for app in apps where !others.contains(where: { $0.bundle == app.bundle }) { others.append(app) }
                found = AppNames.pick(wanted, from: apps, exact: false)
                if found != nil { break }
            }
        }
        guard let bundle = found else {
            let list = others.prefix(8).map { "\($0.name.prefix(60)) = \($0.bundle)" }.joined(separator: "; ")
            throw StepError.invalid(
                list.isEmpty
                    ? "No app is called '\(wanted)'. Try its name in another language."
                    : "It is not clear which app '\(wanted)' is. If one of these is meant, use open_app with its bundle ID: \(list)"
            )
        }
        return try await call("launch_app", params: ["bundle_id": bundle])
    }

    /// The bundle ID when there is no doubt about it, for opening an app without asking the model.
    public func certainApp(_ name: String) async -> String? {
        if let bundle = AppNames.certain(name) { return bundle }
        guard let answer = try? await call("resolve_app", params: ["text": name], timeout: 5) else { return nil }
        return AppNames.pick(name, from: AppNames.read(answer), exact: true)
    }

    // -- crypto & HTTP primitives --

    private func postJSON(path: String, object: [String: Any], timeout: TimeInterval) async throws -> (Int, [String: Any]) {
        guard let url = URL(string: "http://\(host)\(path)") else {
            throw ICtrlError.unreachable("잘못된 주소: \(host)")
        }
        var req = URLRequest(url: url, timeoutInterval: timeout)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: object)
        do {
            let (data, response) = try await session.data(for: req)
            let code = (response as? HTTPURLResponse)?.statusCode ?? 0
            let json = (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
            return (code, json)
        } catch {
            throw ICtrlError.unreachable(error.localizedDescription)
        }
    }

    public static func hmacSHA256(key: Data, data: Data) -> Data {
        let symKey = SymmetricKey(data: key)
        return Data(HMAC<SHA256>.authenticationCode(for: data, using: symKey))
    }

    /// Exact port of `ictrl_rpc.py:_keystream_xor` (`HMAC(key, nonce || be32(counter))`).
    public static func prfCtrXor(key: Data, nonce: Data, data: Data) -> Data {
        if data.isEmpty { return Data() }
        let symKey = SymmetricKey(data: key)
        var out = Data(capacity: data.count)
        var counter: UInt32 = 0
        while out.count < data.count {
            var cBE = counter.bigEndian
            var blockInput = nonce
            blockInput.append(Data(bytes: &cBE, count: 4))
            let mac = HMAC<SHA256>.authenticationCode(for: blockInput, using: symKey)
            let remaining = data.count - out.count
            let start = out.count
            mac.withUnsafeBytes { keyBytes in
                for i in 0..<min(32, remaining) {
                    out.append(data[data.startIndex + start + i] ^ keyBytes[i])
                }
            }
            counter &+= 1
        }
        return out
    }

    private func hmacSHA256(key: Data, data: Data) -> Data {
        Self.hmacSHA256(key: key, data: data)
    }

    private func prfCtrXor(key: Data, nonce: Data, data: Data) -> Data {
        Self.prfCtrXor(key: key, nonce: nonce, data: data)
    }
}

func constantTimeEqual(_ a: Data, _ b: Data) -> Bool {
    guard a.count == b.count else { return false }
    var diff: UInt8 = 0
    for i in 0..<a.count {
        diff |= a[a.startIndex + i] ^ b[b.startIndex + i]
    }
    return diff == 0
}

extension Data {
    var hexString: String {
        map { String(format: "%02x", $0) }.joined()
    }

    init?(hexString: String) {
        let chars = Array(hexString)
        guard chars.count % 2 == 0 else { return nil }
        var bytes = Data(capacity: chars.count / 2)
        var i = 0
        while i < chars.count {
            guard let byte = UInt8(String(chars[i...i + 1]), radix: 16) else { return nil }
            bytes.append(byte)
            i += 2
        }
        self = bytes
    }
}
