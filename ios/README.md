# HeliumDive iOS (SideStore · 다이내믹 아일랜드 · iSH-ARM64 · iCTRL)

PC 없이 **아이폰 단독**으로 `agy` CLI를 가상 리눅스(`OpenMinis/ish-arm64` Alpine ARM64) 안에서 실행하고,
[OpenMinis/iCTRL](https://github.com/OpenMinis/iCTRL)로 화면을 제어하며, 상태와 확인 버튼(**허용 / 하지 않기 / 멈춤**)을
**다이내믹 아일랜드(Live Activity)**에 띄우는 iOS 프로젝트입니다.

## 아키텍처

- **HeliumDive.app (SwiftUI, iOS 17.0+)**
  - `Core/LinuxRuntime.swift`: `OpenMinis/ish-arm64` 어댑터 + Google 공식 `linux_arm64_musl` `agy` 다운로드·SHA-512 검증·설치·`login --no-browser`
  - `Core/BrainACP.swift`: `agy acp --agent heliumdive --disable-telemetry` stdio JSON-RPC 클라이언트
  - `Core/ToolServer.swift`: `127.0.0.1` 임의 포트 HTTP/1.1 MCP 서버 (256비트 Bearer 토큰 상수시간 검증)
  - `Core/ICtrlClient.swift`: `OpenMinis/iCTRL` v1 프로토콜(X25519 페어링 + HMAC-SHA256 PRF-CTR 암호 봉투) 정식 구현
  - `Core/ScreenTree.swift`: iCTRL `page_source` 글자 트리를 읽어 누를 곳과 초점이 있는 칸을 찾음 (개수가 맞지 않으면 전체를 믿지 않음)
  - `Core/AppNames.swift`: 앱 이름을 번들 ID로 바꿈 (확실할 때만)
  - `Core/Safety.swift`: 위에서 읽은 이름으로 하는 독립 위험 검사(보내기·삭제·결제·동의·설치·통화·비밀번호·CAPTCHA·자신 앱 차단)
  - `Core/Engine.swift` / `Controller.swift`: 확인 승인 후 TOCTOU 재검증, 45초 타임아웃, `done` 단축, 최근 30개 기억
  - `Core/Voice.swift`: Gemini Live(`models/gemini-live-1`) + `AVAudioEngine` `.voiceChat` 에코 캔슬 + 신규 발화 검증
  - `Core/ShortPairing.swift` / `Pairing.swift`: 6자리 SPEKE(RFC 3526 Group 14, 상대 공개값 범위 검증, 단조 시계, `v==1` 검증, 5회 잠금, 3분 만료) + 긴 코드 ECDH 폴백 + Keychain 저장
- **HeliumDiveWidgets.appex (`ActivityKit` · `AppIntents`)**
  - 다이내믹 아일랜드 / 잠금 화면 Live Activity: 진행 상태 점·요약·대화형 **허용 / 하지 않기 / 멈춤** 버튼(App Group `group.app.heliumdive` + Darwin 알림)

## IPA 빌드 방법 (SideStore용 미서명 IPA)

이 저장소가 작업된 PC는 **Windows**라 로컬에서 macOS/Xcode 기반 Mach-O `.ipa` 바이너리를 컴파일할 수 없습니다.
대신 포함된 GitHub Actions 워크플로([build-ios-ipa.yml](../.github/workflows/build-ios-ipa.yml))나 Mac(Xcode 16+)에서 빌드하세요.

```bash
chmod +x ios/scripts/build_ipa.sh
BUILD_ISH=1 ./ios/scripts/build_ipa.sh  # 기본(CI): OpenMinis/ish-arm64 + Alpine rootfs + ISHPipeSession 연동
./ios/scripts/build_ipa.sh              # UI·다이내믹 아일랜드·iCTRL·음성·페어링 단독 확인용
```

GitHub 저장소에 푸시한 뒤 Actions 탭에서 **Build HeliumDive iOS IPA**를 수동 실행하면 `HeliumDive.ipa` 아티팩트가 생성됩니다.

## SideStore 설치 순서

1. SideStore로 **세 가지 IPA**를 설치합니다:
   - `HeliumDive.ipa` (이 프로젝트 빌드 산출물)
   - `iCTRL.ipa` 및 `iCTRLUITests-Runner.ipa` ([OpenMinis/iCTRL Releases](https://github.com/OpenMinis/iCTRL/releases))
2. `LocalDevVPN`을 켜고 `iCTRL.ipa`에서 DDI 마운트 및 러너(`127.0.0.1:8200`)를 시작합니다.
3. **HeliumDive** 앱을 열고 4단계를 진행합니다:
   1. `iCTRL 페어링` (키 지문 확인 후 iCTRL 알림에서 허용)
   2. `리눅스 두뇌(agy) 설치` (첫 실행 시 번들된 `alpine-rootfs.tar.gz` 자동 해제 후 `agy` 내려받기·SHA-512 검증)
   3. `Antigravity 로그인`
   4. `음성 키 받기` (선택 — PC 트레이의 `폰으로 음성 키 보내기`에 6자리 번호 입력. PC가 폰을 찾지 못하면 번호 뒤에 한 칸 띄우고 폰에 함께 나오는 주소도 입력)

## 알아 둘 점

- **컴파일**: 이 저장소를 만든 PC는 Windows라서 GitHub Actions에서만 컴파일할 수 있습니다. 고친 뒤에는 워크플로를 다시 돌려 확인하세요.
- **`agy`와 `ish-arm64`**: 에뮬레이터 버전은 `build_ipa.sh`의 `OPENMINIS_COMMIT`으로 고정되어 있습니다. `ISHKernel.m`이 에뮬레이터 내부 변수를 쓰므로, 버전을 올릴 때는 함께 확인해야 합니다. 설치가 실패하면 화면에 나오는 코드와 `insn=0x...` 줄이 원인을 알려 줍니다.
- **웹 페이지**: iCTRL은 브라우저 안의 내용을 알려 주지 않습니다. 그래서 웹 페이지에서는 누를 때마다 확인을 묻고, 비밀번호 칸인지 알 수 없는 입력은 거절합니다. 주소를 여는 것은 됩니다.
- **백그라운드**: 음성이 꺼져 있으면 iOS가 다른 앱 뒤에서 약 30초만 실행을 허락합니다. 긴 작업은 음성을 켜 두고 시키세요.
- **SideStore 무료 계정의 App Group**: 재서명할 때 App Group ID(`group.app.heliumdive`)가 바뀔 수 있습니다. 다이내믹 아일랜드 버튼이 듣지 않으면 앱 안의 버튼으로 답하세요.
