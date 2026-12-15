import FreefallClient
import FreefallCore
import SwiftUI

/// Menu-bar popover: ask, pick a mode, watch the steps. Width 360.
struct PopoverView: View {
    @ObservedObject var state: AppState
    var openSettings: () -> Void = {}
    var openHistory: () -> Void = {}
    @FocusState var askFocused: Bool
    @State var checkingLive = false
    @State private var approvedPlanner: String?
    @Environment(\.accessibilityReduceMotion) var reduceMotion

    var body: some View {
        VStack(spacing: 0) {
            header.padding(.horizontal, 14).padding(.top, 12).padding(.bottom, 10)
            if let note = state.brainNote, state.status != .connected {
                brainProblem(note).padding(.horizontal, 14).padding(.bottom, 10)
            }
            if !state.live && !checkingLive {
                askField.padding(.horizontal, 14)
                    .disabled(state.submittingDictation || state.demo == .running)
                WorkControls(state: state) { askFocused = true }
                    .padding(.horizontal, 14).padding(.top, 9)
            }
            if state.submittingDictation {
                HStack {
                    Text("Waiting to send dictation").font(T.callout)
                    Spacer()
                    Button("Cancel") { state.stop() }.buttonStyle(LinkButton(color: P.cutaway))
                }.padding(.horizontal, 14).padding(.top, 8)
            }
            mode.padding(.horizontal, 14).padding(.top, 12).padding(.bottom, 12)
            if let t = state.current {
                Divider().overlay(P.hairline)
                now(t).padding(14)
            }
            if !state.live && !checkingLive && state.current == nil {
                Divider().overlay(P.hairline)
                recent.padding(14)
            }
            Divider().overlay(P.hairline)
            footer.padding(.horizontal, 14).padding(.vertical, 9)
        }
        .frame(width: 366)
        .onDisappear {
            checkingLive = false
            approvedPlanner = nil
        }
        .onChange(of: state.liveProvider) { _, _ in approvedPlanner = nil }
        .onChange(of: state.providerSpec) { _, _ in approvedPlanner = nil }
        .animation(reduceMotion ? nil : Theme.Motion.snappy, value: state.live)
        .animation(reduceMotion ? nil : Theme.Motion.snappy, value: checkingLive)
        .background(P.surface.opacity(Theme.Accessibility.reduceTransparency ? 1 : 0))
    }

    var statusText: (String, Color) {
        if state.listening { return ("Dictating", P.canopy) }
        if state.live { return (state.liveDetail ?? "Live", state.liveMuted ? P.hold : P.landed) }
        switch state.status {
        case .off: return ("Standby", P.ink3)
        case .connecting: return ("Connecting", P.hold)
        case .unreachable: return ("Not reachable", P.cutaway)
        case .connected:
            let s = state.label
            return s == .idle ? ("Ready", P.landed) : (s.word, s.dot)
        }
    }

    /// Why the brain is not there, in plain words, with a retry.
    func brainProblem(_ note: String) -> some View {
        let failed: Bool = { if case .unreachable = state.status { return true }; return false }()
        return HStack(alignment: .top, spacing: 8) {
            if failed {
                Image(systemName: "exclamationmark.triangle.fill").font(.system(size: 11)).foregroundStyle(P.cutaway)
            } else {
                ProgressView().controlSize(.mini)
            }
            Text(note).font(T.callout).foregroundStyle(P.ink2).fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
            Spacer(minLength: 0)
            if failed { Button("Retry") { state.connect() }.buttonStyle(LinkButton()) }
        }
        .accessibilityElement(children: .combine)
    }

