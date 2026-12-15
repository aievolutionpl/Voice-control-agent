import FreefallClient
import FreefallCore
import SwiftUI

/// Settings: 700 x 520, sidebar + grouped forms.
struct SettingsView: View {
    enum Pane: String, CaseIterable, Identifiable {
        case general = "General", voice = "Voice", models = "Models", safety = "Safety", shortcuts = "Shortcuts", privacy = "Privacy", about = "About"
        var id: String { rawValue }
        var icon: (String, Color) {
            switch self {
            case .general: return ("gearshape.fill", .gray)
            case .voice: return ("mic.fill", P.canopy)
            case .models: return ("cpu", P.sky)
            case .safety: return ("shield.fill", P.hold)
            case .shortcuts: return ("command", .gray)
            case .privacy: return ("lock.fill", P.landed)
            case .about: return ("info", .gray)
            }
        }
    }

    @ObservedObject var state: AppState
    @State var pane: Pane? = .general
    @StateObject var perms = PermissionsModel()

    var body: some View {
        NavigationSplitView {
            List(Pane.allCases, selection: $pane) { p in
                Label {
                    Text(p.rawValue).font(T.body)
                } icon: {
                    Image(systemName: p.icon.0).font(.system(size: 10, weight: .semibold)).foregroundStyle(.white)
                        .frame(width: 20, height: 20)
                        .background(RoundedRectangle(cornerRadius: 5).fill(p.icon.1.opacity(0.85)))
                }
                .tag(p)
            }
            .navigationSplitViewColumnWidth(170)
        } detail: {
            Group {
                switch pane ?? .general {
                case .general: general
                case .models: models
                case .safety: safety
                case .privacy: privacy
                case .shortcuts: shortcuts
                case .voice: voice
                case .about: about
                }
            }
            .formStyle(.grouped)
            .toggleStyle(CanopySwitch())
            .safeAreaInset(edge: .top, spacing: 0) {
                Text((pane ?? .general).rawValue).font(T.title).foregroundStyle(P.ink)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 20).padding(.top, 14)
            }
        }
        .tint(P.canopy)
        .frame(width: 700, height: 520)
    }

    var general: some View {
        Form {
            Section(header: FormHeader("Behaviour")) {
                LabeledContent("Input mode") {
                    ModeSegments(mode: $state.mode, driveAllowed: state.driveConsent).frame(width: 250).disabled(state.live)
                }
                VStack(alignment: .leading, spacing: 2) {
                    HStack {
                        Text("Speed")
                        Spacer()
                        Text("Careful").font(T.caption).foregroundStyle(P.ink3)
                        Slider(value: $state.speed, in: 0...1, step: 0.5).frame(width: 150)
                        Text("Fast").font(T.caption).foregroundStyle(P.ink3)
                    }
                    Text("Next connection uses up to \(state.speed >= 1 ? 8 : state.speed <= 0 ? 2 : 4) fps. Fast and Live skip the cursor flight before each action.").font(T.callout).foregroundStyle(P.ink2)
                }
                Toggle("Show the buddy", isOn: $state.showBuddy)
                Toggle("Follow my cursor when idle", isOn: $state.followCursor)
            }
            safetySection
            brainSection.disabled(state.live)
        }
    }

    var safetySection: some View {
        Section(header: FormHeader("Safety")) {
            Toggle("Confirm before sending, deleting or paying", isOn: $state.confirmRisky)
            Stepper(value: $state.countdown, in: 1...10) {
                HStack { Text("Countdown"); Spacer(); Text("\(state.countdown) s").font(T.mono.monospacedDigit()).foregroundStyle(P.ink2) }
            }
            Toggle(isOn: $state.driveConsent) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Allow Drive mode")
                    Text("Drive uses your real mouse and keyboard. Press Esc twice to stop.").font(T.callout).foregroundStyle(P.ink2)
                }
            }
            LabeledContent("Stop") { Text("Esc twice with Input Monitoring").foregroundStyle(P.ink2) }
        }
    }

    var brainSection: some View {
        Section(header: FormHeader("Brain")) {
            LabeledContent("Brain") {
                HStack(spacing: 8) {
                    statusDot
                    TextField("", text: $state.brainURL).font(T.mono).textFieldStyle(.roundedBorder).frame(width: 230)
                    if case .unreachable = state.status { Button("Retry") { state.connect() } }
                }
            }
            if let note = state.brainNote {
                Text(note).font(T.callout).foregroundStyle(P.ink2).textSelection(.enabled)
            }
            Toggle(isOn: $state.autoStartBrain) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Start the brain automatically")
                    Text("When the local server is offline, the app can start it with your selected model and keys.")
                        .font(T.callout).foregroundStyle(P.ink2)
                }
            }
            LabeledContent("Desktop model") {
                HStack {
                    Picker("", selection: Binding(get: { state.provider }, set: { name in
                        state.provider = name
                        state.model = BrainLaunch.provider(named: name).defaultModel
                        state.brainSettingsChanged()
                    })) {
                        ForEach(BrainLaunch.providers, id: \.name) { Text($0.name).tag($0.name) }
                    }.labelsHidden().frame(width: 110)
                    DesktopPresets(state: state)
                }
            }
            LabeledContent("Model ID") {
                TextField("Model ID", text: $state.model).font(T.mono).textFieldStyle(.roundedBorder)
                    .frame(width: 250).disabled(BrainLaunch.provider(named: state.provider).scripted)
                    .onSubmit { state.brainSettingsChanged() }
            }
            if !DesktopPreset.choices(for: state.provider).isEmpty {
                Text("Model access and pricing depend on your API account. Presets apply to the local server started by this app.")
                    .font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }

    var statusDot: some View {
        let (text, color): (String, Color) = {
            switch state.status {
            case .connected: return ("Connected", P.landed)
            case .connecting: return ("Connecting", P.hold)
            case .unreachable: return ("Not reachable", P.cutaway)
            case .off: return ("Not connected", P.ink3)
            }
        }()
        return HStack(spacing: 5) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(text).font(T.caption).foregroundStyle(P.ink2)
        }
    }

    @State var keyAccount = "OPENAI_API_KEY"

    var models: some View {
        Form {
            brainSection
            Section(header: FormHeader("API keys")) {
                Picker("Key", selection: $keyAccount) {
                    ForEach(BrainLaunch.keyAccounts, id: \.self) { Text($0).font(T.mono) }
                }
                KeychainField(state: state, account: keyAccount).id(keyAccount)
                Text("Keys are stored in your login Keychain and passed to the local server when it starts. External servers use their own credentials.")
                    .font(T.callout).foregroundStyle(P.ink2)
            }
        }
        .disabled(state.live)
    }

    var safety: some View { Form { safetySection } }

    var privacy: some View {
        Form {
            Section(header: FormHeader("What the model sees")) {
                Toggle("Let the model see Freefall", isOn: $state.letModelSeeFreefall)
                Text("Off: the buddy, pills and popover are hidden from screen capture.").font(T.callout).foregroundStyle(P.ink2)
            }
            Section(header: FormHeader("Permissions")) {
                permissionRow("Screen Recording", perms.screen, "Privacy_ScreenCapture")
                permissionRow("Accessibility", perms.accessibility, "Privacy_Accessibility")
                permissionRow("Input Monitoring", perms.input, "Privacy_ListenEvent")
                permissionRow("Microphone", perms.microphone, "Privacy_Microphone")
            }
        }
        .onAppear { perms.poll() }
        .onDisappear { perms.timer?.invalidate() }
    }

    func permissionRow(_ name: String, _ ok: Bool, _ pane: String) -> some View {
        LabeledContent(name) {
            HStack {
                Image(systemName: ok ? "checkmark.circle.fill" : "circle").foregroundStyle(ok ? P.landed : P.ink3)
                Button(ok ? "Manage" : "Allow") { PermissionsModel.request(pane) }.accessibilityLabel("Manage \(name)")
            }
        }
    }

    var shortcuts: some View {
        Form {
            Section(header: FormHeader("Keys")) {
                LabeledContent("Push to talk") { Keycap(text: "⌃Space") }
                LabeledContent("Stop everything") { Keycap(text: "Esc Esc") }
                LabeledContent("Confirm / cancel") { HStack { Keycap(text: "Return"); Keycap(text: "Esc") } }
            }
        }
    }

    var voice: some View {
        Form {
            Section(header: FormHeader("Live conversation")) {
                LivePreferences(state: state)
                let account = LiveProviders.keyAccount(state.liveProvider)
                KeychainField(state: state, account: account).id(account)
                Text("Live requires API access. ChatGPT subscriptions do not pay for API audio. Use headphones to avoid echo.")
                    .font(T.callout).foregroundStyle(P.ink2)
            }
            Section(header: FormHeader("Push to talk")) {
                LabeledContent("Microphone") { Text("System default").foregroundStyle(P.ink2) }
                LabeledContent("Format") { Text("24 kHz mono, 20 ms chunks").font(T.mono).foregroundStyle(P.ink2) }
                Text("Hold Control–Space to dictate a task. The server uses OpenAI transcription by default. In Live, the microphone streams until you mute or stop.")
                    .font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }

    var about: some View {
        Form {
            Section {
                HStack(spacing: 12) {
                    DropMark(size: 36)
                    VStack(alignment: .leading) {
                        Text("Voice-control-agent").font(T.title)
                        Text("Version \(Freefall.version). Open source, model-agnostic.").font(T.callout).foregroundStyle(P.ink2)
                    }
                }
            }
        }
    }
}
