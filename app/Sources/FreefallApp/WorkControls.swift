import AppKit
import FreefallClient
import FreefallCore
import SwiftUI

struct DesktopPresets: View {
    @ObservedObject var state: AppState

    var body: some View {
        let choices = DesktopPreset.choices(for: state.provider)
        if !choices.isEmpty {
            Menu("Presets") {
                ForEach(choices) { choice in
                    Button {
                        guard choice.id != state.model else { return }
                        state.model = choice.id
                        state.demo = .idle
                        state.brainSettingsChanged()
                    } label: {
                        if choice.id == state.model {
                            Label(choice.title, systemImage: "checkmark")
                        } else {
                            Text(choice.title)
                        }
                    }
                }
            }
            .fixedSize()
            .disabled(!state.canPrepareTask)
            .accessibilityLabel("Desktop model presets for \(state.provider)")
            .help("Choose a desktop model. Availability and pricing depend on your API account.")
        }
    }
}

struct WorkControls: View {
    @ObservedObject var state: AppState
    let focusDraft: () -> Void
    @State private var runningApps: [DesktopTarget] = []

    var body: some View {
        HStack(spacing: 8) {
            Menu {
                ForEach(DesktopWorkflow.choices) { workflow in
                    Button {
                        state.loadWorkflow(workflow)
                        focusDraft()
                    } label: {
                        Label(workflow.title, systemImage: workflow.symbol)
                    }
                }
            } label: {
                Label("Workflows", systemImage: "square.grid.2x2")
            }
            .fixedSize()
            .help("Load an editable draft in Dry-run. Nothing runs until you submit it.")
            Menu {
                Button("Main display") { state.selectTarget(nil) }
                Divider()
                ForEach(runningApps) { app in
                    Button { state.selectTarget(app) } label: {
                        if app == state.target {
                            Label(app.name, systemImage: "checkmark")
                        } else {
                            Text(app.name)
                        }
                    }
                }
                Divider()
                Button("Refresh apps") { refreshApps() }
            } label: {
                Label(state.target?.name ?? "Main display", systemImage: state.target == nil ? "display" : "macwindow")
                    .lineLimit(1).truncationMode(.tail)
            }
            .accessibilityLabel("Target app")
            .accessibilityValue(state.target?.name ?? "Main display")
            .help("Share one app’s windows until you quit. Selecting a target returns to Dry-run.")
        }
        .disabled(!state.canPrepareTask)
        .onAppear { refreshApps() }
    }

    private func refreshApps() {
        let own = ProcessInfo.processInfo.processIdentifier
        runningApps = NSWorkspace.shared.runningApplications.compactMap { app -> DesktopTarget? in
            guard app.activationPolicy == .regular, !app.isTerminated, app.processIdentifier != own,
                  let name = app.localizedName, !name.isEmpty,
                  let bundleID = app.bundleIdentifier, !bundleID.isEmpty,
                  let identity = ProcessIdentity.of(app.processIdentifier) else { return nil }
            return DesktopTarget(name: name, bundleID: bundleID, identity: identity)
        }.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }
}
