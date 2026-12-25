import CryptoKit
import Foundation

/// Bidirectional process handle running inside the embedded Linux guest (`OpenMinis/ish-arm64`).
public protocol LinuxProcess: AnyObject, Sendable {
    var onStdoutLine: (@Sendable (String) -> Void)? { get set }
    var onStderrLine: (@Sendable (String) -> Void)? { get set }
    var onExit: (@Sendable (Int32) -> Void)? { get set }
    func writeStdin(_ data: Data) throws
    func closeStdin()
    func terminate()
}

/// Embedded ARM64 Alpine Linux runtime (implemented via `OpenMinis/ish-arm64` static libraries).
public protocol LinuxRuntime: AnyObject, Sendable {
    var isAvailable: Bool { get }
    var isBooted: Bool { get }
    func boot(rootfsURL: URL) async throws
    func bindMount(guestPath: String, hostPath: String) -> Int32
    func runCommand(_ shellCommand: String, env: [String: String], timeout: TimeInterval) async throws -> (exitCode: Int32, stdout: String, stderr: String)
    func spawn(executable: String, arguments: [String], cwd: String, env: [String: String]) async throws -> LinuxProcess
    func refreshDns()
}

public enum LinuxRuntimeError: LocalizedError {
    case notLinked
    case bootFailed(Int32)
    case spawnFailed(String)

    public var errorDescription: String? {
        switch self {
        case .notLinked:
            return "iSH-ARM64 가상 리눅스 런타임이 이 빌드에 링크되지 않았습니다. GitHub Actions(build-ios-ipa.yml)로 IPA를 빌드하세요."
        case .bootFailed(let code):
            return "가상 리눅스 부팅 실패 (코드 \(code))"
        case .spawnFailed(let msg):
            return "리눅스 명령 실행 실패: \(msg)"
        }
    }
}

/// Production runtime adapter backed by `OpenMinis/ish-arm64` when compiled with `-DISH_ARM64_LINKED`.
/// Notice: `ISHShellExecutor` in upstream OpenMinis closes stdin after `stdinData`, so the macOS
/// build script links a thin Objective-C bridge (`ISHPipeSession`) exposing persistent stdin/stdout pipes.
public final class IshRuntime: LinuxRuntime, @unchecked Sendable {
    public static let shared = IshRuntime()
    public private(set) var isBooted = false
    private let lock = NSLock()

    private init() {}

    public var isAvailable: Bool {
        #if ISH_ARM64_LINKED
        return true
        #else
        return false
        #endif
    }

    public func boot(rootfsURL: URL) async throws {
        #if ISH_ARM64_LINKED
        try await withCheckedThrowingContinuation { (cont: CheckedContinuation<Void, Error>) in
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                guard let self else { return }
                self.lock.lock()
                if self.isBooted {
                    self.lock.unlock()
                    cont.resume()
                    return
                }
                let code = ISHKernel.shared.boot(withRootPath: rootfsURL.path)
                if code == 0 {
                    self.isBooted = true
                    self.lock.unlock()
                    cont.resume()
                } else {
                    self.lock.unlock()
                    cont.resume(throwing: LinuxRuntimeError.bootFailed(code))
                }
            }
        }
        #else
        throw LinuxRuntimeError.notLinked
        #endif
    }

    public func bindMount(guestPath: String, hostPath: String) -> Int32 {
        #if ISH_ARM64_LINKED
        return ISHKernel.shared.bindMountPath(guestPath, toHostPath: hostPath)
        #else
        return -1
        #endif
    }

    public func runCommand(_ shellCommand: String, env: [String: String] = [:], timeout: TimeInterval = 60) async throws -> (exitCode: Int32, stdout: String, stderr: String) {
        #if ISH_ARM64_LINKED
        let normalized = shellCommand.hasSuffix("\n") ? shellCommand : shellCommand + "\n"
        return try await withCheckedThrowingContinuation { cont in
            let stateLock = NSLock()
            var resumed = false
            let finish: (Int32, String, String) -> Void = { code, out, err in
                stateLock.lock()
                defer { stateLock.unlock() }
                guard !resumed else { return }
                resumed = true
                cont.resume(returning: (code, out, err))
            }
            let pid = ISHShellExecutor.executeExecutable(
                "/bin/sh",
                arguments: ["-c", normalized],
                environment: env,
                lineCallback: nil
            ) { result in
                finish(result.exitCode, result.output, result.errorOutput)
            }
            if pid < 0 {
                finish(pid, "", "Failed to spawn /bin/sh (\(pid))")
                return
            }
            if timeout > 0 {
                DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + timeout) {
                    stateLock.lock()
                    let alreadyDone = resumed
                    stateLock.unlock()
                    if !alreadyDone {
                        ISHShellExecutor.killProcessGroup(pid)
                        ISHShellExecutor.finalizeTimedOutPid(pid)
                        finish(-1, "", "Command timed out after \(Int(timeout))s")
                    }
                }
            }
        }
        #else
        throw LinuxRuntimeError.notLinked
        #endif
    }

    public func spawn(executable: String, arguments: [String], cwd: String, env: [String: String]) async throws -> LinuxProcess {
        #if ISH_ARM64_LINKED
        return try IshLivePipeProcess(executable: executable, arguments: arguments, cwd: cwd, env: env)
        #else
        throw LinuxRuntimeError.notLinked
        #endif
    }

    public func refreshDns() {
        #if ISH_ARM64_LINKED
        ISHKernel.shared.refreshDns()
        #endif
    }
}

