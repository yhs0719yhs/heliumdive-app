import Foundation

/// Remembers the last 30 requests and results in app-private storage.
public final class Memory {
    public struct Entry: Codable, Equatable {
        public let when: TimeInterval
        public var asked: String
        public var answer: String
    }

    private let keep = 30
    private let fileURL: URL?
    private var entries: [Entry] = []

    public init(fileURL: URL? = nil) {
        self.fileURL = fileURL
        if let fileURL, let data = try? Data(contentsOf: fileURL),
           let saved = try? JSONDecoder().decode([Entry].self, from: data)
        {
            entries = Array(saved.suffix(keep))
        }
    }

    private func shorten(_ text: String, maxLength: Int) -> String {
        let collapsed = text.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        if collapsed.count <= maxLength { return collapsed }
        return String(collapsed.prefix(maxLength - 1)) + "…"
    }

    public func begin(_ asked: String) {
        entries.append(Entry(when: Date().timeIntervalSince1970, asked: shorten(asked, maxLength: 500), answer: ""))
        if entries.count > keep { entries.removeFirst(entries.count - keep) }
        save()
    }

    public func extend(_ more: String) {
        guard !entries.isEmpty else { return }
        let combined = "\(entries[entries.count - 1].asked) / \(more)"
        entries[entries.count - 1].asked = shorten(combined, maxLength: 500)
        save()
    }

    public func finish(_ answer: String) {
        guard !entries.isEmpty else { return }
        entries[entries.count - 1].answer = shorten(answer, maxLength: 400)
        save()
    }

    public func forget() {
        entries.removeAll()
        if let fileURL {
            try? FileManager.default.removeItem(at: fileURL)
        }
    }

    public func lines(maxCount: Int = 10, skipLast: Bool = false) -> String {
        let slice = skipLast ? Array(entries.dropLast()) : entries
        let formatter = DateFormatter()
        formatter.dateFormat = "MM-dd HH:mm"
        return slice.suffix(maxCount).map { entry in
            let ts = formatter.string(from: Date(timeIntervalSince1970: entry.when))
            let ans = entry.answer.isEmpty ? "(not finished)" : entry.answer
            return "- \(ts) \(entry.asked) -> \(ans)"
        }.joined(separator: "\n")
    }

    private func save() {
        guard let fileURL else { return }
        guard let data = try? JSONEncoder().encode(entries) else { return }
        try? FileManager.default.createDirectory(at: fileURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        let tmp = fileURL.appendingPathExtension("new")
        do {
            try data.write(to: tmp, options: .atomic)
            _ = try FileManager.default.replaceItemAt(fileURL, withItemAt: tmp)
        } catch {
            try? data.write(to: fileURL, options: .atomic)
            try? FileManager.default.removeItem(at: tmp)
        }
    }
}
