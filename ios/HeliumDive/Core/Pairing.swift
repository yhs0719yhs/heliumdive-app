import CryptoKit
import Foundation

/// Long-code fallback matching `heliumdive/pairing.py` (`HD1R.` / `HD1T.`, P-256 ECDH + HKDF-SHA256 + AES-256-GCM).
public final class Pairing {
    public static let ttlSeconds: TimeInterval = 180
    private static let codePrefix = "HD1R."
    private static let tokenRegex = try! NSRegularExpression(pattern: "HD1T\\.([A-Za-z0-9_-]{120,4000})(?![A-Za-z0-9_-])")

    private let deadlineNs: UInt64
    private var privateKey: P256.KeyAgreement.PrivateKey?
    private let raw: Data

    public init() {
        let priv = P256.KeyAgreement.PrivateKey()
        self.privateKey = priv
        let made = UInt32(Date().timeIntervalSince1970)
        var madeBE = made.bigEndian
        var buf = Data(bytes: &madeBE, count: 4)
        // Compressed SEC1 P-256 public key (33 bytes)
        let uncompressed = priv.publicKey.x963Representation // 0x04 || x(32) || y(32)
        let x = uncompressed.subdata(in: 1..<33)
        let yLast = uncompressed[64]
        buf.append((yLast & 1) == 1 ? 0x03 : 0x02)
        buf.append(x)
        self.raw = buf
        self.deadlineNs = DispatchTime.now().uptimeNanoseconds + UInt64(Self.ttlSeconds * 1_000_000_000)
    }

    public var code: String {
        Self.codePrefix + base64urlEncode(raw)
    }

    /// 9-digit check number matching PC `pairing.py:check_number`.
    public var number: String {
        let digest = Data(SHA256.hash(data: Data("HeliumDive check".utf8) + raw))
        var val: UInt64 = 0
        for i in 0..<8 { val = (val << 8) | UInt64(digest[i]) }
        let s = String(format: "%09llu", val % 1_000_000_000)
        let chars = Array(s)
        return "\(String(chars[0..<3])) \(String(chars[3..<6])) \(String(chars[6..<9]))"
    }

    public var secondsLeft: Int {
        guard privateKey != nil else { return 0 }
        let now = DispatchTime.now().uptimeNanoseconds
        if now >= deadlineNs { return 0 }
        return min(Int(Self.ttlSeconds), max(0, Int(ceil(Double(deadlineNs - now) / 1_000_000_000.0))))
    }

    public func open(_ text: String) throws -> VoiceKey {
        guard let mine = privateKey, secondsLeft > 0 else {
            forget()
            throw PairingError("3분이 지났습니다. 새 코드를 만들어 다시 보내 주세요.")
        }
        let range = NSRange(text.startIndex..., in: text)
        guard let match = Self.tokenRegex.firstMatch(in: text, range: range),
              let b64Range = Range(match.range(at: 1), in: text),
              let data = base64urlDecode(String(text[b64Range])),
              data.count >= 65 + 12 + 16
        else {
            throw PairingError("PC에서 만든 토큰을 그대로 붙여 넣어 주세요. HD1T.로 시작합니다.")
        }

        let theirsRaw = data.subdata(in: 0..<65)
        let nonceData = data.subdata(in: 65..<77)
        let ctAndTag = data.subdata(in: 77..<data.count)
        let ct = ctAndTag.subdata(in: 0..<(ctAndTag.count - 16))
        let tag = ctAndTag.subdata(in: (ctAndTag.count - 16)..<ctAndTag.count)

        let plain: Data
        do {
            let theirs = try P256.KeyAgreement.PublicKey(x963Representation: theirsRaw)
            let shared = try mine.sharedSecretFromKeyAgreement(with: theirs)
            let sharedData = shared.withUnsafeBytes { Data($0) }
            let aesKey = HKDF<SHA256>.deriveKey(
                inputKeyMaterial: SymmetricKey(data: sharedData),
                salt: raw + theirsRaw,
                info: Data("HeliumDive voice key 1".utf8),
                outputByteCount: 32
            )
            let nonce = try AES.GCM.Nonce(data: nonceData)
            let box = try AES.GCM.SealedBox(nonce: nonce, ciphertext: ct, tag: tag)
            plain = try AES.GCM.open(box, using: aesKey, authenticating: raw + theirsRaw)
        } catch {
            throw PairingError("이 폰의 지금 코드로 만든 토큰이 아니거나 일부가 빠졌습니다.")
        }

        guard let msg = (try? JSONSerialization.jsonObject(with: plain)) as? [String: Any],
              let key = (msg["key"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
              !key.isEmpty
        else {
            throw PairingError("토큰에 음성 키가 없습니다.")
        }
        forget()
        let service = (msg["service"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "gemini"
        let voice = (msg["voice"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "Kore"
        return VoiceKey(service: service, key: key, voice: voice)
    }

    public func forget() {
        privateKey = nil
    }

    private func base64urlEncode(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    private func base64urlDecode(_ text: String) -> Data? {
        var s = text
            .replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        let rem = s.count % 4
        if rem > 0 { s.append(String(repeating: "=", count: 4 - rem)) }
        return Data(base64Encoded: s)
    }
}