#if ISH_ARM64_LINKED
/// Wraps the persistent bidirectional pipe bridge linked by `scripts/build_ipa.sh`.
private final class IshLivePipeProcess: LinuxProcess, @unchecked Sendable {
    private let lock = NSLock()
    private var stdoutAction: (@Sendable (String) -> Void)?
    private var stderrAction: (@Sendable (String) -> Void)?
    private var exitAction: (@Sendable (Int32) -> Void)?
    // What came before somebody listened. The process runs from the first moment, and may already have ended.
    private var earlyStdout: [String] = []
    private var earlyStderr: [String] = []
    private var exitCode: Int32?
    private let session: ISHPipeSession

    var onStdoutLine: (@Sendable (String) -> Void)? {
        get { locked { stdoutAction } }
        set {
            let early: [String] = locked {
                stdoutAction = newValue
                defer { earlyStdout = [] }
                return earlyStdout
            }
            for line in early { newValue?(line) }
        }
    }

    var onStderrLine: (@Sendable (String) -> Void)? {
        get { locked { stderrAction } }
        set {
            let early: [String] = locked {
                stderrAction = newValue
                defer { earlyStderr = [] }
                return earlyStderr
            }
            for line in early { newValue?(line) }
        }
    }

    var onExit: (@Sendable (Int32) -> Void)? {
        get { locked { exitAction } }
        set {
            let code: Int32? = locked {
                exitAction = newValue
                return exitCode
            }
            if let code { newValue?(code) }
        }
    }

    private func locked<T>(_ body: () -> T) -> T {
        lock.lock()
        defer { lock.unlock() }
        return body()
    }

    init(executable: String, arguments: [String], cwd: String, env: [String: String]) throws {
        guard let session = ISHPipeSession(executable: executable, arguments: arguments, cwd: cwd, environment: env) else {
            throw LinuxRuntimeError.spawnFailed("ISHPipeSession init failed for \(executable)")
        }
        self.session = session
        session.stdoutLineHandler = { [weak self] line in
            guard let self else { return }
            let action = self.locked { () -> (@Sendable (String) -> Void)? in
                if self.stdoutAction == nil { self.earlyStdout.append(line) }
                return self.stdoutAction
            }
            action?(line)
        }
        session.stderrLineHandler = { [weak self] line in
            guard let self else { return }
            let action = self.locked { () -> (@Sendable (String) -> Void)? in
                if self.stderrAction == nil { self.earlyStderr.append(line) }
                return self.stderrAction
            }
            action?(line)
        }
        session.exitHandler = { [weak self] code in
            guard let self else { return }
            let action = self.locked { () -> (@Sendable (Int32) -> Void)? in
                self.exitCode = code
                return self.exitAction
            }
            action?(code)
        }
        let ok = session.start()
        if !ok {
            throw LinuxRuntimeError.spawnFailed("Could not start \(executable)")
        }
    }

    func writeStdin(_ data: Data) throws {
        if !session.writeStdin(data) {
            throw LinuxRuntimeError.spawnFailed("stdin pipe closed")
        }
    }

    func closeStdin() {
        session.closeStdin()
    }

    func terminate() {
        session.terminate()
    }
}
#endif

/// Manages Google's official Antigravity CLI (`linux_arm64_musl`) inside the embedded Alpine ARM64 guest.
/// Downloads from Google's public manifest, verifies SHA-512 before unpacking, and keeps sign-in inside `agy`.
public final class AgyInstaller: @unchecked Sendable {
    public static let manifestURL = URL(string: "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_arm64_musl.json")!
    public static let allowedURLPrefix = "https://storage.googleapis.com/antigravity-public/"

