import SwiftUI

struct MainView: View {
    @ObservedObject var controller: Controller

    @State private var requestText = ""
    @State private var ictrlHost = ""
    @State private var ictrlBusy = false
    @State private var ictrlNote = ""
    @State private var fingerprint = ""

    @State private var installing = false
    @State private var installProgress = ""
    @State private var installError = ""

    @State private var signInSession: AgyInstaller.SignInSession?
    @State private var signInURL = ""
    @State private var signInCode = ""
    @State private var signInNote = ""
    @State private var signInEnded = false // it can end before the session was handed over

    @State private var shortPairing: ShortPairing?
    @State private var longPairing: Pairing?
    @State private var longTokenInput = ""
    @State private var pairingSeconds = 0
    @State private var pairingNote = ""
    @State private var pairingTimer: Timer?

    @State private var toastText = ""
    @State private var showWelcome = !UserDefaults.standard.bool(forKey: "welcomed")

    private let accent = Color(red: 0.95, green: 0.72, blue: 0.29)
    private let good = Color(red: 0.42, green: 0.75, blue: 0.55)
    private let warn = Color(red: 0.94, green: 0.44, blue: 0.35)
    private let paper = Color(red: 0.11, green: 0.13, blue: 0.15)
    private let raised = Color(red: 0.16, green: 0.19, blue: 0.22)

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                header
                quickBar
                if let confirm = controller.pendingConfirm {
                    confirmCard(confirm)
                }
                stepICtrl
                stepBrain
                stepAccount
                stepVoice
                footer
            }
            .padding(20)
        }
        .background(paper.ignoresSafeArea())
        .onAppear {
            ictrlHost = controller.ictrl.host
        }
        .onDisappear {
            endPairing()
            signInSession?.cancel()
        }
        .alert("시작하기 전에", isPresented: $showWelcome) {
            Button("알겠습니다") {
                UserDefaults.standard.set(true, forKey: "welcomed")
            }
        } message: {
            Text(
                "작업을 시키면 화면 사진이 Antigravity 계정으로 Google에 전송되고, 음성을 켜면 마이크 소리도 전송됩니다. " +
                "진행 상태와 확인 버튼(허용/하지 않기/멈춤)은 다이내믹 아일랜드에 표시됩니다. 은행 앱이나 민감한 화면은 닫고 사용하세요."
            )
        }
    }

    // -- Header & Live Controls --

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("HeliumDive iOS")
                .font(.largeTitle.bold())
                .foregroundStyle(.white)
            let ready = controller.ictrlConnected && controller.installer.installed && controller.signedIn
            Text(ready
                 ? "준비됐습니다. 상태와 확인 버튼은 다이내믹 아일랜드에 뜹니다."
                 : "아래 4단계를 순서대로 준비하세요. (SideStore · iSH-ARM64 · iCTRL)")
                .font(.subheadline)
                .foregroundStyle(ready ? good : .gray)
            if !toastText.isEmpty {
                Text(toastText)
                    .font(.caption)
                    .foregroundStyle(accent)
                    .padding(.top, 2)
            }
        }
    }

    private var quickBar: some View {
        VStack(alignment: .leading, spacing: 10) {
            TextField("무엇을 할까요?", text: $requestText)
                .textFieldStyle(.roundedBorder)
                .submitLabel(.send)
                .onSubmit(submitRequest)

            HStack(spacing: 8) {
                Button(controller.busy ? "추가 지시" : "시키기") {
                    submitRequest()
                }
                .buttonStyle(.borderedProminent)
                .tint(accent)
                .foregroundStyle(paper)

                Button(controller.voiceState == "off" ? "말로 하기" : "음성 끄기") {
                    controller.toggleVoice()
                }
                .buttonStyle(.bordered)
                .tint(controller.voiceState == "listening" ? good : .gray)

                if controller.busy {
                    Button("멈춤") { controller.stop() }
                        .buttonStyle(.borderedProminent)
                        .tint(warn)
                }
            }

            if !controller.statusText.isEmpty && controller.statusText != "대기 중" {
                Text(controller.statusText)
                    .font(.caption)
                    .foregroundStyle(.white.opacity(0.8))
            }
        }
        .padding(14)
        .background(raised, in: RoundedRectangle(cornerRadius: 14))
    }

    private func confirmCard(_ confirm: (id: String, reason: String, why: String)) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("이 동작을 해도 될까요?")
                .font(.headline)
                .foregroundStyle(.white)
            Text(confirm.reason)
                .font(.subheadline.weight(.medium))
                .foregroundStyle(.white)
            if !confirm.why.isEmpty {
                Text("AI 설명: \(confirm.why)")
                    .font(.caption)
                    .foregroundStyle(.gray)
            }
            HStack(spacing: 10) {
                Button("하지 않기") { controller.decide(false, confirmId: confirm.id) }
                    .buttonStyle(.bordered)
                    .frame(maxWidth: .infinity)
                Button("허용") { controller.decide(true, confirmId: confirm.id) }
                    .buttonStyle(.borderedProminent)
                    .tint(warn)
                    .frame(maxWidth: .infinity)
            }
        }
        .padding(14)
        .background(raised, in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(warn, lineWidth: 1.5))
    }

    // -- Step 1: iCTRL Runner Pairing --

    private var stepICtrl: some View {
        StepCard(
            title: "1. 화면 조작 허용 (iCTRL)",
            done: controller.ictrlConnected,
            optional: false,
            accent: accent,
            good: good,
            raised: raised
        ) {
            Text("SideStore로 iCTRL.ipa와 iCTRLUITests-Runner.ipa를 설치하고, DDI 마운트 및 러너를 켠 뒤 연결하세요. (단독 사용 시 127.0.0.1:8200)")
                .font(.caption)
                .foregroundStyle(.gray)
            TextField("127.0.0.1:8200", text: $ictrlHost)
                .textFieldStyle(.roundedBorder)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
            if !fingerprint.isEmpty {
                Text("키 지문: \(fingerprint) (iCTRL 허용 창과 같은지 확인)")
                    .font(.caption.monospaced())
                    .foregroundStyle(accent)
            }
            if !ictrlNote.isEmpty {
                Text(ictrlNote).font(.caption).foregroundStyle(warn)
            }
            HStack {
                Button(controller.ictrlConnected ? "다시 연결" : "iCTRL 페어링") {
                    pairICtrl()
                }
                .buttonStyle(.borderedProminent)
                .tint(controller.ictrlConnected ? .gray : accent)
                .disabled(ictrlBusy)

                if controller.ictrlConnected {
                    Button("연결 해제") {
                        controller.ictrl.forgetPairing()
                        controller.ictrlConnected = false
                    }
                    .buttonStyle(.bordered)
                }
            }
        }
    }

    // -- Step 2: Embedded Linux (iSH-ARM64) + agy --

    private var stepBrain: some View {
        StepCard(
            title: "2. 리눅스 두뇌 (agy) 설치",
            done: controller.installer.installed,
            optional: false,
            accent: accent,
            good: good,
            raised: raised
        ) {
            if !controller.installer.installed && !installing {
                Text("앱 안의 iSH-ARM64(Alpine 리눅스)에 Google 공식 agy CLI(linux_arm64_musl)를 설치합니다. SHA-512 검증 후 실행 확인까지 수행합니다.")
                    .font(.caption)
                    .foregroundStyle(.gray)
            } else if controller.installer.installed && !installing {
                Text("Antigravity CLI \(controller.installer.version)")
                    .font(.caption)
                    .foregroundStyle(good)
            }
            if !installProgress.isEmpty {
                Text(installProgress).font(.caption).foregroundStyle(accent)
            }
            if !installError.isEmpty {
                Text(installError)
                    .font(.caption.monospaced())
                    .foregroundStyle(warn)
                    .textSelection(.enabled)
            }
            Button(controller.installer.installed ? "최신으로 다시 설치" : "설치") {
                installAgy()
            }
            .buttonStyle(.borderedProminent)
            .tint(controller.installer.installed ? .gray : accent)
            .disabled(installing)
        }
    }

    // -- Step 3: Antigravity Sign-In --

    private var stepAccount: some View {
        StepCard(
            title: "3. Antigravity 로그인",
            done: controller.signedIn,
            optional: false,
            accent: accent,
            good: good,
            raised: raised
        ) {
            if controller.signedIn {
                Text("로그인 정보는 가상 리눅스 안의 agy가 보관하며 HeliumDive는 읽지 않습니다.")
                    .font(.caption)
                    .foregroundStyle(.gray)
                Button("로그아웃") {
                    Task {
                        await controller.installer.signOut()
                        controller.signedIn = false
                    }
                }
                .buttonStyle(.bordered)
            } else if let session = signInSession, !signInURL.isEmpty {
                Text("브라우저에서 로그인 후 받은 코드를 아래에 붙여 넣으세요.")
                    .font(.caption)
                    .foregroundStyle(.gray)
                TextField("로그인 코드", text: $signInCode)
                    .textFieldStyle(.roundedBorder)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                HStack {
                    Button("코드 넣기") {
                        session.submitCode(signInCode)
                        signInCode = ""
                        showToast("로그인 확인 중...")
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(accent)
                    Button("페이지 다시 열기") {
                        if let u = URL(string: signInURL) { UIApplication.shared.open(u) }
                    }
                    .buttonStyle(.bordered)
                }
            } else {
                Text("2단계 설치 후 브라우저에서 Google 로그인을 진행합니다.")
                    .font(.caption)
                    .foregroundStyle(.gray)
                if !signInNote.isEmpty {
                    Text(signInNote).font(.caption).foregroundStyle(warn)
                }
                Button("Google 로그인") { beginSignIn() }
                    .buttonStyle(.borderedProminent)
                    .tint(accent)
                    .disabled(!controller.installer.installed || signInSession != nil)
            }
        }
    }

    // -- Step 4: Voice Key (6-digit SPEKE / long code fallback) --

    private var stepVoice: some View {
        StepCard(
            title: "4. 음성 (Gemini Live)",
            done: controller.voiceKeyPresent,
            optional: true,
            accent: accent,
            good: good,
            raised: raised
        ) {
            if let short = shortPairing {
                Text(formatDigits(short.code))
                    .font(.system(size: 36, weight: .bold, design: .monospaced))
                    .foregroundStyle(.white)
                Text("PC 트레이의 '폰으로 음성 키 보내기'에 이 6자리 번호를 넣으세요. 같은 와이파이에 있어야 합니다.")
                    .font(.caption)
                    .foregroundStyle(.gray)
                if let address = ShortPairing.wifiAddress() {
                    Text("PC가 폰을 찾지 못하면 이렇게 넣으세요: \(short.code) \(address)")
                        .font(.caption)
                        .foregroundStyle(.gray)
                        .textSelection(.enabled)
                }
                Text("남은 시간 \(pairingSeconds / 60):\(String(format: "%02d", pairingSeconds % 60))")
                    .font(.caption)
                    .foregroundStyle(accent)
                HStack {
                    Button("취소") { endPairing() }.buttonStyle(.bordered)
                    Button("긴 코드로 하기") { beginLongPairing() }.buttonStyle(.bordered)
                }
            } else if let long = longPairing {
                Text("① 이 코드를 PC로 보내세요. 메신저로 보내도 안전합니다.")
                    .font(.caption)
                    .foregroundStyle(.gray)
                Text(long.code)
                    .font(.caption2.monospaced())
                    .textSelection(.enabled)
                    .foregroundStyle(.white.opacity(0.85))
                Button("코드 복사") {
                    UIPasteboard.general.string = long.code
                    showToast("코드를 복사했습니다.")
                }
                .buttonStyle(.bordered)
                Text("② PC에 이 확인 번호가 보이는지 확인하세요: \(long.number)")
                    .font(.caption)
                    .foregroundStyle(accent)
                TextField("HD1T. 토큰 붙여 넣기", text: $longTokenInput)
                    .textFieldStyle(.roundedBorder)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                Text("남은 시간 \(pairingSeconds / 60):\(String(format: "%02d", pairingSeconds % 60))")
                    .font(.caption)
                    .foregroundStyle(accent)
                if !pairingNote.isEmpty {
                    Text(pairingNote).font(.caption).foregroundStyle(warn)
                }
                HStack {
                    Button("토큰 넣기") { acceptLongToken() }
                        .buttonStyle(.borderedProminent)
                        .tint(accent)
                    Button("취소") { endPairing() }.buttonStyle(.bordered)
                }
            } else {
                Text(controller.voiceKeyPresent
                     ? "위 '말로 하기'를 누르면 다이내믹 아일랜드와 함께 음성이 켜집니다."
                     : "PC의 HeliumDive에서 6자리 번호로 Gemini 음성 키를 받습니다.")
                    .font(.caption)
                    .foregroundStyle(.gray)
                if !pairingNote.isEmpty {
                    Text(pairingNote).font(.caption).foregroundStyle(warn)
                }
                HStack {
                    Button(controller.voiceKeyPresent ? "다시 받기" : "음성 키 받기") {
                        beginShortPairing()
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(controller.voiceKeyPresent ? .gray : accent)

                    if controller.voiceKeyPresent {
                        Button("키 지우기") {
                            controller.keychain.forgetVoiceKey()
                            controller.voiceKeyPresent = false
                            controller.endVoice()
                        }
                        .buttonStyle(.bordered)
                    }
                }
            }
        }
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("보내기·삭제·결제·동의·설치·통화는 다이내믹 아일랜드 확인 버튼을 눌러야 실행됩니다. 비밀번호·CAPTCHA는 직접 처리해 주세요.")
                .font(.caption)
                .foregroundStyle(.gray)
            Button("지금까지의 기억 지우기") {
                if controller.busy { showToast("작업이 끝나면 기억을 지웁니다.") }
                Task {
                    await controller.forget()
                    showToast("기억을 지웠습니다.")
                }
            }
            .buttonStyle(.bordered)
        }
        .padding(.top, 4)
    }

    // -- Actions --

    private func submitRequest() {
        let text = requestText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        requestText = ""
        Task { _ = await controller.request(text) }
    }

    private func pairICtrl() {
        ictrlNote = ""
        fingerprint = ""
        ictrlBusy = true
        controller.ictrl.host = ictrlHost.trimmingCharacters(in: .whitespacesAndNewlines)
        Task {
            do {
                _ = try await controller.ictrl.pair { fp in
                    Task { @MainActor in self.fingerprint = fp }
                }
                controller.ictrlConnected = true
                showToast("iCTRL 연결 완료!")
            } catch {
                ictrlNote = error.localizedDescription
            }
            ictrlBusy = false
        }
    }

    private func installAgy() {
        installing = true
        installError = ""
        installProgress = "준비 중"
        Task {
            do {
                try await controller.installer.install { msg in
                    self.installProgress = msg
                }
                installProgress = ""
                showToast("agy 설치 완료!")
                await controller.refreshStatus()
            } catch {
                installProgress = ""
                installError = error.localizedDescription
            }
            installing = false
        }
    }

    private func beginSignIn() {
        signInNote = ""
        signInURL = ""
        signInEnded = false
        Task {
            do {
                let session = try await AgyInstaller.SignInSession(
                    installer: controller.installer,
                    onAddress: { url in
                        self.signInURL = url
                        if let u = URL(string: url) { UIApplication.shared.open(u) }
                    },
                    onEnd: { err in
                        self.signInEnded = true
                        self.signInSession = nil
                        self.signInURL = ""
                        if let err { self.signInNote = err }
                        Task { await controller.refreshStatus() }
                    }
                )
                if !signInEnded { signInSession = session }
            } catch {
                signInNote = error.localizedDescription
            }
        }
    }

    private func beginShortPairing() {
        endPairing()
        pairingNote = ""
        var created: ShortPairing?
        do {
            let sp = try ShortPairing(
                onKey: { key in
                    do {
                        try controller.keychain.saveVoiceKey(key)
                        DispatchQueue.main.async {
                            guard shortPairing === created else { return }
                            controller.voiceKeyPresent = true
                            showToast("음성 키를 받았습니다.")
                            endPairing()
                        }
                        return true
                    } catch {
                        return false
                    }
                },
                onEnd: { reason in
                    DispatchQueue.main.async {
                        guard shortPairing === created else { return }
                        pairingNote = reason
                        endPairing()
                    }
                }
            )
            created = sp
            shortPairing = sp
            UIApplication.shared.isIdleTimerDisabled = true
            startPairingTimer()
        } catch {
            pairingNote = error.localizedDescription
        }
    }

    private func beginLongPairing() {
        endPairing()
        pairingNote = ""
        longPairing = Pairing()
        longTokenInput = ""
        startPairingTimer()
    }

    private func acceptLongToken() {
        guard let current = longPairing else { return }
        pairingNote = ""
        let pasted = longTokenInput.trimmingCharacters(in: .whitespacesAndNewlines)
        let copied = UIPasteboard.general.string ?? ""
        do {
            let key = try current.open(pasted.isEmpty ? copied : pasted)
            try controller.keychain.saveVoiceKey(key)
            if copied.contains("HD1T.") { UIPasteboard.general.string = "" }
            controller.voiceKeyPresent = true
            showToast("음성 키를 받았습니다.")
            endPairing()
        } catch {
            pairingNote = error.localizedDescription
        }
    }

    private func startPairingTimer() {
        pairingTimer?.invalidate()
        pairingSeconds = shortPairing?.secondsLeft ?? longPairing?.secondsLeft ?? 0
        pairingTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { _ in
            let left = shortPairing?.secondsLeft ?? longPairing?.secondsLeft ?? 0
            pairingSeconds = left
            if left <= 0 {
                let wasShort = shortPairing != nil
                endPairing()
                showToast(wasShort ? "3분이 지났습니다. 새 번호를 받아 주세요." : "3분이 지났습니다. 새 코드를 만들어 주세요.")
            }
        }
    }

    private func endPairing() {
        pairingTimer?.invalidate()
        pairingTimer = nil
        shortPairing?.close()
        shortPairing = nil
        longPairing?.forget()
        longPairing = nil
        UIApplication.shared.isIdleTimerDisabled = false
    }

    private func formatDigits(_ code: String) -> String {
        guard code.count == 6 else { return code }
        return "\(code.prefix(3)) \(code.suffix(3))"
    }

    private func showToast(_ text: String) {
        toastText = text
    }
}

private struct StepCard<Content: View>: View {
    let title: String
    let done: Bool
    let optional: Bool
    let accent: Color
    let good: Color
    let raised: Color
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(title).font(.headline).foregroundStyle(.white)
                Spacer()
                Text(done ? "완료" : (optional ? "없어도 됨" : "필요함"))
                    .font(.caption.bold())
                    .foregroundStyle(done ? good : (optional ? .gray : accent))
            }
            content
        }
        .padding(14)
        .background(raised, in: RoundedRectangle(cornerRadius: 14))
    }
}
