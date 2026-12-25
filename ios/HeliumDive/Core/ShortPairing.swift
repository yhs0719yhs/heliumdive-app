import CryptoKit
import Darwin
import Foundation

public struct PairingError: LocalizedError {
    public let message: String
    public var errorDescription: String? { message }
    public init(_ message: String) { self.message = message }
}

/// Phone half of `heliumdive/shortpairing.py` (6-digit SPEKE over RFC 3526 Group 14).
/// Includes fixes from the security review:
/// - Monotonic clock (`DispatchTime.now().uptimeNanoseconds`) for the 3-minute TTL
/// - Range check of the other side's number (`1 < theirs < P - 1`), as in Python and Kotlin: the secret
///   exponent is of no use to a small subgroup, because `P` is a safe prime
/// - Protocol version check (`v == 1`)
/// - Synchronized `closed` / `wrong` / `onKey` / `onEnd` transitions
/// - Active TCP client socket tracked and closed immediately on `close()`
public final class ShortPairing: @unchecked Sendable {
    public static let defaultPort: UInt16 = 47821
    public static let maxGuesses = 5
    public static let ttlSeconds: Double = 180
    private static let talkTimeoutSeconds = 6
    private static let size = 256
    private static let ask = Data("HeliumDive phone?".utf8)
    private static let answer = Data("HeliumDive phone 1".utf8)

    private static let primeHex =
        "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DD" +
        "EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED" +
        "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F" +
        "83655D23DCA3AD961C62F356208552BB9ED529077096966D670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B" +
        "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF6955817183995497CEA956AE515D2261898FA0510" +
        "15728E5A8AACAA68FFFFFFFFFFFFFFFF"

    static let p = BigUInt2048(hex: primeHex)
    static let pMinusOne = p.subtractingOne()

    public let code: String
    public let port: UInt16

    private let deadlineNs: UInt64
    private let lock = NSLock()
    private var tcpFd: Int32 = -1
    private var udpFd: Int32 = -1
    private var activeClientFd: Int32 = -1
    private var closed = false
    private var accepted = false // the key is here and is being saved
    private let id = ShortPairing.random(12).base64EncodedString() // lets the PC see one phone behind two addresses
    private var wrong = 0
    private let onKey: (VoiceKey) -> Bool
    private let onEnd: (String) -> Void

    public var secondsLeft: Int {
        lock.lock()
        let isClosed = closed
        let isAccepted = accepted
        lock.unlock()
        if isClosed { return 0 }
        let now = DispatchTime.now().uptimeNanoseconds
        if now >= deadlineNs { return isAccepted ? 1 : 0 }
        let remaining = Double(deadlineNs - now) / 1_000_000_000.0
        return min(Int(Self.ttlSeconds), max(0, Int(ceil(remaining))))
    }

