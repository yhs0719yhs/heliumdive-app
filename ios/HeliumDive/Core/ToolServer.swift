import Foundation
import Network

/// Minimal localhost HTTP/1.1 MCP server on `127.0.0.1` so `agy` inside `ish-arm64`
/// can invoke `act` and `screenshot`. Protected by a random 256-bit Bearer token.
public final class ToolServer: @unchecked Sendable {
    public static let mcpName = "phone"
    private static let bodyLimit = 4 * 1024 * 1024

    public let token: String
    public private(set) var url: String = ""

    private let onAct: ([Step], String) async -> String
    private let onLook: () async -> String
    private let queue = DispatchQueue(label: "app.heliumdive.toolserver")
    private var listener: NWListener?

    public init(
        onAct: @escaping ([Step], String) async -> String,
        onLook: @escaping () async -> String
    ) {
        var bytes = Data(count: 32)
        _ = bytes.withUnsafeMutableBytes { SecRandomCopyBytes(kSecRandomDefault, 32, $0.baseAddress!) }
        self.token = bytes.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
        self.onAct = onAct
        self.onLook = onLook
    }

    public func start() async throws {
        let params = NWParameters.tcp
        params.requiredLocalEndpoint = NWEndpoint.hostPort(host: "127.0.0.1", port: .any)
        let listener = try NWListener(using: params)
        self.listener = listener

        try await withCheckedThrowingContinuation { (cont: CheckedContinuation<Void, Error>) in
            let once = OnceFlag()
            listener.stateUpdateHandler = { [weak self] state in
                switch state {
                case .ready:
                    guard once.claim() else { return }
                    if let port = listener.port?.rawValue {
                        self?.url = "http://127.0.0.1:\(port)/mcp"
                    }
                    cont.resume()
                case .failed(let error):
                    guard once.claim() else { return }
                    cont.resume(throwing: error)
                default:
                    break
                }
            }
            listener.newConnectionHandler = { [weak self] conn in
                self?.handleConnection(conn)
            }
            listener.start(queue: queue)
        }
    }

    private final class OnceFlag: @unchecked Sendable {
        private let lock = NSLock()
        private var claimed = false
        func claim() -> Bool {
            lock.lock()
            defer { lock.unlock() }
            guard !claimed else { return false }
            claimed = true
            return true
        }
    }

    /// iOS can take the port away while the app is paused.
    public var isRunning: Bool {
        listener?.state == .ready
    }

    public func stop() {
        listener?.cancel()
        listener = nil
    }

    private func handleConnection(_ conn: NWConnection) {
        conn.start(queue: queue)
        readRequest(conn, buffer: Data())
    }