    public struct Manifest: Decodable {
        public let version: String
        public let url: String
        public let sha512: String
    }

    private let runtime: LinuxRuntime
    private let appSupport: URL
    private let guestHome: String = "/root/.heliumdive"
    private let guestWork: String = "/root/.heliumdive/work"
    private let guestBinary: String = "/root/.heliumdive/bin/agy"
    private let hostRootfsURL: URL
    private let hostWorkURL: URL
    private let hostVersionURL: URL
    private var cachedSignedIn: Bool?

    public init(runtime: LinuxRuntime = IshRuntime.shared) {
        self.runtime = runtime
        self.appSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
            .appendingPathComponent("HeliumDive", isDirectory: true)
        self.hostRootfsURL = appSupport.appendingPathComponent("rootfs", isDirectory: true)
        self.hostWorkURL = appSupport.appendingPathComponent("work", isDirectory: true)
        self.hostVersionURL = appSupport.appendingPathComponent("agy_version.txt")
        try? FileManager.default.createDirectory(at: hostWorkURL, withIntermediateDirectories: true)
    }

    public var workFolderHostURL: URL { hostWorkURL }
    public var workFolderGuestPath: String { guestWork }
    public var rootfsURL: URL { hostRootfsURL }
    public var version: String { (try? String(contentsOf: hostVersionURL, encoding: .utf8)) ?? "" }
    public var installed: Bool { FileManager.default.fileExists(atPath: hostVersionURL.path) }

    public var environment: [String: String] {
        [
            "HOME": guestHome,
            "TMPDIR": "/tmp",
            "PATH": "\(guestHome)/bin:/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "NO_COLOR": "1",
            "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
        ]
    }

    public func ensureBooted() async throws {
        if !runtime.isBooted {
            try await ensureRootfsExtracted()
            try await runtime.boot(rootfsURL: hostRootfsURL)
            if runtime.isAvailable {
                _ = runtime.bindMount(guestPath: guestWork, hostPath: hostWorkURL.path)
            }
        }
        runtime.refreshDns()
    }

    private func ensureRootfsExtracted() async throws {
        guard runtime.isAvailable else { return }
        let metaDB = hostRootfsURL.appendingPathComponent("meta.db")
        let archFile = hostRootfsURL.appendingPathComponent(".arch")
        let currentArch = (try? String(contentsOf: archFile, encoding: .utf8))?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if FileManager.default.fileExists(atPath: metaDB.path), currentArch == "aarch64" {
            return
        }
        guard let tarURL = Bundle.main.url(forResource: "alpine-rootfs", withExtension: "tar.gz") else {
            throw NSError(domain: "AgyInstaller", code: 20, userInfo: [
                NSLocalizedDescriptionKey: "앱 번들에 alpine-rootfs.tar.gz가 없습니다. BUILD_ISH=1로 빌드하세요.",
            ])
        }
        let fm = FileManager.default
        try await Task.detached(priority: .userInitiated) { [hostRootfsURL] in
            if fm.fileExists(atPath: hostRootfsURL.path) {
                try? fm.removeItem(at: hostRootfsURL)
            }
            var extractError: NSError?
            let ok = ISHExtractTarGz(tarURL.path, hostRootfsURL.path, &extractError)
            guard ok else {
                try? fm.removeItem(at: hostRootfsURL)
                throw extractError ?? NSError(domain: "AgyInstaller", code: 21, userInfo: [
                    NSLocalizedDescriptionKey: "Alpine 리눅스 루트 파일시스템을 풀지 못했습니다.",
                ])
            }
            try "aarch64".write(to: archFile, atomically: true, encoding: .utf8)
        }.value
    }

    public func fetchManifest() async throws -> Manifest {
        let (data, response) = try await URLSession.shared.data(from: Self.manifestURL)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else {
            throw NSError(domain: "AgyInstaller", code: 1, userInfo: [
                NSLocalizedDescriptionKey: "설치 정보를 내려받지 못했습니다.",
            ])
        }
        let manifest = try JSONDecoder().decode(Manifest.self, from: data)
        guard manifest.url.hasPrefix(Self.allowedURLPrefix), URL(string: manifest.url) != nil else {
            throw NSError(domain: "AgyInstaller", code: 2, userInfo: [
                NSLocalizedDescriptionKey: "설치 파일의 주소가 예상과 다릅니다.",
            ])
        }
        return manifest
    }