    public init(
        port: UInt16 = defaultPort,
        onKey: @escaping (VoiceKey) -> Bool,
        onEnd: @escaping (String) -> Void
    ) throws {
        self.onKey = onKey
        self.onEnd = onEnd
        self.deadlineNs = DispatchTime.now().uptimeNanoseconds + UInt64(Self.ttlSeconds * 1_000_000_000)

        var rnd: UInt32 = 0
        repeat {
            _ = SecRandomCopyBytes(kSecRandomDefault, 4, &rnd)
        } while rnd >= (UInt32.max - (UInt32.max % 1_000_000)) // Uniform, no modulo bias.
        self.code = String(format: "%06u", rnd % 1_000_000)

        // Bind TCP listener
        let tfd = socket(AF_INET, SOCK_STREAM, 0)
        guard tfd >= 0 else {
            throw PairingError("이 폰에서 연결을 열지 못했습니다. '긴 코드로 하기'를 쓰세요.")
        }
        var one: Int32 = 1
        setsockopt(tfd, SOL_SOCKET, SO_REUSEADDR, &one, socklen_t(MemoryLayout<Int32>.size))
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = port.bigEndian
        addr.sin_addr = in_addr(s_addr: INADDR_ANY)
        let bindTcp = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(tfd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindTcp == 0, listen(tfd, 4) == 0 else {
            Darwin.close(tfd)
            throw PairingError("이 폰에서 연결을 열지 못했습니다. '긴 코드로 하기'를 쓰세요.")
        }
        var boundAddr = sockaddr_in()
        var boundLen = socklen_t(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafeMutablePointer(to: &boundAddr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                getsockname(tfd, $0, &boundLen)
            }
        }
        self.port = UInt16(bigEndian: boundAddr.sin_port)
        self.tcpFd = tfd

        // Bind UDP discovery responder on the same port
        let ufd = socket(AF_INET, SOCK_DGRAM, 0)
        guard ufd >= 0 else {
            Darwin.close(tfd)
            throw PairingError("이 폰에서 연결을 열지 못했습니다. '긴 코드로 하기'를 쓰세요.")
        }
        setsockopt(ufd, SOL_SOCKET, SO_REUSEADDR, &one, socklen_t(MemoryLayout<Int32>.size))
        var uaddr = sockaddr_in()
        uaddr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        uaddr.sin_family = sa_family_t(AF_INET)
        uaddr.sin_port = self.port.bigEndian
        uaddr.sin_addr = in_addr(s_addr: INADDR_ANY)
        let bindUdp = withUnsafePointer(to: &uaddr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(ufd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindUdp == 0 else {
            Darwin.close(ufd)
            Darwin.close(tfd)
            throw PairingError("이 폰에서 연결을 열지 못했습니다. '긴 코드로 하기'를 쓰세요.")
        }
        self.udpFd = ufd

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in self?.answerDiscovery() }
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in self?.answerTCP() }
    }

    public func close() {
        lock.lock()
        guard !closed else { lock.unlock(); return }
        closed = true
        let tfd = tcpFd
        let ufd = udpFd
        tcpFd = -1
        udpFd = -1
        // Only ends the talk. answerTCP() closes it, or its number could already belong to something else.
        if activeClientFd >= 0 && !accepted { shutdown(activeClientFd, SHUT_RDWR) }
        lock.unlock()

        if tfd >= 0 { Darwin.close(tfd) }
        if ufd >= 0 { Darwin.close(ufd) }
    }

    private func isClosed() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return closed
    }

