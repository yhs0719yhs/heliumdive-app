import ActivityKit
import AppIntents
import SwiftUI
import WidgetKit

@main
struct HeliumDiveWidgetsBundle: WidgetBundle {
    var body: some Widget {
        HeliumDiveLiveActivity()
    }
}

struct HeliumDiveLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: DiveActivityAttributes.self) { context in
            LockScreenBanner(state: context.state)
                .activityBackgroundTint(Color(red: 0.11, green: 0.13, blue: 0.15))
                .activitySystemActionForegroundColor(.white)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    HStack(spacing: 6) {
                        PhaseDot(state: context.state)
                        Text(phaseTitle(context.state.phase))
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.white)
                    }
                    .padding(.leading, 4)
                }

                DynamicIslandExpandedRegion(.trailing) {
                    if context.state.voiceOn {
                        Image(systemName: "mic.fill")
                            .font(.caption)
                            .foregroundStyle(Color(red: 0.42, green: 0.75, blue: 0.55))
                            .padding(.trailing, 4)
                    }
                }

                DynamicIslandExpandedRegion(.center) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(context.state.statusText)
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(.white)
                            .lineLimit(2)
                        if !context.state.detailText.isEmpty {
                            Text(context.state.detailText)
                                .font(.caption2)
                                .foregroundStyle(.white.opacity(0.7))
                                .lineLimit(2)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 4)
                }

                DynamicIslandExpandedRegion(.bottom) {
                    if context.state.phase == .confirming, let cid = context.state.confirmId {
                        HStack(spacing: 8) {
                            Button(intent: ConfirmActionIntent(allow: false, confirmId: cid)) {
                                Text("하지 않기")
                                    .font(.caption.weight(.semibold))
                                    .frame(maxWidth: .infinity)
                            }
                            .tint(Color.gray.opacity(0.45))

                            Button(intent: ConfirmActionIntent(allow: true, confirmId: cid)) {
                                Text("허용")
                                    .font(.caption.weight(.semibold))
                                    .frame(maxWidth: .infinity)
                            }
                            .tint(Color(red: 0.94, green: 0.44, blue: 0.35))

                            Button(intent: StopDiveIntent()) {
                                Image(systemName: "stop.fill")
                                    .font(.caption.weight(.semibold))
                            }
                            .tint(Color.gray.opacity(0.45))
                            .accessibilityLabel("작업 멈추기")
                        }
                    } else if context.state.phase == .working || context.state.phase == .listening {
                        Button(intent: StopDiveIntent()) {
                            Label("멈춤", systemImage: "stop.fill")
                                .font(.caption.weight(.semibold))
                                .frame(maxWidth: .infinity)
                        }
                        .tint(Color(red: 0.94, green: 0.44, blue: 0.35))
                    }
                }
            } compactLeading: {
                PhaseDot(state: context.state)
            } compactTrailing: {
                Text(compactLabel(context.state))
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(phaseAccentColor(context.state.phase))
            } minimal: {
                PhaseDot(state: context.state)
            }
            .keylineTint(phaseAccentColor(context.state.phase))
        }
    }
}

private struct LockScreenBanner: View {
    let state: DiveActivityAttributes.ContentState

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                PhaseDot(state: state)
                Text("HeliumDive · \(phaseTitle(state.phase))")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.white.opacity(0.85))
                Spacer()
                if state.voiceOn {
                    Label("음성 켜짐", systemImage: "mic.fill")
                        .font(.caption2)
                        .foregroundStyle(Color(red: 0.42, green: 0.75, blue: 0.55))
                }
            }
            Text(state.statusText)
                .font(.subheadline.weight(.medium))
                .foregroundStyle(.white)
            if !state.detailText.isEmpty {
                Text(state.detailText)
                    .font(.caption)
                    .foregroundStyle(.white.opacity(0.7))
            }
            if state.phase == .confirming, let cid = state.confirmId {
                HStack(spacing: 8) {
                    Button(intent: ConfirmActionIntent(allow: false, confirmId: cid)) {
                        Text("하지 않기").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.bordered)
                    .tint(.gray)

                    Button(intent: ConfirmActionIntent(allow: true, confirmId: cid)) {
                        Text("허용").frame(maxWidth: .infinity)
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(Color(red: 0.94, green: 0.44, blue: 0.35))

                    Button(intent: StopDiveIntent()) {
                        Image(systemName: "stop.fill")
                    }
                    .buttonStyle(.bordered)
                    .tint(.gray)
                    .accessibilityLabel("작업 멈추기")
                }
            } else if state.phase == .working || state.phase == .listening {
                Button(intent: StopDiveIntent()) {
                    Label("멈춤", systemImage: "stop.fill").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .tint(Color(red: 0.94, green: 0.44, blue: 0.35))
            }
        }
        .padding(14)
    }
}

private struct PhaseDot: View {
    let state: DiveActivityAttributes.ContentState

    var body: some View {
        Circle()
            .fill(phaseAccentColor(state.phase))
            .frame(width: 10, height: 10)
    }
}

private func phaseAccentColor(_ phase: DiveActivityAttributes.ContentState.Phase) -> Color {
    switch phase {
    case .listening: return Color(red: 0.42, green: 0.75, blue: 0.55)
    case .working: return Color(red: 0.95, green: 0.72, blue: 0.29)
    case .confirming: return Color(red: 0.94, green: 0.44, blue: 0.35)
    case .done: return Color(red: 0.42, green: 0.75, blue: 0.55)
    case .error: return Color(red: 0.94, green: 0.44, blue: 0.35)
    case .idle, .stopped: return .gray
    }
}

private func phaseTitle(_ phase: DiveActivityAttributes.ContentState.Phase) -> String {
    switch phase {
    case .idle: return "대기"
    case .listening: return "듣는 중"
    case .working: return "작업 중"
    case .confirming: return "확인 필요"
    case .done: return "완료"
    case .stopped: return "멈춤"
    case .error: return "오류"
    }
}

private func compactLabel(_ state: DiveActivityAttributes.ContentState) -> String {
    switch state.phase {
    case .confirming: return "확인"
    case .working: return "실행"
    case .listening: return "음성"
    case .done: return "완료"
    case .stopped: return "중지"
    case .error: return "오류"
    case .idle: return "대기"
    }
}