    public func install(onProgress: @escaping @MainActor (String) -> Void) async throws {
        await onProgress("가상 리눅스 부팅 중")
        try await ensureBooted()

        await onProgress("설치 정보를 읽는 중")
        let manifest = try await fetchManifest()
        guard let url = URL(string: manifest.url) else { return }

        await onProgress("agy(\(manifest.version)) 내려받는 중")
        let (tmpURL, response) = try await URLSession.shared.download(from: url)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else {
            throw NSError(domain: "AgyInstaller", code: 3, userInfo: [
                NSLocalizedDescriptionKey: "agy 내려받기에 실패했습니다.",
            ])
        }
        defer { try? FileManager.default.removeItem(at: tmpURL) }

        await onProgress("SHA-512 무결성 확인 중")
        let digest = try sha512Hex(fileURL: tmpURL)
        guard digest.lowercased() == manifest.sha512.lowercased() else {
            throw NSError(domain: "AgyInstaller", code: 4, userInfo: [
                NSLocalizedDescriptionKey: "내려받은 파일이 Google이 공개한 SHA-512 값과 달라서 설치하지 않았습니다.",
            ])
        }

        // Copy verified tarball into the guest-visible work folder so Alpine tar unpacks it inside fakefs.
        let guestTarHost = hostWorkURL.appendingPathComponent("agy_install.tar.gz")
        defer { try? FileManager.default.removeItem(at: guestTarHost) }
        try? FileManager.default.removeItem(at: guestTarHost)
        try FileManager.default.copyItem(at: tmpURL, to: guestTarHost)

        await onProgress("가상 리눅스에 푸는 중")
        let unpackCmd = """
        set -e
        mkdir -p \(guestHome)/bin \(guestWork)
        tar -xzf \(guestWork)/agy_install.tar.gz -C \(guestHome)/bin --strip-components=0 antigravity
        chmod 700 \(guestHome)/bin/antigravity
        mv -f \(guestHome)/bin/antigravity \(guestBinary).new
        """
        let unpack = try await runtime.runCommand(unpackCmd, env: environment, timeout: 120)
        guard unpack.exitCode == 0 else {
            throw NSError(domain: "AgyInstaller", code: Int(unpack.exitCode), userInfo: [
                NSLocalizedDescriptionKey: "압축을 풀지 못했습니다. (코드 \(unpack.exitCode)) \(unpack.stderr.prefix(240))",
            ])
        }

        await onProgress("실행 확인 중 (agy --version)")
        let test = try await runtime.runCommand("\(guestBinary).new --version", env: environment, timeout: 60)
        guard test.exitCode == 0 else {
            let diag = (try? await runtime.runCommand(
                "L=$( (dmesg 2>/dev/null || busybox dmesg 2>/dev/null) | grep -i -E 'illegal|undef|sigill' | tail -n 8 ); if [ -n \"$L\" ]; then echo \"$L\"; else (dmesg 2>/dev/null || busybox dmesg 2>/dev/null) | tail -n 8; fi",
                env: environment,
                timeout: 10
            ))?.stdout.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            _ = try? await runtime.runCommand("rm -f \(guestBinary).new", env: environment, timeout: 10)
            // The kernel's words first: they say what is missing, and Go's own report is very long.
            let detail = [
                diag.isEmpty ? "" : "[dmesg]\n\(diag.suffix(700))",
                String(test.stderr.trimmingCharacters(in: .whitespacesAndNewlines).prefix(500)),
                String(test.stdout.trimmingCharacters(in: .whitespacesAndNewlines).prefix(200)),
            ].filter { !$0.isEmpty }.joined(separator: "\n")
            throw NSError(domain: "AgyInstaller", code: Int(test.exitCode), userInfo: [
                NSLocalizedDescriptionKey: "이 환경(iSH-ARM64)에서 agy가 실행되지 않습니다. (코드 \(test.exitCode))\n\(detail)",
            ])
        }

        let move = try await runtime.runCommand("mv -f \(guestBinary).new \(guestBinary)", env: environment, timeout: 15)
        guard move.exitCode == 0 else {
            throw NSError(domain: "AgyInstaller", code: Int(move.exitCode), userInfo: [
                NSLocalizedDescriptionKey: "설치 마무리 실패 (코드 \(move.exitCode))",
            ])
        }

        try manifest.version.write(to: hostVersionURL, atomically: true, encoding: .utf8)
        cachedSignedIn = nil
    }