    private func answerDiscovery() {
        var buf = [UInt8](repeating: 0, count: 64)
        while !isClosed() {
            var src = sockaddr_storage()
            var srcLen = socklen_t(MemoryLayout<sockaddr_storage>.size)
            let fd: Int32 = { lock.lock(); defer { lock.unlock() }; return udpFd }()
            guard fd >= 0 else { return }
            let n = withUnsafeMutablePointer(to: &src) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    recvfrom(fd, &buf, buf.count, 0, $0, &srcLen)
                }
            }
            if n <= 0 {
                if isClosed() { return }
                usleep(50_000)
                continue
            }
            if secondsLeft > 0 && Data(buf[0..<n]) == Self.ask {
                Self.answer.withUnsafeBytes { ptr in
                    withUnsafePointer(to: &src) { sPtr in
                        sPtr.withMemoryRebound(to: sockaddr.self, capacity: 1) { addrPtr in
                            _ = sendto(fd, ptr.baseAddress, Self.answer.count, 0, addrPtr, srcLen)
                        }
                    }
                }
            }
        }
    }

    private func answerTCP() {
        while !isClosed() {
            let tfd: Int32 = { lock.lock(); defer { lock.unlock() }; return tcpFd }()
            guard tfd >= 0 else { return }
            var src = sockaddr_storage()
            var srcLen = socklen_t(MemoryLayout<sockaddr_storage>.size)
            let client = withUnsafeMutablePointer(to: &src) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    accept(tfd, $0, &srcLen)
                }
            }
            if client < 0 {
                if isClosed() { return }
                usleep(50_000)
                continue
            }
            lock.lock()
            if closed {
                lock.unlock()
                Darwin.close(client)
                return
            }
            activeClientFd = client
            lock.unlock()

            let result = talk(clientFd: client)

            lock.lock()
            if activeClientFd == client { activeClientFd = -1 }
            lock.unlock()
            Darwin.close(client)

            switch result {
            case .saved:
                close()
                return
            case .notSaved:
                close()
                onEnd("키를 저장하지 못했습니다. 새 번호를 받아 다시 해 주세요.")
                return
            case .failed:
                break
            }
            var notifyLockout = false
            lock.lock()
            if wrong >= Self.maxGuesses && !closed {
                notifyLockout = true
            }
            lock.unlock()
            if notifyLockout {
                close()
                onEnd("번호가 여러 번 틀려서 닫았습니다. 새 번호를 받아 주세요.")
                return
            }
        }
    }

    private enum Talk { case saved, notSaved, failed }

    private func talk(clientFd: Int32) -> Talk {
        guard secondsLeft > 0 else { return .failed }
        var tv = timeval(tv_sec: Self.talkTimeoutSeconds, tv_usec: 0)
        setsockopt(clientFd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(clientFd, SOL_SOCKET, SO_SNDTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))

        guard let first = readJSON(clientFd),
              (first["v"] as? NSNumber)?.intValue == 1,
              let aB64 = first["a"] as? String,
              let aData = Data(base64Encoded: aB64),
              aData.count == Self.size
        else { return .failed }

        let theirs = BigUInt2048(bigEndian: aData)
        guard theirs.isValidPeerPublic(pMinusOne: Self.pMinusOne) else { return .failed }

        var secretBytes = Self.random(32)
        secretBytes[0] |= 0x80 // 255-bit uniform exponent >= 2^255
        let secret = BigUInt2048(bigEndian: secretBytes)

        let g = Self.generator(code: code)
        let b = g.modPow(exponent: secret, modulus: Self.p).toFixedBigEndian(length: Self.size)
        guard !isClosed(), secondsLeft > 0 else { return .failed }
        sendJSON(clientFd, ["b": b.base64EncodedString(), "id": id])

        let shared = theirs.modPow(exponent: secret, modulus: Self.p).toFixedBigEndian(length: Self.size)
        let (pcProof, phoneProof, aesKey) = Self.deriveKeys(shared: shared, a: aData, b: b)

        guard let second = readJSON(clientFd),
              let proofB64 = second["proof"] as? String,
              let proof = Data(base64Encoded: proofB64)
        else { return .failed }

        if !constantTimeEqual(proof, pcProof) {
            lock.lock()
            wrong += 1
            let stillOpen = !closed
            lock.unlock()
            if stillOpen {
                sendJSON(clientFd, ["error": "code"])
            }
            return .failed
        }

        guard !isClosed(), secondsLeft > 0 else { return .failed }
        sendJSON(clientFd, ["proof": phoneProof.base64EncodedString()])

        guard let third = readJSON(clientFd),
              let sealedB64 = third["key"] as? String,
              let sealed = Data(base64Encoded: sealedB64),
              sealed.count >= 12 + 16
        else { return .failed }

        let nonceData = sealed.subdata(in: 0..<12)
        let cipherAndTag = sealed.subdata(in: 12..<sealed.count)
        let ciphertext = cipherAndTag.subdata(in: 0..<(cipherAndTag.count - 16))
        let tag = cipherAndTag.subdata(in: (cipherAndTag.count - 16)..<cipherAndTag.count)

        guard let nonce = try? AES.GCM.Nonce(data: nonceData),
              let box = try? AES.GCM.SealedBox(nonce: nonce, ciphertext: ciphertext, tag: tag),
              let plain = try? AES.GCM.open(box, using: SymmetricKey(data: aesKey), authenticating: aData + b),
              let message = (try? JSONSerialization.jsonObject(with: plain)) as? [String: Any],
              let key = (message["key"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
              !key.isEmpty
        else { return .failed }

        let service = (message["service"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "gemini"
        let voice = (message["voice"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "Kore"
        let voiceKey = VoiceKey(service: service, key: key, voice: voice)

        // Synchronized final check against cancel or expiry before persisting the key.
        lock.lock()
        let allowed = !closed && DispatchTime.now().uptimeNanoseconds < deadlineNs
        if allowed { accepted = true }
        lock.unlock()
        guard allowed else { return .failed }

        guard onKey(voiceKey) else { return .notSaved }
        sendJSON(clientFd, ["ok": true])
        return .saved
    }

    private static func random(_ count: Int) -> Data {
        var bytes = Data(count: count)
        _ = bytes.withUnsafeMutableBytes { SecRandomCopyBytes(kSecRandomDefault, count, $0.baseAddress!) }
        return bytes
    }

    /// This phone's address in the Wi-Fi network, for a PC that does not find it by itself.
    public static func wifiAddress() -> String? {
        var first: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&first) == 0 else { return nil }
        defer { freeifaddrs(first) }
        var next = first
        while let entry = next {
            next = entry.pointee.ifa_next
            guard let address = entry.pointee.ifa_addr, address.pointee.sa_family == sa_family_t(AF_INET),
                  String(cString: entry.pointee.ifa_name) == "en0"
            else { continue }
            var name = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            let size = socklen_t(address.pointee.sa_len)
            if getnameinfo(address, size, &name, socklen_t(name.count), nil, 0, NI_NUMERICHOST) == 0 {
                return String(cString: name)
            }
        }
        return nil
    }

    private func readJSON(_ fd: Int32) -> [String: Any]? {
        var line = Data()
        var byte: UInt8 = 0
        while line.count < 8192 {
            let n = recv(fd, &byte, 1, 0)
            if n <= 0 { return nil }
            if byte == 0x0A { break }
            line.append(byte)
        }
        return (try? JSONSerialization.jsonObject(with: line)) as? [String: Any]
    }

    private func sendJSON(_ fd: Int32, _ object: [String: Any]) {
        guard var data = try? JSONSerialization.data(withJSONObject: object) else { return }
        data.append(0x0A)
        data.withUnsafeBytes { ptr in
            var sent = 0
            while sent < data.count {
                let n = send(fd, ptr.baseAddress!.advanced(by: sent), data.count - sent, 0)
                if n <= 0 { return }
                sent += n
            }
        }
    }

    static func generator(code: String) -> BigUInt2048 {
        var wide = Data()
        let prefix = Data("HeliumDive digits 1|\(code)".utf8)
        for i in 0..<9 {
            var input = prefix
            input.append(UInt8(i))
            wide.append(contentsOf: SHA256.hash(data: input))
        }
        let reduced = BigUInt2048.mod(bigEndian: wide, modulus: p)
        return reduced.modPow(exponent: BigUInt2048(2), modulus: p)
    }

    static func deriveKeys(shared: Data, a: Data, b: Data) -> (pcProof: Data, phoneProof: Data, aesKey: Data) {
        let salt = Data(SHA256.hash(data: a + b))
        let derived = HKDF<SHA256>.deriveKey(
            inputKeyMaterial: SymmetricKey(data: shared),
            salt: salt,
            info: Data("HeliumDive digits 1".utf8),
            outputByteCount: 96
        )
        let bytes = derived.withUnsafeBytes { Data($0) }
        let k1 = bytes.subdata(in: 0..<32)
        let k2 = bytes.subdata(in: 32..<64)
        let k3 = bytes.subdata(in: 64..<96)
        let pcProof = ICtrlClient.hmacSHA256(key: k1, data: Data("PC".utf8) + a + b)
        let phoneProof = ICtrlClient.hmacSHA256(key: k2, data: Data("phone".utf8) + a + b)
        return (pcProof, phoneProof, k3)
    }
}

/// Self-contained unsigned big integer (little-endian 64-bit limbs) for RFC 3526 2048-bit SPEKE.
/// Zero external Swift package dependencies.
struct BigUInt2048: Equatable {
    var words: [UInt64] // normalized: no trailing zero words

    init(_ value: UInt64 = 0) {
        self.words = value == 0 ? [] : [value]
    }

    init(bigEndian data: Data) {
        var limbs: [UInt64] = []
        let bytes = Array(data)
        var i = bytes.count
        while i > 0 {
            let start = max(0, i - 8)
            var word: UInt64 = 0
            for j in start..<i {
                word = (word << 8) | UInt64(bytes[j])
            }
            limbs.append(word)
            i = start
        }
        self.words = limbs
        normalize()
    }

    init(hex: String) {
        self.init(bigEndian: Data(hexString: hex) ?? Data())
    }

    mutating func normalize() {
        while words.last == 0 { words.removeLast() }
    }

    var isZero: Bool { words.isEmpty }
    var isOne: Bool { words.count == 1 && words[0] == 1 }

    var bitLength: Int {
        guard let top = words.last else { return 0 }
        return (words.count - 1) * 64 + (64 - top.leadingZeroBitCount)
    }

    func bit(at index: Int) -> Bool {
        let w = index / 64
        let b = index % 64
        guard w < words.count else { return false }
        return (words[w] >> b) & 1 == 1
    }

    func compare(_ other: BigUInt2048) -> Int {
        if words.count != other.words.count {
            return words.count < other.words.count ? -1 : 1
        }
        for i in stride(from: words.count - 1, through: 0, by: -1) {
            if words[i] != other.words[i] {
                return words[i] < other.words[i] ? -1 : 1
            }
        }
        return 0
    }

    func isValidPeerPublic(pMinusOne: BigUInt2048) -> Bool {
        compare(BigUInt2048(1)) > 0 && compare(pMinusOne) < 0
    }

    func subtractingOne() -> BigUInt2048 {
        precondition(!isZero)
        var out = words
        for i in 0..<out.count {
            if out[i] > 0 {
                out[i] -= 1
                break
            }
            out[i] = UInt64.max
        }
        var res = BigUInt2048()
        res.words = out
        res.normalize()
        return res
    }

    func toFixedBigEndian(length: Int) -> Data {
        var out = Data(repeating: 0, count: length)
        for i in 0..<words.count {
            var w = words[i]
            for b in 0..<8 {
                let idx = length - 1 - (i * 8 + b)
                if idx >= 0 { out[idx] = UInt8(w & 0xFF) }
                w >>= 8
            }
        }
        return out
    }

    static func subtract(_ a: BigUInt2048, _ b: BigUInt2048) -> BigUInt2048 {
        var out = a.words
        var borrow: UInt64 = 0
        for i in 0..<out.count {
            let bv = i < b.words.count ? b.words[i] : 0
            let (d1, o1) = out[i].subtractingReportingOverflow(bv)
            let (d2, o2) = d1.subtractingReportingOverflow(borrow)
            out[i] = d2
            borrow = (o1 || o2) ? 1 : 0
        }
        var res = BigUInt2048()
        res.words = out
        res.normalize()
        return res
    }

    static func multiply(_ a: BigUInt2048, _ b: BigUInt2048) -> BigUInt2048 {
        if a.isZero || b.isZero { return BigUInt2048(0) }
        var out = [UInt64](repeating: 0, count: a.words.count + b.words.count)
        for i in 0..<a.words.count {
            var carry: UInt64 = 0
            for j in 0..<b.words.count {
                let (hi, lo) = a.words[i].multipliedFullWidth(by: b.words[j])
                let (s1, c1) = out[i + j].addingReportingOverflow(lo)
                let (s2, c2) = s1.addingReportingOverflow(carry)
                out[i + j] = s2
                carry = hi &+ (c1 ? 1 : 0) &+ (c2 ? 1 : 0)
            }
            var k = i + b.words.count
            while carry > 0 {
                let (s, c) = out[k].addingReportingOverflow(carry)
                out[k] = s
                carry = c ? 1 : 0
                k += 1
            }
        }
        var res = BigUInt2048()
        res.words = out
        res.normalize()
        return res
    }

    static func shiftedLeft1(_ a: BigUInt2048) -> BigUInt2048 {
        var out = a.words
        var carry: UInt64 = 0
        for i in 0..<out.count {
            let nextCarry = out[i] >> 63
            out[i] = (out[i] << 1) | carry
            carry = nextCarry
        }
        if carry > 0 { out.append(carry) }
        var res = BigUInt2048()
        res.words = out
        return res
    }

    static func mod(_ a: BigUInt2048, _ m: BigUInt2048) -> BigUInt2048 {
        if a.compare(m) < 0 { return a }
        var rem = BigUInt2048(0)
        for idx in stride(from: a.bitLength - 1, through: 0, by: -1) {
            rem = shiftedLeft1(rem)
            if a.bit(at: idx) {
                if rem.words.isEmpty { rem.words = [1] } else { rem.words[0] |= 1 }
            }
            if rem.compare(m) >= 0 {
                rem = subtract(rem, m)
            }
        }
        return rem
    }

    static func mod(bigEndian data: Data, modulus: BigUInt2048) -> BigUInt2048 {
        mod(BigUInt2048(bigEndian: data), modulus)
    }

    func modPow(exponent: BigUInt2048, modulus: BigUInt2048) -> BigUInt2048 {
        var result = BigUInt2048(1)
        var base = BigUInt2048.mod(self, modulus)
        let bits = exponent.bitLength
        for i in 0..<bits {
            if exponent.bit(at: i) {
                result = BigUInt2048.mod(BigUInt2048.multiply(result, base), modulus)
            }
            if i + 1 < bits {
                base = BigUInt2048.mod(BigUInt2048.multiply(base, base), modulus)
            }
        }
        return result
    }
}
