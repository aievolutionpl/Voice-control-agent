import FreefallClient
import FreefallCore
import SwiftUI

/// Model codes stay on the wire. Use one set of labels in all three views.
struct LivePicker: View {
    @ObservedObject var state: AppState

    var body: some View {
        Picker("Live model", selection: $state.liveProvider) {
            ForEach(LiveProviders.choices(including: state.liveProvider), id: \.self) { spec in
                Text(LiveProviders.title(spec)).tag(spec)
            }
        }
        .disabled(state.live)
        .onChange(of: state.liveProvider) { _, _ in state.liveNotice = nil }
    }
}

struct LivePreferences: View {
    @ObservedObject var state: AppState
    var body: some View {
        LivePicker(state: state)
        if LiveProviders.usesOpenAI(state.liveProvider) && !state.voiceOnly {
            Picker("Voice", selection: $state.liveVoice) {
                ForEach(LiveProviders.voices, id: \.self) { voice in
                    Text(voice.capitalized).tag(voice)
                }
            }
            .disabled(state.live)
        }
        Text(state.voiceOnly
             ? "Voice only. Review the last request as a draft before sending it as a desktop task."
             : "Live shares microphone audio and screen images. Your input mode determines whether it can act.")
            .font(T.callout).foregroundStyle(P.ink2).fixedSize(horizontal: false, vertical: true)
    }
}

/// Keep the original key until a replacement has been saved successfully.
struct KeychainField: View {
    @ObservedObject var state: AppState
    let account: String
    @State private var draft = ""
    @State private var replacing = false
    @State private var failed = false
    @State private var saved = false

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 8) {
                if saved && !replacing {
                    Label("\(account) saved in Keychain", systemImage: "checkmark.circle.fill")
                        .font(T.callout).foregroundStyle(P.ink2)
                    Spacer()
                    Button("Replace") { replacing = true }.buttonStyle(LinkButton())
                } else {
                    SecureField(account, text: $draft).textFieldStyle(.roundedBorder)
                        .accessibilityLabel("API key for \(account)").onSubmit(save)
                    Button("Save", action: save).disabled(trimmed.isEmpty)
                    if replacing {
                        Button("Cancel") { resetDraft() }.buttonStyle(LinkButton())
                    }
                }
            }
            .disabled(state.live)
            if failed {
                Text("Keychain could not save this key. Try again.").font(T.callout).foregroundStyle(P.cutaway)
            }
        }
        .onAppear { saved = KeychainStore.has(account: account) }
        .onDisappear { resetDraft() }
    }

    private var trimmed: String { draft.trimmingCharacters(in: .whitespacesAndNewlines) }
    private func resetDraft() {
        replacing = false
        failed = false
        draft = ""
    }
    private func save() {
        guard !trimmed.isEmpty, !state.live else { return }
        guard KeychainStore.save(trimmed, account: account) else {
            failed = true
            return
        }
        saved = true
        resetDraft()
        state.brainSettingsChanged()
    }
}

/// Voice level is read only by this small view, never by the entire popover.
struct InputWave: View {
    @ObservedObject var model: BuddyModel
    @Environment(\.accessibilityReduceMotion) var reduceMotion

    var body: some View {
        HStack(alignment: .center, spacing: 2) {
            ForEach(0..<7, id: \.self) { i in
                let gain = [5.0, 13.0, 8.0, 19.0, 14.0, 7.0, 10.0][i]
                Capsule().fill(P.canopy)
                    .frame(width: 3, height: 4 + gain * (reduceMotion ? 0.6 : model.micLevel))
            }
        }
        .frame(width: 34, height: 24)
        .accessibilityHidden(true)
    }
}