    public func writeAgentFile(name: String, content: String) async throws {
        try await ensureBooted()
        let dir = hostWorkURL.appendingPathComponent(".agents/agents", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let hostFile = dir.appendingPathComponent("\(name).md")
        try content.write(to: hostFile, atomically: true, encoding: .utf8)

        let escaped = content.replacingOccurrences(of: "'", with: "'\\''")
        _ = try? await runtime.runCommand(
            "mkdir -p \(guestWork)/.agents/agents && printf '%s' '\(escaped)' > \(guestWork)/.agents/agents/\(name).md",
            env: environment,
            timeout: 15
        )
    }

    public func launchACP(agentName: String) async throws -> LinuxProcess {
        try await ensureBooted()
        guard installed else {
            throw NSError(domain: "AgyInstaller", code: 10, userInfo: [
                NSLocalizedDescriptionKey: "먼저 2단계에서 두뇌(agy)를 설치해 주세요.",
            ])
        }
        return try await runtime.spawn(
            executable: guestBinary,
            arguments: ["acp", "--agent", agentName, "--disable-telemetry"],
            cwd: guestWork,
            env: environment
        )
    }

    public func signedIn() async -> Bool {
        if let cached = cachedSignedIn { return cached }
        guard installed, runtime.isAvailable else { return false }
        do {
            try await ensureBooted()
            let res = try await runtime.runCommand("\(guestBinary) login --status", env: environment, timeout: 30)
            let ok = res.exitCode == 0
            cachedSignedIn = ok
            return ok
        } catch {
            return false
        }
    }

    public func signInChanged() {
        cachedSignedIn = nil
    }

    public func signOut() async {
        guard installed, runtime.isAvailable else { return }
        try? await ensureBooted()
        _ = try? await runtime.runCommand("\(guestBinary) logout", env: environment, timeout: 30)
        cachedSignedIn = nil
    }

    /// Starts `agy login --no-browser` inside the embedded Linux guest and forwards the Google OAuth URL.
    public final class SignInSession: @unchecked Sendable {
        private let process: LinuxProcess

        public init(
            installer: AgyInstaller,
            onAddress: @escaping @MainActor (String) -> Void,
            onEnd: @escaping @MainActor (String?) -> Void
        ) async throws {
            try await installer.ensureBooted()
            let proc = try await installer.runtime.spawn(
                executable: installer.guestBinary,
                arguments: ["login", "--no-browser"],
                cwd: installer.guestWork,
                env: installer.environment
            )
            self.process = proc
            let state = SignInBuffer()
            let urlRegex = try! NSRegularExpression(pattern: "https://accounts\\.google\\.com/\\S+")
            let handleLine: @Sendable (String) -> Void = { line in
                if let address = state.record(line, urlRegex: urlRegex) {
                    Task { @MainActor in onAddress(address) }
                }
            }
            proc.onStdoutLine = handleLine
            proc.onStderrLine = handleLine
            proc.onExit = { [weak installer] code in
                installer?.signInChanged()
                let problem = state.lastError()
                let msg: String?
                if code == 0 {
                    msg = nil
                } else if let p = problem, p.contains("invalid_grant") {
                    msg = "코드가 맞지 않습니다. 다시 로그인해서 새 코드를 붙여 넣어 주세요."
                } else {
                    msg = String((problem ?? "로그인이 끝나지 않았습니다.").prefix(200))
                }
                Task { @MainActor in onEnd(msg) }
            }
        }

        private final class SignInBuffer: @unchecked Sendable {
            private let lock = NSLock()
            private var lines: [String] = []
            private var sentURL = false

            func record(_ line: String, urlRegex: NSRegularExpression) -> String? {
                lock.lock()
                defer { lock.unlock() }
                lines.append(line)
                guard !sentURL else { return nil }
                let ns = NSRange(line.startIndex..., in: line)
                if let match = urlRegex.firstMatch(in: line, range: ns),
                   let range = Range(match.range, in: line)
                {
                    sentURL = true
                    return String(line[range])
                }
                return nil
            }

            func lastError() -> String? {
                lock.lock()
                defer { lock.unlock() }
                return lines.last(where: { $0.hasPrefix("Error:") })?
                    .replacingOccurrences(of: "Error:", with: "")
                    .trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }

        public func submitCode(_ text: String) {
            let first = text.trimmingCharacters(in: .whitespacesAndNewlines)
                .components(separatedBy: .newlines).first ?? ""
            try? process.writeStdin(Data("\(first)\n".utf8))
        }

        public func cancel() {
            process.terminate()
        }
    }

    private func sha512Hex(fileURL: URL) throws -> String {
        let handle = try FileHandle(forReadingFrom: fileURL)
        defer { try? handle.close() }
        var hasher = SHA512()
        while autoreleasepool(invoking: {
            let chunk = handle.readData(ofLength: 64 * 1024)
            if chunk.isEmpty { return false }
            hasher.update(data: chunk)
            return true
        }) {}
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }
}