    private func readRequest(_ conn: NWConnection, buffer: Data) {
        conn.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] chunk, _, isComplete, error in
            guard let self else { conn.cancel(); return }
            if let error { _ = error; conn.cancel(); return }
            var data = buffer
            if let chunk { data.append(chunk) }
            if data.count > Self.bodyLimit + 16_384 {
                self.sendReply(conn, status: 413, json: nil, close: true)
                return
            }
            guard let headerRange = data.range(of: Data("\r\n\r\n".utf8)) else {
                if isComplete { conn.cancel(); return }
                self.readRequest(conn, buffer: data)
                return
            }
            let headData = data.subdata(in: 0..<headerRange.lowerBound)
            guard let headString = String(data: headData, encoding: .utf8) else {
                self.sendReply(conn, status: 400, json: nil, close: true)
                return
            }
            let lines = headString.components(separatedBy: "\r\n")
            guard let reqLine = lines.first?.split(separator: " "), reqLine.count >= 2 else {
                self.sendReply(conn, status: 400, json: nil, close: true)
                return
            }
            let method = String(reqLine[0])
            let path = String(reqLine[1]).components(separatedBy: "?").first ?? ""
            var headers: [String: String] = [:]
            for line in lines.dropFirst() {
                guard let colon = line.firstIndex(of: ":") else { continue }
                let k = line[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
                let v = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
                headers[k] = v
            }
            let contentLength = Int(headers["content-length"] ?? "0") ?? 0
            guard contentLength >= 0, contentLength <= Self.bodyLimit else {
                self.sendReply(conn, status: 413, json: nil, close: true)
                return
            }
            let bodyStart = headerRange.upperBound
            if data.count < bodyStart + contentLength {
                if isComplete { conn.cancel(); return }
                self.readRequest(conn, buffer: data)
                return
            }
            let authSent = Data((headers["authorization"] ?? "").utf8)
            let authExpected = Data("Bearer \(self.token)".utf8)
            guard constantTimeEqual(authSent, authExpected) else {
                self.sendReply(conn, status: 401, json: nil, close: true)
                return
            }
            if path != "/mcp" {
                self.sendReply(conn, status: 404, json: nil, close: true)
                return
            }
            if method == "DELETE" {
                self.sendReply(conn, status: 200, json: nil, close: true)
                return
            }
            guard method == "POST" else {
                self.sendReply(conn, status: 405, json: nil, close: true)
                return
            }
            let body = data.subdata(in: bodyStart..<(bodyStart + contentLength))
            guard let msg = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any] else {
                self.sendReply(conn, status: 400, json: nil, close: true)
                return
            }
            Task {
                let answer = await self.dispatch(msg)
                self.sendReply(conn, status: answer == nil ? 202 : 200, json: answer, close: true)
            }
        }
    }

    private func dispatch(_ message: [String: Any]) async -> [String: Any]? {
        guard let id = message["id"] else { return nil }
        let params = (message["params"] as? [String: Any]) ?? [:]
        func ok(_ result: [String: Any]) -> [String: Any] {
            ["jsonrpc": "2.0", "id": id, "result": result]
        }
        switch (message["method"] as? String) ?? "" {
        case "initialize":
            return ok([
                "protocolVersion": (params["protocolVersion"] as? String) ?? "2025-06-18",
                "capabilities": ["tools": [String: Any]()],
                "serverInfo": ["name": Self.mcpName, "version": "0.1.0"],
            ])
        case "ping":
            return ok([:])
        case "tools/list":
            return ok(["tools": Self.tools])
        case "tools/call":
            let name = params["name"] as? String
            let args = (params["arguments"] as? [String: Any]) ?? [:]
            do {
                let text: String
                switch name {
                case "screenshot":
                    text = await onLook()
                case "act":
                    let rawSteps = (args["steps"] as? [[String: Any]]) ?? []
                    guard !rawSteps.isEmpty else {
                        throw StepError.invalid("steps must not be empty")
                    }
                    let steps = try rawSteps.map { try Step.from($0) }
                    let done = ((args["done"] as? String) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    text = await onAct(steps, done)
                default:
                    throw StepError.invalid("There is no tool \(name ?? "nil")")
                }
                return ok(["content": [["type": "text", "text": text]], "isError": false])
            } catch {
                return ok(["content": [["type": "text", "text": error.localizedDescription]], "isError": true])
            }
        default:
            return ["jsonrpc": "2.0", "id": id, "error": ["code": -32601, "message": "Method not found"]]
        }
    }

    private func sendReply(_ conn: NWConnection, status: Int, json: [String: Any]?, close: Bool) {
        let body = json.flatMap { try? JSONSerialization.data(withJSONObject: $0) } ?? Data()
        let header = "HTTP/1.1 \(status) OK\r\nContent-Type: application/json\r\nContent-Length: \(body.count)\r\nConnection: close\r\n\r\n"
        var packet = Data(header.utf8)
        packet.append(body)
        conn.send(content: packet, completion: .contentProcessed { _ in
            if close { conn.cancel() }
        })
    }

    private static let tools: [[String: Any]] = [
        [
            "name": "screenshot",
            "description": "Look at the iPhone screen again without doing anything.",
            "inputSchema": ["type": "object", "properties": [String: Any]()],
        ],
        [
            "name": "act",
            "description": "Do steps on the iPhone in order. A new screenshot follows. With `done` the request ends after these steps, and the user is told this sentence.",
            "inputSchema": [
                "type": "object",
                "required": ["steps"],
                "properties": [
                    "steps": ["type": "array", "items": Step.schema],
                    "done": ["type": "string"],
                ],
            ],
        ],
    ]
}
