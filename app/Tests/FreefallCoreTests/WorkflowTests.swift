import Testing
@testable import FreefallCore

@Suite struct WorkflowTests {
    @Test func desktopPresetsKeepProviderIDsAndDefaults() throws {
        for provider in ["OpenAI", "OpenRouter"] {
            let presets = DesktopPreset.choices(for: provider)
            let astra = try #require(presets.first { $0.title == "GPT-6.3 Astra" })
            let spec = BrainLaunch.spec(provider: provider, model: astra.id)
            #expect(spec == (provider == "OpenAI" ? "openai:gpt-6.3-astra" : "openrouter:openai/gpt-6.3-astra"))
            let original = BrainLaunch.provider(named: provider).defaultModel
            #expect(original != astra.id)
            #expect(presets.contains { $0.id == original })
            #expect(Set(presets.map(\.id)).count == presets.count)
        }
        #expect(DesktopPreset.choices(for: "Demo").isEmpty)
        #expect(DesktopPreset.choices(for: "Local").isEmpty)
    }

    @Test func plannerOptInIsOnlySentForScreenAwareLive() throws {
        let spec = "openrouter:openai/gpt-6.3-astra"
        for live in [LiveProviders.gpt, LiveProviders.gptMini, LiveProviders.appDefault] {
            let start = LiveStart(provider: live, planner: spec)
            #expect(try JSONValue.from(start) == ["provider": .string(live), "planner": .string(spec)])
            #expect(try JSONValue.from(LiveStart(provider: live)) == ["provider": .string(live)])
        }
        #expect(LiveStart(provider: LiveProviders.gptLive, planner: spec).planner == nil)
        #expect(LiveStart(provider: LiveProviders.gpt, planner: "fake:demo").planner == nil)
        #expect(LiveStart(provider: LiveProviders.gpt, planner: "openai:").planner == nil)
        #expect(LiveStart(provider: "openai-live", planner: spec).planner == nil)
        #expect(LiveStart(provider: "fake:dev", planner: spec).planner == nil)
        #expect(LiveStart(planner: spec).planner == nil)
    }

    @Test func workflowsOfferDistinctEditablePrompts() {
        let choices = DesktopWorkflow.choices
        #expect(Set(choices.map(\.id)).count == choices.count)
        for app in ["Photoshop", "CapCut", "Browser", "Finder"] {
            #expect(choices.contains { $0.title.hasPrefix(app) })
        }
        for workflow in choices {
            #expect(!workflow.symbol.isEmpty)
            #expect(!workflow.prompt.isEmpty)
            #expect(workflow.prompt.count < 200)
        }
    }
}
