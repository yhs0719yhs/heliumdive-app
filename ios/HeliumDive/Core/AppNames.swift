import Foundation

/// Turns the name of an app into its bundle ID. iCTRL can only search the App Store and remember
/// what it has opened, so a wrong first hit must never be opened.
public enum AppNames {
    private static let known: [String: String] = {
        let apps: [(String, [String])] = [
            ("com.apple.Preferences", ["설정", "settings"]),
            ("com.apple.mobilesafari", ["사파리", "safari"]),
            ("com.apple.MobileSMS", ["메시지", "메세지", "문자", "messages"]),
            ("com.apple.mobilephone", ["전화", "phone"]),
            ("com.apple.AppStore", ["앱스토어", "app store"]),
            ("com.apple.mobilenotes", ["메모", "메모장", "notes"]),
            ("com.apple.mobilecal", ["캘린더", "달력", "calendar"]),
            ("com.apple.Maps", ["애플 지도", "apple maps"]),
            ("com.apple.mobileslideshow", ["사진", "사진첩", "갤러리", "photos"]),
            ("com.apple.camera", ["카메라", "camera"]),
            ("com.apple.mobiletimer", ["시계", "알람", "타이머", "clock"]),
            ("com.apple.calculator", ["계산기", "calculator"]),
            ("com.apple.reminders", ["미리 알림", "reminders"]),
            ("com.apple.Music", ["애플 뮤직", "apple music"]),
            ("com.apple.weather", ["날씨", "weather"]),
            ("com.apple.MobileAddressBook", ["연락처", "주소록", "contacts"]),
            ("com.apple.mobilemail", ["메일", "mail"]),
            ("com.apple.DocumentsApp", ["파일", "files"]),
            ("com.apple.Health", ["건강", "health"]),
            ("com.apple.facetime", ["페이스타임", "facetime"]),
            ("com.apple.VoiceMemos", ["음성 메모", "voice memos"]),
            ("com.apple.shortcuts", ["단축어", "shortcuts"]),
            ("com.apple.Passbook", ["지갑", "애플 월렛", "wallet"]),
            ("com.google.ios.youtube", ["유튜브", "youtube"]),
            ("com.google.chrome.ios", ["크롬", "chrome"]),
            ("com.google.Gmail", ["지메일", "gmail"]),
            ("com.google.Maps", ["구글 지도", "구글 맵", "google maps"]),
            ("com.iwilab.KakaoTalk", ["카카오톡", "카톡", "kakaotalk"]),
            ("com.nhncorp.NaverSearch", ["네이버", "naver"]),
            ("com.nhncorp.NaverMap", ["네이버 지도", "네이버 맵", "naver map"]),
            ("com.burbn.instagram", ["인스타그램", "인스타", "instagram"]),
            ("com.facebook.Facebook", ["페이스북", "페북", "facebook"]),
            ("com.atebits.Tweetie2", ["트위터", "twitter"]),
            ("ph.telegra.Telegraph", ["텔레그램", "telegram"]),
            ("com.hammerandchisel.discord", ["디스코드", "discord"]),
            ("com.spotify.client", ["스포티파이", "spotify"]),
            ("com.netflix.Netflix", ["넷플릭스", "netflix"]),
        ]
        var table: [String: String] = [:]
        for (bundle, names) in apps {
            for name in names { table[squeezed(name)] = bundle }
        }
        return table
    }()

    public struct Found: Equatable, Sendable {
        public let name: String
        public let bundle: String
        public let openedHere: Bool
    }

    /// A bundle ID in the request itself, or one that is certain without asking anybody.
    public static func certain(_ request: String) -> String? {
        let text = request.trimmingCharacters(in: .whitespacesAndNewlines)
        if let bundle = known[squeezed(text)] { return bundle }
        let looksLikeID = text.range(of: "^[A-Za-z0-9-]+(\\.[A-Za-z0-9_-]+){2,}$", options: .regularExpression) != nil
        return looksLikeID && !text.lowercased().hasPrefix("www.") ? text : nil
    }

    public static func read(_ answer: [String: Any]) -> [Found] {
        ((answer["apps"] as? [[String: Any]]) ?? []).compactMap { app in
            guard let bundle = app["bundle_id"] as? String, !bundle.isEmpty else { return nil }
            return Found(
                name: (app["name"] as? String) ?? "",
                bundle: bundle,
                openedHere: (app["source"] as? String) == "opened_here"
            )
        }
    }

    /// The one app that is meant, or nil when that is not clear. `exact` asks for the very same name.
    public static func pick(_ request: String, from apps: [Found], exact: Bool) -> String? {
        let wanted = words(request)
        guard !wanted.isEmpty else { return nil }
        let same = apps.filter { app in
            // "KakaoTalk : Messenger" and "네이버 - NAVER" begin with the name itself.
            let first = app.name.components(separatedBy: CharacterSet(charactersIn: ":|-–—,(")).first ?? ""
            return squeezed(app.name) == wanted.joined() || squeezed(first) == wanted.joined()
        }
        if let one = same.first(where: \.openedHere) { return one.bundle }
        if same.count == 1 { return same[0].bundle }
        if exact || !same.isEmpty { return nil }
        let similar = apps.filter { contains(words($0.name), wanted) }
        let here = similar.filter(\.openedHere)
        if here.count == 1 { return here[0].bundle }
        return here.isEmpty && similar.count == 1 ? similar[0].bundle : nil
    }

    private static func contains(_ all: [String], _ part: [String]) -> Bool {
        guard all.count >= part.count else { return false }
        return (0...(all.count - part.count)).contains { Array(all[$0..<($0 + part.count)]) == part }
    }

    private static func words(_ text: String) -> [String] {
        text.lowercased().components(separatedBy: CharacterSet.alphanumerics.inverted).filter { !$0.isEmpty }
    }

    private static func squeezed(_ text: String) -> String {
        words(text).joined()
    }
}
