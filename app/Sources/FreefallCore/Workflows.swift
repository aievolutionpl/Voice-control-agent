import Foundation

/// Desktop models use provider-specific IDs. Changing Live voice has no effect on this list.
public struct DesktopPreset: Identifiable, Equatable, Sendable {
    public let title: String
    public let id: String

    public static func choices(for providerName: String) -> [Self] {
        let provider = BrainLaunch.provider(named: providerName)
        guard ["openai", "openrouter"].contains(provider.vendor) else { return [] }
        let router = provider.vendor == "openrouter"
        let prefix = router ? "openai/" : ""
        var models = [
            Self(title: "GPT-6.3 Astra", id: prefix + "gpt-6.3-astra"),
            Self(title: "GPT-6.2 Sol", id: prefix + "gpt-6.2-sol"),
            Self(title: "GPT-6.1 Terra", id: prefix + "gpt-6.1-terra"),
            Self(title: "GPT-6 Luna", id: prefix + "gpt-6-luna"),
        ]
        if router {
            models.append(Self(title: "Gemini 3.1 Flash Lite", id: provider.defaultModel))
        }
        return models
    }
}

/// These are editable prompts. Choosing a workflow never starts capture,
/// changes the target, or sends a request to a model.
public struct DesktopWorkflow: Identifiable, Equatable, Sendable {
    public let title: String
    public let symbol: String
    public let prompt: String
    public var id: String { title }

    public static let choices = [
        Self(title: "Photoshop · Retouch layer", symbol: "square.3.layers.3d",
             prompt: "In Photoshop, duplicate the selected layer, name the copy Retouch and keep it selected. Leave the original intact. Stop before saving."),
        Self(title: "Photoshop · Preview contrast", symbol: "circle.lefthalf.filled",
             prompt: "In Photoshop, add a Curves adjustment layer and preview a subtle contrast boost. Keep all layers editable. Stop before saving."),
        Self(title: "CapCut · Mark a cut", symbol: "film",
             prompt: "In CapCut, pause the current video and add a marker at the playhead. Leave all clips intact. Stop before exporting."),
        Self(title: "CapCut · Review captions", symbol: "captions.bubble",
             prompt: "In CapCut, find the visible captions and suggest fixes for spelling and line breaks. Keep the timeline unchanged."),
        Self(title: "Browser · Compare options", symbol: "globe",
             prompt: "Compare the options on the current browser page by price and features. Summarize the differences. Stay on this page and leave forms untouched."),
        Self(title: "Finder · Sort by size", symbol: "folder",
             prompt: "In the open Finder folder, switch to list view and sort by size, largest first. Leave files in place."),
        Self(title: "Current app · Explain controls", symbol: "macwindow",
             prompt: "Explain the visible controls in this app and suggest a keyboard shortcut for the current task. Leave everything unchanged."),
    ]
}