    var header: some View {
        HStack(spacing: 8) {
            DropMark(size: 16)
            Text("Voice-control-agent").font(T.headline).foregroundStyle(P.ink)
            Spacer()
            HStack(spacing: 5) {
                Circle().fill(statusText.1).frame(width: 6, height: 6)
                Text(statusText.0).font(T.caption).foregroundStyle(P.ink2)
            }
            .accessibilityElement(children: .combine)
            Button(action: openSettings) {
                Image(systemName: "gearshape").font(.system(size: 13)).foregroundStyle(P.ink2).frame(width: 24, height: 24)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Settings")
        }
    }

    var askField: some View {
        HStack(spacing: 8) {
            Button { state.listening ? state.stopListening() : state.startListening() } label: {
                ZStack {
                    Circle().fill(state.listening ? P.canopy : Color.clear)
                    Circle().stroke(state.listening ? Color.clear : P.canopy, lineWidth: 1.2)
                    Image(systemName: "mic.fill").font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(state.listening ? .white : P.canopy)
                }
                .frame(width: 28, height: 28)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(state.listening ? "Stop listening" : "Talk")
            TextField("Describe a desktop task", text: $state.draft, axis: .vertical)
                .lineLimit(1...5)
                .textFieldStyle(.plain)
                .font(T.body)
                .foregroundStyle(P.ink)
                .focused($askFocused)
                .onSubmit { state.ask(state.draft) }
            if state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                Keycap(text: "⌃Space")
            } else {
                Button(state.effectiveMode == .dryRun ? "Preview" : "Run") { state.ask(state.draft) }
                    .buttonStyle(PrimaryButton())
                    .disabled(state.listening)
                    .accessibilityLabel("Submit task in \(state.effectiveMode.title)")
            }
        }
        .padding(.leading, 6)
        .padding(.trailing, 8)
        .padding(.vertical, 6)
        .frame(minHeight: 40)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.field).fill(P.surfaceSunken))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.field).stroke(askFocused ? P.canopy.opacity(0.6) : P.hairline, lineWidth: askFocused ? 1.5 : 0.5))
    }

    var sharing: String {
        state.target.map { "\($0.name) windows" } ?? "main display"
    }

    var plannerApproval: some View {
        Toggle(isOn: Binding(
            get: { approvedPlanner == state.providerSpec },
            set: { approvedPlanner = $0 ? state.providerSpec : nil }
        )) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Use desktop model for complex tasks").font(T.callout)
                Text("\(state.providerSpec) may receive screenshots and task text. Additional charges may apply.")
                    .font(T.caption).foregroundStyle(P.ink2)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .toggleStyle(.checkbox)
    }

    var livePanel: some View {
        VStack(alignment: .leading, spacing: 9) {
            if state.live {
                HStack(spacing: 8) {
                    InputWave(model: state.overlay.model)
                    Text(LiveProviders.title(state.liveProvider)).font(T.headline)
                    Spacer()
                    Button(state.liveMuted ? "Unmute" : "Mute") { state.toggleMute() }
                        .buttonStyle(LinkButton()).disabled(state.session?.liveReady != true)
                    Button("Stop") { state.stop() }.buttonStyle(LinkButton(color: P.cutaway))
                }
                if state.session?.canInterrupt == false {
                    Text("Use Stop here. Double Esc requires Input Monitoring.")
                        .font(T.caption).foregroundStyle(P.ink2)
                }
                if state.voiceOnly {
                    if !state.voiceDraft.isEmpty {
                        Text(state.voiceDraft).font(T.body).lineLimit(3)
                        Button("Review draft") {
                            state.reviewDraft()
                            askFocused = true
                        }.buttonStyle(SecondaryButton())
                    } else {
                        Text("Voice only. Speak to compose a task draft.").font(T.callout).foregroundStyle(P.ink2)
                    }
                } else {
                    Text("Sharing \(sharing) · \(state.effectiveMode.title)").font(T.callout).foregroundStyle(P.ink2)
                    if let planner = state.livePlanner {
                        Text("Desktop model · \(planner)").font(T.caption).foregroundStyle(P.ink2)
                    }
                }
            } else {
                HStack(spacing: 6) {
                    Image(systemName: "waveform").foregroundStyle(P.canopy).accessibilityHidden(true)
                    LivePicker(state: state).labelsHidden()
                    Spacer(minLength: 0)
                    Button(checkingLive ? "Cancel" : "Live") {
                        approvedPlanner = nil
                        checkingLive.toggle()
                    }
                    .buttonStyle(SecondaryButton())
                    .disabled(!checkingLive && !state.canPrepareTask)
                }
                Text(state.voiceOnly ? "Voice only · Review requests as drafts" : "Voice + screen · \(state.effectiveMode.title)")
                    .font(T.callout).foregroundStyle(P.ink2)
                if checkingLive {
                    Text(state.voiceOnly
                         ? "Send continuous microphone audio to OpenAI until you stop. No screen or app control. API charges apply."
                         : "Share your microphone and \(sharing) until Stop. Your provider and configured checks can receive context. API charges apply.")
                        .fixedSize(horizontal: false, vertical: true)
                        .font(T.callout).foregroundStyle(P.ink)
                    if !state.voiceOnly && !BrainLaunch.provider(named: state.provider).scripted {
                        plannerApproval
                    }
                    Button(state.voiceOnly ? "Start conversation" : "Start Live · \(state.effectiveMode.title)") {
                        checkingLive = false
                        state.startLive(planner: approvedPlanner)
                        approvedPlanner = nil
                    }
                    .buttonStyle(PrimaryButton())
                    .disabled(!state.canPrepareTask)
                }
                if let notice = state.liveNotice {
                    Text(notice).font(T.callout).foregroundStyle(P.cutaway)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(11)
        .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
    }

    var mode: some View {
        VStack(alignment: .leading, spacing: 8) {
            livePanel
            if !state.live {
                ModeSegments(mode: $state.mode, driveAllowed: state.driveConsent)
                Text(BrainLaunch.provider(named: state.provider).scripted
                     ? "Desktop Demo runs in Dry-run. Nothing is clicked."
                     : state.mode == .drive && state.target != nil
                        ? "Drive uses your mouse. Keep the selected app in front for typing."
                        : state.mode.note).font(T.callout).foregroundStyle(P.ink2)
            }
        }
    }

    func now(_ t: TaskRecord) -> some View {
        TimelineView(.periodic(from: .now, by: 0.25)) { ctx in
            VStack(alignment: .leading, spacing: 8) {
                SectionHeader(text: "Now")
                VStack(alignment: .leading, spacing: 0) {
                    HStack {
                        Text(t.title).font(T.headline).foregroundStyle(P.ink).lineLimit(1)
                        Spacer()
                        Text(elapsed(t.duration)).font(T.mono.monospacedDigit()).foregroundStyle(P.ink2)
                        Button { state.stop() } label: {
                            HStack(spacing: 4) {
                                RoundedRectangle(cornerRadius: 1.5).fill(P.cutaway).frame(width: 7, height: 7)
                                Text("Stop").font(T.label).foregroundStyle(P.ink)
                            }
                            .padding(.horizontal, 7).frame(height: 22)
                            .background(Capsule().fill(P.surface))
                            .overlay(Capsule().stroke(P.hairlineStrong, lineWidth: 0.5))
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Stop task")
                    }
                    .padding(.bottom, 8)
                    ZStack(alignment: .topLeading) {
                        Rectangle().fill(P.hairlineStrong).frame(width: 1).padding(.leading, 7.5).padding(.vertical, 8)
                        VStack(alignment: .leading, spacing: 0) {
                            ForEach(t.steps) { s in
                                stepRow(s, time: ctx.date.timeIntervalSinceReferenceDate)
                                    .transition(.move(edge: .top).combined(with: .opacity))
                            }
                        }
                    }
                }
                .padding(10)
                .background(RoundedRectangle(cornerRadius: Theme.Radius.card).fill(P.surfaceSunken))
                .animation(Theme.Motion.soft, value: t.steps)
            }
        }
    }

    func stepRow(_ s: Step, time: Double) -> some View {
        HStack(spacing: 8) {
            StepGlyph(status: s.status, time: time).background(Circle().fill(P.surfaceSunken))
            Text(s.text).font(s.status == .active || s.status == .waiting ? T.headline : T.body)
                .foregroundStyle(s.status == .todo ? P.ink3 : P.ink).lineLimit(1)
            Spacer()
            if s.status == .waiting {
                Text("in \(state.countdown) s").font(T.mono).foregroundStyle(P.hold)
            } else if s.totalMs > 0 {
                Text(String(format: "%.1f s", s.totalMs / 1000)).font(T.mono.monospacedDigit()).foregroundStyle(P.ink3)
            }
        }
        .frame(height: 24)
        .accessibilityElement(children: .combine)
        .accessibilityValue("\(s.status.rawValue), \(String(format: "%.1f", s.totalMs / 1000)) seconds")
    }

    var recent: some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionHeader(text: "Recent", trailing: AnyView(Button("See all", action: openHistory).buttonStyle(LinkButton())))
            if state.recent.isEmpty {
                Text("Nothing yet. Ask for something above.").font(T.callout).foregroundStyle(P.ink2).frame(height: 26)
            }
            ForEach(state.recent) { t in
                HStack(spacing: 8) {
                    StepGlyph(status: t.landed ? .done : .failed)
                    Text(t.title).font(T.body).foregroundStyle(P.ink).lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Text(formatDuration(t.duration)).font(T.mono.monospacedDigit()).foregroundStyle(P.ink3)
                    Text(ago(t.started)).font(T.caption).foregroundStyle(P.ink3).frame(width: 34, alignment: .trailing)
                }
                .frame(height: 26)
                .accessibilityElement(children: .combine)
            }
        }
    }

    var footer: some View {
        HStack(spacing: 14) {
            Button("History", action: openHistory).buttonStyle(LinkButton())
            Button("Settings", action: openSettings).buttonStyle(LinkButton())
            Spacer()
            Button("Quit") { NSApp.terminate(nil) }.buttonStyle(LinkButton())
        }
    }

    func elapsed(_ s: Double) -> String { String(format: "%d:%02d", Int(s) / 60, Int(s) % 60) }

    func ago(_ d: Date) -> String {
        let s = Date().timeIntervalSince(d)
        if s < 3600 { return "\(max(1, Int(s / 60))) m" }
        if s < 86400 { return "\(Int(s / 3600)) h" }
        let f = DateFormatter()
        f.dateFormat = "EEE"
        return f.string(from: d)
    }
}
