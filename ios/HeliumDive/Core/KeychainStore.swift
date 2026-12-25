import Foundation
import Security

public struct VoiceKey: Codable, Equatable, Sendable {
    public let service: String
    public let key: String
    public let voice: String

    public init(service: String, key: String, voice: String) {
        self.service = service
        self.key = key
        self.voice = voice
    }
}

/// Stores voice API key and iCTRL pairing record strictly in the iOS Keychain (non-backed-up).
public final class KeychainStore: @unchecked Sendable {
    private let service = "app.heliumdive.secrets"
    private let lock = NSLock()

    public init() {}

    public func saveData(_ data: Data, account: String) throws {
        lock.lock()
        defer { lock.unlock() }
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
        var item = query
        item[kSecValueData as String] = data
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let status = SecItemAdd(item as CFDictionary, nil)
        guard status == errSecSuccess else {
            throw NSError(domain: "KeychainStore", code: Int(status), userInfo: [
                NSLocalizedDescriptionKey: "키체인 저장 실패 (\(status))",
            ])
        }
    }

    public func loadData(account: String) -> Data? {
        lock.lock()
        defer { lock.unlock() }
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess else {
            return nil
        }
        return result as? Data
    }

    public func delete(account: String) {
        lock.lock()
        defer { lock.unlock() }
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
    }

    // -- convenience wrappers --

    public var hasVoiceKey: Bool { loadVoiceKey() != nil }

    public func saveVoiceKey(_ value: VoiceKey) throws {
        try saveData(try JSONEncoder().encode(value), account: "voice-key")
    }

    public func loadVoiceKey() -> VoiceKey? {
        guard let data = loadData(account: "voice-key") else { return nil }
        return try? JSONDecoder().decode(VoiceKey.self, from: data)
    }

    public func forgetVoiceKey() {
        delete(account: "voice-key")
    }
}
