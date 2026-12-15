import FreefallClient
import FreefallCore
import SwiftUI

/// New installations start in Dry-run. Choosing a voice never opens the mic.
struct OnboardingView: View {
    enum Page: Int, CaseIterable {
        case screen, model, tryIt, sayHi
        var title: String {
            switch self {
            case .screen: return "What can your agent access?"
            case .model: return "Choose a desktop model"
            case .tryIt: return "Preview your first task"
            case .sayHi: return "Choose how to talk"
            }
        }
    }

    @ObservedObject var state: AppState
    @StateObject var perms = PermissionsModel()
    @State var page: Page = .screen
    var finish: () -> Void = {}
    @Environment(\.accessibilityReduceMotion) var reduceMotion

    var body: some View {
        VStack(spacing: 0) {
            WelcomeStage(page: page).frame(height: 156)
            VStack(alignment: .leading, spacing: 12) {
                progress
                Text(page.title).font(T.display).tracking(-0.4).foregroundStyle(P.ink)
                    .accessibilityAddTraits(.isHeader)
                content
                Spacer(minLength: 0)
                navigation
            }
            .padding(.horizontal, 30)
            .padding(.top, 18)
            .padding(.bottom, 22)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .frame(width: 560, height: 524)
        .background(P.surface)
        .ignoresSafeArea()
        .animation(reduceMotion ? nil : Theme.Motion.snappy, value: page)
        .onAppear { perms.poll() }
        .onDisappear { perms.timer?.invalidate() }
    }

    var progress: some View {
        HStack(spacing: 10) {
            HStack(spacing: 4) {
                ForEach(Page.allCases, id: \.self) { p in
                    Capsule()
                        .fill(p.rawValue <= page.rawValue ? P.canopy : P.hairlineStrong)
                        .frame(width: p == page ? 28 : 16, height: 4)
                }
            }
            Text("Step \(page.rawValue + 1) of \(Page.allCases.count)").font(T.caption).foregroundStyle(P.ink2)
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder var content: some View {
        switch page {
        case .screen:
            Text("Grant only what you need. Voice-only chat needs just the microphone.")
                .font(T.body).foregroundStyle(P.ink2)
            VStack(spacing: 8) {
                permission("Microphone", "Dictation and Live voice", "Privacy_Microphone", perms.microphone)
                permission("Screen Recording", "Screen tasks and visual previews", "Privacy_ScreenCapture", perms.screen)
                permission("Accessibility", "Interact with apps and controls", "Privacy_Accessibility", perms.accessibility)
                permission("Input Monitoring", "Detect double Esc and user takeover", "Privacy_ListenEvent", perms.input)
            }
        case .model:
            modelPicker
        case .tryIt:
            tryIt
        case .sayHi:
            LivePreferences(state: state)
            let account = LiveProviders.keyAccount(state.liveProvider)
            KeychainField(state: state, account: account).id(account)
            Text("API charges apply. Start Live from the menu bar when ready. Use headphones to reduce echo.")
                .font(T.callout).foregroundStyle(P.ink2)
        }
    }

    func permission(_ name: String, _ detail: String, _ pane: String, _ granted: Bool) -> some View {
        HStack(spacing: 10) {
            Image(systemName: granted ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(granted ? P.landed : P.ink3)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(name).font(T.headline).foregroundStyle(P.ink)
                Text(detail).font(T.caption).foregroundStyle(P.ink2)
            }
            Spacer()
            if granted {
                Text("Allowed").font(T.label).foregroundStyle(P.landed)
            } else {
                Button("Allow") { PermissionsModel.request(pane) }
                    .buttonStyle(SecondaryButton()).accessibilityLabel("Allow \(name)")
            }
        }
        .frame(height: 36)
    }

    var navigation: some View {
        HStack(spacing: 12) {
            if page != .screen {
                Button("Back") { page = Page(rawValue: page.rawValue - 1) ?? .screen }
                    .buttonStyle(SecondaryButton())
            }
            if page == .screen {
                Button("Set up voice only") {
                    state.liveProvider = LiveProviders.gptLive
                    page = .sayHi
                }
                .buttonStyle(LinkButton())
            }
            Spacer()
            Button(page == .sayHi ? "Open menu bar" : page == .tryIt && state.demo == .idle ? "Skip preview" : "Continue") {
                if let next = Page(rawValue: page.rawValue + 1) {
                    page = next
                } else {
                    state.defaults.set(state.liveProvider, forKey: "liveProvider")
                    state.onboarded = true
                    finish()
                }
            }
            .buttonStyle(PrimaryButton())
        }
        .disabled(state.demo == .running)
    }

    var chosen: BrainLaunch.Provider { BrainLaunch.provider(named: state.provider) }

    @ViewBuilder var modelPicker: some View {
        Text("Use Demo for a scripted preview or connect a vision model. Live voice has its own settings in the last step.")
            .font(T.body).foregroundStyle(P.ink2).fixedSize(horizontal: false, vertical: true)
        HStack(spacing: 8) {
            Picker("Provider", selection: Binding(get: { chosen.name }, set: { name in
                state.provider = name
                state.model = BrainLaunch.provider(named: name).defaultModel
            })) {
                ForEach(BrainLaunch.providers, id: \.name) { Text($0.name).tag($0.name) }
            }
            .labelsHidden().frame(width: 136)
            TextField("Model", text: $state.model).font(T.mono).textFieldStyle(.roundedBorder)
                .disabled(chosen.scripted)
            DesktopPresets(state: state)
        }
        if let account = chosen.keyAccount {
            KeychainField(state: state, account: account).id(account)
        }
        Text(chosen.keyHint).font(T.caption).foregroundStyle(P.ink2)
        if !chosen.scripted {
            Button("Use Demo without an API key") {
                state.provider = "Demo"
                state.model = "demo"
            }.buttonStyle(SecondaryButton())
        }
    }

    @ViewBuilder var tryIt: some View {
        Text(chosen.scripted
             ? "Demo rehearses a fixed task. The desktop client captures the screen for the local session."
             : "This preview shares the screen with your model. Close private windows first. Provider charges may apply.")
            .font(T.body).foregroundStyle(P.ink2).fixedSize(horizontal: false, vertical: true)
        Text(state.providerSpec).font(T.mono).foregroundStyle(P.ink).lineLimit(1)
        HStack(spacing: 8) {
            switch state.demo {
            case .idle:
                Label("No clicks or keystrokes will be sent.", systemImage: "eye")
            case .running:
                ProgressView().controlSize(.small)
                Text(state.brainNote ?? (state.status == .connected ? "Planning on your screen" : "Connecting"))
            case .done(let count, let said):
                Image(systemName: "checkmark.circle.fill").foregroundStyle(P.landed)
                Text("Planned \(count) steps. No input sent. \(said)").lineLimit(3)
            case .failed(let why):
                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(P.cutaway)
                Text(why).lineLimit(3).textSelection(.enabled)
            }
        }
        .font(T.callout).foregroundStyle(P.ink2)
        if state.demo == .running {
            Button("Stop preview") { state.stopDemo() }.buttonStyle(SecondaryButton())
        } else if perms.screen {
            Button("Run preview") { state.runDemo() }.buttonStyle(SecondaryButton())
        } else {
            Button("Allow Screen Recording") { PermissionsModel.request("Privacy_ScreenCapture") }
                .buttonStyle(SecondaryButton())
        }
    }
}

/// Animate only this small illustration. The waveform represents the tour,
/// never microphone activity. A static frame is used with Reduce Motion.
private struct WelcomeStage: View {
    let page: OnboardingView.Page
    @Environment(\.accessibilityReduceMotion) var reduceMotion

    var body: some View {
        ZStack {
            LinearGradient(colors: [P.stratos, Color(red: 0.10, green: 0.22, blue: 0.44)],
                           startPoint: .topLeading, endPoint: .bottomTrailing)
            TimelineView(.animation(minimumInterval: 1.0 / 24, paused: reduceMotion)) { context in
                let t = reduceMotion ? 0.0 : context.date.timeIntervalSinceReferenceDate
                ZStack {
                    Canvas { canvas, size in
                        let center = size.width / 2
                        for i in -25...25 {
                            let d = Double(abs(i))
                            let wave = sin(t * 3 - d * 0.6)
                            let h = CGFloat(3 + (1 + wave) * max(0, 21 - d * 0.8))
                            let rect = CGRect(x: center + CGFloat(i) * 10 - 2, y: size.height * 0.56 - h / 2,
                                              width: 4, height: h)
                            canvas.fill(Path(roundedRect: rect, cornerRadius: 2), with: .color(.cyan.opacity(0.48)))
                        }
                    }
                    BuddyView(state: page == .sayHi ? .listening : .idle, micLevel: 0.35, time: t, breath: sin(t * 2))
                        .scaleEffect(2.1).offset(y: 8)
                    BuddyView(state: .working).scaleEffect(0.85)
                        .offset(x: -126, y: 23 + 6 * sin(t * 1.6))
                    BuddyView(state: .thinking, time: t).scaleEffect(0.9)
                        .offset(x: 113, y: -15 + 7 * cos(t * 1.8))
                }
            }
            .accessibilityHidden(true)
            Text("Voice-control-agent").font(T.title).foregroundStyle(.white)
                .frame(maxHeight: .infinity, alignment: .top).padding(.top, 20)
        }
        .clipped()
    }
}
