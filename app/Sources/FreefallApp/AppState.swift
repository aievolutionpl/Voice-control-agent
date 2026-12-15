import AppKit
import AVFoundation
import Combine
import FreefallClient
import FreefallCore
import Security

/// One executed line and its six clocks (ms), for the popover and History.
struct Step: Identifiable, Codable, Equatable {
    enum Status: String, Codable { case done, active, waiting, todo, failed }
    var id: String  // cmd_id
    var line: String
    var text: String  // plain words: "Typed \"Jev\""
    var status: Status
    var ok = true
    var via = ""
    var see: Double?, send: Double?, think: Double?, act: Double?, app: Double?, check: Double?
    var waitedMs: Double?  // confirmation wait inside Act
    var totalMs: Double { [see, send, think, act, app, check].compactMap { $0 }.reduce(0, +) }
}

struct TaskRecord: Identifiable, Codable, Equatable {
    var id: String
    var title: String
    var state: String  // active | queued | done | stopped
    var started: Date
    var ended: Date?
    var mode: String
    var notes: [String] = []
    var steps: [Step] = []
    var duration: Double { (ended ?? Date()).timeIntervalSince(started) }
    var landed: Bool { state == "done" }
}

struct DesktopTarget: Equatable, Identifiable {
    let name: String
    let bundleID: String
    let identity: ProcessIdentity
    var id: Int32 { identity.pid }
}

enum ConnectionStatus: Equatable { case off, connecting, connected, unreachable(String) }

/// App-wide state. Settings persist in UserDefaults, history in Application
/// Support, API keys in the Keychain (never in files).
final class AppState: ObservableObject {
    static let shared = AppState()

    @Published var mode: InputMode {
        didSet {
            // A selected process lasts until quit. Never restore its input
            // permissions to an unrestricted display on the next launch.
            defaults.set(target == nil ? mode.rawValue : InputMode.dryRun.rawValue, forKey: "mode")
            if mode != oldValue {
                pendingText.removeAll()
                if live { endLive(notify: true) } else { disconnect() }
            }
        }
    }
    @Published var brainURL: String { didSet { defaults.set(brainURL, forKey: "brainURL") } }
    @Published var provider: String { didSet { defaults.set(provider, forKey: "provider") } }
    @Published var model: String { didSet { defaults.set(model, forKey: "model") } }
    @Published var driveConsent: Bool { didSet { defaults.set(driveConsent, forKey: "driveConsent"); if !driveConsent && mode == .drive { mode = .background } } }
    @Published var confirmRisky: Bool { didSet { defaults.set(confirmRisky, forKey: "confirmRisky") } }
    @Published var countdown: Int { didSet { defaults.set(countdown, forKey: "countdown") } }
    @Published var showBuddy: Bool { didSet { defaults.set(showBuddy, forKey: "showBuddy"); overlay.model.visible = showBuddy } }
    @Published var followCursor: Bool { didSet { defaults.set(followCursor, forKey: "followCursor"); overlay.model.followPointer = followCursor } }
    @Published var speed: Double { didSet { defaults.set(speed, forKey: "speed") } }
    @Published var letModelSeeFreefall: Bool { didSet { defaults.set(letModelSeeFreefall, forKey: "seeFreefall") } }
    @Published var onboarded: Bool { didSet { defaults.set(onboarded, forKey: "onboarded") } }

    @Published var autoStartBrain: Bool { didSet { defaults.set(autoStartBrain, forKey: "autoStartBrain") } }

    @Published var status: ConnectionStatus = .off
    @Published var label: BuddyState = .idle
    @Published var tasks: [TaskRecord] = []
    @Published var draft = ""
    @Published private(set) var target: DesktopTarget?
    /// One approval per Live session. Never written to preferences or history.
    @Published private(set) var livePlanner: String?
    @Published var listening = false
    @Published var live = false
    @Published var liveDetail: String?
    @Published var liveNotice: String?
    @Published var liveMuted = false
    @Published var voiceDraft = ""
    @Published var liveVoice: String { didSet { defaults.set(liveVoice, forKey: "liveVoice") } }
    var voiceOnly: Bool { LiveProviders.voiceOnly(liveProvider) }
    private var connectionID = UUID()
    private var liveID = UUID()
    @Published var liveProvider: String { didSet { defaults.set(liveProvider, forKey: "liveProvider") } }
    /// One line about the brain: who runs it, or what went wrong, in plain words.
    @Published var brainNote: String?
    /// The first-run dry run: nil = not run, else what happened.
    @Published var demo: DemoState = .idle

    enum DemoState: Equatable { case idle, running, done(planned: Int, said: String), failed(String) }

    let defaults = UserDefaults.standard
    let overlay = OverlayController()
    let brain = BrainProcess()
    var pendingText: [String] = []
    var forcedMode: InputMode?
    var session: ClientSession?
    let mic = MicStreamer(chunkMs: 20)
    var audioSeq: UInt32 = 0
    private var dictation = Data()
    private var dictationID = UUID()
    private var released = false
    @Published var submittingDictation = false
    var confirmStarted: [String: Date] = [:]

    init() {
        let d = UserDefaults.standard
        mode = InputMode(rawValue: d.string(forKey: "mode") ?? "") ?? .dryRun
        brainURL = d.string(forKey: "brainURL") ?? Freefall.defaultBrainURL
        provider = d.string(forKey: "provider") ?? "OpenAI"
        model = d.string(forKey: "model") ?? "gpt-6-luna"
        driveConsent = d.bool(forKey: "driveConsent")
        confirmRisky = d.object(forKey: "confirmRisky") as? Bool ?? true
        countdown = d.object(forKey: "countdown") as? Int ?? 3
        showBuddy = d.object(forKey: "showBuddy") as? Bool ?? true
        followCursor = d.object(forKey: "followCursor") as? Bool ?? true
        speed = d.object(forKey: "speed") as? Double ?? 0.5
        letModelSeeFreefall = d.bool(forKey: "seeFreefall")
        onboarded = d.bool(forKey: "onboarded")
        let saved = d.string(forKey: "liveProvider")
        liveProvider = saved == nil && !d.bool(forKey: "onboarded") ? LiveProviders.gptLive : LiveProviders.forApp(saved)
        let voice = d.string(forKey: "liveVoice") ?? "marin"
        liveVoice = LiveProviders.voices.contains(voice) ? voice : "marin"
        autoStartBrain = d.object(forKey: "autoStartBrain") as? Bool ?? true
        tasks = HistoryStore.load().map { previous in
            var task = previous
            if task.state == "active" { task.state = "stopped" }
            return task
        }
    }

    var providerSpec: String { BrainLaunch.spec(provider: provider, model: model) }

    /// What the session gets: Demo forces dry run whatever the mode switch says.
    var effectiveMode: InputMode {
        BrainLaunch.effectiveMode(requested: forcedMode ?? mode, provider: provider, driveConsent: driveConsent)
    }

    /// Keychain keys handed to the brain we start, as environment variables of that process only.
    func keychainKeys() -> [String: String] {
        var out: [String: String] = [:]
        for account in BrainLaunch.keyAccounts {
            if let v = KeychainStore.read(account: account) { out[account] = v }
        }
        return out
    }

    /// Plain-words check before a real run: does the picked provider have a key?
    var missingKey: String? {
        let p = BrainLaunch.provider(named: provider)
        guard let account = p.keyAccount, !KeychainStore.has(account: account) else { return nil }
        return "\(p.name) needs a key. Paste it in Settings > Models."
    }

    var current: TaskRecord? { tasks.first { $0.state == "active" } }
    var recent: [TaskRecord] { Array(tasks.filter { $0.state != "active" }.prefix(3)) }

    var canPrepareTask: Bool {
        !live && !listening && !submittingDictation && demo != .running && current == nil
            && pendingText.isEmpty && status != .connecting
    }

    func selectTarget(_ next: DesktopTarget?) {
        guard canPrepareTask else { return }
        // Never reuse a connection that could see a different app or display.
        disconnect()
        target = next
        mode = .dryRun
        liveNotice = nil
    }

    func loadWorkflow(_ workflow: DesktopWorkflow) {
        guard canPrepareTask else { return }
        mode = .dryRun
        draft = workflow.prompt
    }

    func targetUnavailable() {
        let reason = "Cannot share this app. Check Screen Recording, show its window and select it again."
        failPending(reason)
        disconnect()
        liveNotice = reason
    }

    // MARK: - Session

    func disconnect() {
        connectionID = UUID()
        brainNote = nil
        session?.close()
        session = nil
        for i in tasks.indices where tasks[i].state == "active" {
            tasks[i].state = "stopped"
            tasks[i].ended = Date()
        }
        status = .off
        discardDictation()
    }

    /// The voice-only session must never turn into a desktop session on a late callback.
    func connect() {
        disconnect()
        let attempt = connectionID
        status = .connecting
        guard autoStartBrain, BrainLaunch.localEndpoint(brainURL) != nil else {
            openSession()
            return
        }
        brainNote = brain.running ? nil : "Starting the brain"
        brain.ensure(brainURL: brainURL, providerSpec: providerSpec, keys: keychainKeys()) { [weak self] outcome in
            guard let self, self.connectionID == attempt else { return }
            switch outcome {
            case .started:
                self.brainNote = nil
                self.openSession()
            case .alreadyRunning:
                self.brainNote = self.brain.running ? nil : "Using the brain already running at \(self.brainURL)"
                self.openSession()
            case .failed(let why):
                self.brainNote = why
                self.status = .unreachable(why)
                self.failPending(why)
            }
        }
    }

    /// A key or the model changed: restart the brain we started so it picks them up.
    func brainSettingsChanged() {
        pendingText.removeAll()
        if live { endLive(notify: true) } else { disconnect() }
        // Wait for the next user request before reopening screen capture.
        brain.scheduleStop()
    }

    func failPending(_ why: String) {
        discardDictation()
        pendingText.removeAll()
        if live {
            endLive(notify: false)
            liveNotice = why
        }
        if demo == .running {
            demo = .failed(why)
            forcedMode = nil  // the next session uses the mode the user picked
        }
    }

    func openSession() {
        session?.close()
        var cfg = SessionConfig()
        if let u = URL(string: brainURL) { cfg.brainURL = u }
        cfg.mode = effectiveMode
        cfg.driveConsent = driveConsent
        cfg.capture.includeOwnWindows = letModelSeeFreefall
        overlay.setVisibleToCapture(letModelSeeFreefall)
        cfg.speakLive = true
        cfg.voiceOnly = live && voiceOnly
        if let target, !cfg.voiceOnly {
            guard ProcessIdentity.stillBound(target.identity, current: ProcessIdentity.of(target.id)) else {
                targetUnavailable()
                return
            }
            cfg.targetApp = target.bundleID
            cfg.capture.expectedTarget = target.identity
        }
        cfg.capture.maxFPS = speed >= 1 ? 8 : speed <= 0 ? 2 : 4
        cfg.flyBeforeActing = !live && showBuddy && speed < 1 && !Theme.Motion.reduce
        let s = ClientSession(config: cfg, overlay: overlay)
        s.events.targetUnavailable = { [weak self, weak s] in
            guard let self, let s, self.session === s else { return }
            self.targetUnavailable()
        }
        s.events.connected = { [weak self, weak s] hello in
            guard let self, let s, self.session === s else { return }
            if let approved = self.livePlanner, hello.provider != approved {
                self.endLive(notify: false)
                self.liveNotice = "The brain uses a different desktop model. Check Settings → Models and reconnect."
                return
            }
            self.status = .connected
            let queued = self.pendingText
            self.pendingText.removeAll()
            queued.forEach { self.session?.sendText($0) }
            if self.live {
                s.startLive(provider: LiveProviders.forApp(self.liveProvider), voice: self.liveVoice, planner: self.livePlanner)
            } else {
                self.sendDictationIfReady()
            }
        }
        s.events.disconnected = { [weak self, weak s] why in
            // A session we closed on purpose (reconnect, demo) reports late; ignore it.
            guard let self, let s, self.session === s else { return }
            self.status = .unreachable(why)
            self.brainNote = why
            self.failPending(why)
        }
        s.events.stoppedByUser = { [weak self, weak s] in
            guard let self, let s, self.session === s else { return }
            if self.live { self.endLive(notify: false) }
            self.discardDictation()
        }
        s.events.liveState = { [weak self, weak s] l in
            guard let self, let s, self.session === s, self.live else { return }
            guard s.liveReady else {
                self.endLive(notify: false)
                self.liveNotice = l.error
                return
            }
            self.startLiveMicrophone(s)
        }
        s.events.liveActivity = { [weak self, weak s] a in
            guard let self, let s, self.session === s, s.liveReady, !self.liveMuted else { return }
            if a.who == "user", a.active { self.voiceDraft = "" }
            self.liveDetail = a.who == "user" ? (a.active ? "Listening" : "Thinking")
                : (a.active ? "Speaking" : "Listening")
        }
        s.events.voicePlaying = { [weak self, weak s] playing in
            guard let self, let s, self.session === s, s.liveReady, !self.liveMuted else { return }
            self.liveDetail = playing ? "Speaking" : "Listening"
        }
        s.events.liveTranscript = { [weak self, weak s] t in
            guard let self, let s, self.session === s, s.liveReady, self.voiceOnly,
                  t.role == "user", t.final == true else { return }
            self.voiceDraft = t.text.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        s.events.say = { [weak self] text in self?.demoSaid = text }
        s.events.label = { [weak self] l in self?.label = BuddyState(label: l.label) }
        s.events.task = { [weak self] t in self?.taskUpdated(t) }
        s.events.commandDone = { [weak self] c, out in self?.commandDone(c, out) }
        s.events.clock = { [weak self] c in self?.clock(c) }
        s.events.log = { NSLog("Freefall: %@", $0) }
        status = .connecting
        session = s
        s.start()
    }

    func ask(_ text: String) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, !live, !listening, !submittingDictation, demo != .running else { return }
        if let session, status == .connected {
            session.sendText(t)  // also resumes input after a stop
        } else {
            // Sent once the session is up (the brain may take a few seconds to start).
            pendingText.append(t)
            if status != .connecting { connect() }
        }
        // Preserve edited prompts for a second, explicit Run after a preview.
        if effectiveMode != .dryRun { draft = "" }
    }

    // MARK: - First-run dry run

    var demoSaid = ""
    var demoTaskID: String?

    /// A safe first run: a dry-run session (nothing is posted to any app) with
    /// the picked model, or the scripted Demo model when no key is set.
    func runDemo() {
        if let missing = missingKey {
            demo = .failed(missing + " Or go back and pick the Demo model.")
            return
        }
        demo = .running
        demoSaid = ""
        demoTaskID = nil
        forcedMode = .dryRun
        pendingText = ["Find the most obvious button on screen and say what it does. Dry run: do not change anything."]
        connect()
    }

    /// Called from task updates; finishes the demo and returns to the chosen mode.
    func demoProgress(_ t: TaskUpdated) {
        guard demo == .running else { return }
        if demoTaskID == nil { demoTaskID = t.task_id }
        guard t.task_id == demoTaskID, t.state == "done" || t.state == "stopped" else { return }
        let planned = tasks.first { $0.id == t.task_id }?.steps.count ?? 0
        demo = t.state == "done" ? .done(planned: planned, said: demoSaid)
            : .failed(t.notes?.last ?? "The dry run stopped before it finished.")
        forcedMode = nil
        disconnect()
    }

    func stopDemo() {
        guard demo == .running else { return }
        session?.userStop()
        failPending("Preview stopped.")
        disconnect()
    }

    func stop() {
        pendingText.removeAll()
        discardDictation()
        if live { endLive(notify: true) } else { session?.userStop() }
    }

    // MARK: - Live

    /// The session is fresh for each confirmed start. Wait for the server
    /// to acknowledge the selected provider before opening the microphone.
    func startLive(planner: String? = nil) {
        guard !live, !listening, !submittingDictation, demo != .running, current == nil, pendingText.isEmpty else { return }
        guard MicStreamer.permission == .authorized else {
            liveNotice = "Allow Microphone in Settings → Privacy, then start again."
            return
        }
        guard voiceOnly || CGPreflightScreenCaptureAccess() else {
            liveNotice = "Allow Screen Recording in Settings → Privacy, then start again."
            return
        }
        liveNotice = nil
        livePlanner = !voiceOnly && planner == providerSpec && !BrainLaunch.provider(named: provider).scripted ? planner : nil
        live = true
        liveMuted = false
        voiceDraft = ""
        liveDetail = "Connecting"
        let attempt = UUID()
        liveID = attempt
        connect()
        DispatchQueue.main.asyncAfter(deadline: .now() + 40) { [weak self] in
            guard let self, self.live, self.liveID == attempt, self.session?.liveReady != true else { return }
            self.endLive(notify: true)
            self.liveNotice = "Live timed out. Check the provider key and connection."
        }
    }

    func startLiveMicrophone(_ s: ClientSession) {
        guard live, s.liveReady, !liveMuted, !mic.running else { return }
        mic.onLevel = { [weak self] lv in DispatchQueue.main.async { self?.overlay.model.setMicLevel(lv) } }
        mic.onChunk = { [weak self, weak s] data in
            DispatchQueue.main.async {
                guard let self, let s, self.session === s, s.liveReady, !self.liveMuted else { return }
                self.audioSeq &+= 1
                s.sendAudio(data, seq: self.audioSeq)
            }
        }
        do { try mic.start() } catch {
            endLive(notify: true)
            liveNotice = "Microphone unavailable. Check Sound settings."
            return
        }
        liveDetail = "Listening"
        overlay.model.set(state: .listening)
    }

    func toggleMute() {
        guard let session, session.liveReady else { return }
        liveMuted.toggle()
        session.muteLive(liveMuted)
        if liveMuted {
            mic.stop()
            liveDetail = "Muted"
            overlay.model.setMicLevel(0)
        } else {
            startLiveMicrophone(session)
        }
    }

    func reviewDraft() {
        guard voiceOnly, live, !voiceDraft.isEmpty else { return }
        draft = voiceDraft
        endLive(notify: true)
        mode = .dryRun
    }

    func endLive(notify: Bool) {
        guard live else { return }
        live = false
        livePlanner = nil
        liveDetail = nil
        liveMuted = false
        voiceDraft = ""
        mic.stop()
        if notify { session?.stopLive() }
        disconnect()
        overlay.model.setMicLevel(0)
        overlay.model.set(state: .idle)
    }

    /// Warm the connection during dictation. The server only transcribes
    /// after input.audio.end, so retain one bounded utterance until release.
    func startListening() {
        guard !listening, !submittingDictation, !live, demo != .running else { return }
        guard MicStreamer.permission == .authorized else {
            PermissionsModel.request("Privacy_Microphone")
            return
        }
        if status != .connected && status != .connecting { connect() }
        guard status == .connected || status == .connecting else { return }
        let id = UUID()
        dictationID = id
        mic.onLevel = { [weak self] lv in DispatchQueue.main.async { self?.overlay.model.setMicLevel(lv) } }
        mic.onChunk = { [weak self] chunk in
            DispatchQueue.main.async {
                guard let self, self.dictationID == id else { return }
                // Match the server's two-minute limit. Never execute a truncated request.
                guard self.dictation.count + chunk.count <= 24_000 * 2 * 120 else {
                    self.discardDictation()
                    self.overlay.model.showError("Dictation exceeds two minutes")
                    return
                }
                self.dictation.append(chunk)
            }
        }
        do {
            try mic.start()
            listening = true
            overlay.model.set(state: .listening)
        } catch {
            discardDictation()
            overlay.model.showError("Microphone unavailable")
        }
    }

    func stopListening() {
        guard listening, !live else { return }
        let id = dictationID
        mic.stop()
        listening = false
        submittingDictation = true
        overlay.model.set(state: .thinking)
        // mic.stop() emits a final partial buffer. Enqueue release behind it.
        DispatchQueue.main.async { [weak self] in
            guard let self, self.dictationID == id else { return }
            self.released = true
            self.sendDictationIfReady()
        }
    }

    func sendDictationIfReady() {
        guard submittingDictation, released, status == .connected, let session, !session.config.voiceOnly, !live else { return }
        if !dictation.isEmpty {
            session.resumeInput()
            audioSeq &+= 1
            session.sendAudio(dictation, seq: audioSeq)
            session.endAudio()
        } else {
            overlay.model.set(state: .idle)
        }
        discardDictation()
    }

    func discardDictation() {
        dictationID = UUID()
        dictation = Data()
        released = false
        submittingDictation = false
        if listening {
            listening = false
            mic.stop()
        }
    }

    // MARK: - Task bookkeeping

    func taskUpdated(_ t: TaskUpdated) {
        if let i = tasks.firstIndex(where: { $0.id == t.task_id }) {
            tasks[i].state = t.state
            tasks[i].title = t.title
            if let n = t.notes { tasks[i].notes = n }
            if t.state == "done" || t.state == "stopped" { tasks[i].ended = tasks[i].ended ?? Date() }
        } else {
            tasks.insert(TaskRecord(id: t.task_id, title: t.title, state: t.state, started: Date(), mode: effectiveMode.rawValue, notes: t.notes ?? []), at: 0)
        }
        HistoryStore.save(tasks)
        demoProgress(t)
    }

    func commandDone(_ c: WireCommand, _ out: ExecOutcome) {
        guard let i = tasks.firstIndex(where: { $0.state == "active" }) else { return }
        var s = Step(id: c.cmd_id, line: c.line, text: Step.words(for: c.line), status: out.ok ? .done : .failed, ok: out.ok, via: out.via)
        if let w = confirmStarted.removeValue(forKey: c.cmd_id) { s.waitedMs = Date().timeIntervalSince(w) * 1000 }
        if let j = tasks[i].steps.firstIndex(where: { $0.id == c.cmd_id }) { tasks[i].steps[j] = s } else { tasks[i].steps.append(s) }
    }

    func clock(_ c: ClockReport) {
        for i in tasks.indices {
            if let j = tasks[i].steps.firstIndex(where: { $0.id == c.cmd_id }) {
                tasks[i].steps[j].see = c.obs
                tasks[i].steps[j].send = c.net
                tasks[i].steps[j].think = c.inf
                tasks[i].steps[j].act = c.disp
                tasks[i].steps[j].app = c.app
                tasks[i].steps[j].check = c.fb
                HistoryStore.save(tasks)
                return
            }
        }
    }
}

extension Step {
    /// Plain words for a command line ("click 712 116" -> "Clicked").
    static func words(for line: String) -> String {
        guard let c = CommandParser.parse(line)?.command else { return line }
        switch c {
        case .type(let t): return "Typed \"\(t)\""
        case .click: return "Clicked"
        case .double: return "Double-clicked"
        case .press(let k): return "Pressed \(k.joined(separator: "+"))"
        case .scroll: return "Scrolled"
        case .drag: return "Dragged"
        case .move: return "Moved"
        case .wait(let ms): return "Waited \(ms) ms"
        case .say(let t): return "Said \"\(t)\""
        case .done(let t): return t.isEmpty ? "Done" : t
        case .inspect: return "Looked closer"
        default: return line
        }
    }
}

enum HistoryStore {
    static var url: URL {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Freefall")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("history.json")
    }
    static func load() -> [TaskRecord] {
        guard let d = try? Data(contentsOf: url) else { return [] }
        return (try? JSONDecoder().decode([TaskRecord].self, from: d)) ?? []
    }
    static func save(_ t: [TaskRecord]) {
        if let d = try? JSONEncoder().encode(Array(t.prefix(200))) { try? d.write(to: url, options: .atomic) }
    }
}

/// API keys live in the login Keychain as generic passwords. They are never
/// read back into the UI, only "Saved in Keychain".
enum KeychainStore {
    static let service = "ai.freefall.app"

    static func save(_ value: String, account: String) -> Bool {
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                    kSecAttrService as String: service, kSecAttrAccount as String: account]
        let attributes: [String: Any] = [kSecValueData as String: Data(value.utf8),
                                         kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlocked]
        return KeychainWrite.save(
            update: { SecItemUpdate(query as CFDictionary, attributes as CFDictionary) },
            insert: { SecItemAdd(query.merging(attributes) { _, new in new } as CFDictionary, nil) }
        )
    }

    /// Only for handing the key to the brain process; never shown in the UI.
    static func read(account: String) -> String? {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecAttrAccount as String: account, kSecReturnData as String: true,
                                kSecMatchLimit as String: kSecMatchLimitOne]
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }

    static func has(account: String) -> Bool {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecAttrAccount as String: account, kSecReturnAttributes as String: true]
        return SecItemCopyMatching(q as CFDictionary, nil) == errSecSuccess
    }

    @discardableResult
    static func delete(account: String) -> Bool {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecAttrAccount as String: account]
        return SecItemDelete(q as CFDictionary) == errSecSuccess
    }
}

/// Permission checks; none of these prompt.
final class PermissionsModel: ObservableObject {
    @Published var screen = CGPreflightScreenCaptureAccess()
    @Published var accessibility = AXIsProcessTrusted()
    @Published var input = CGPreflightListenEventAccess()
    @Published var microphone = AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
    var timer: Timer?

    func poll() {
        timer?.invalidate()
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.refresh() }
    }
    func refresh() {
        let hasScreen = CGPreflightScreenCaptureAccess()
        let hasAccess = AXIsProcessTrusted()
        let hasInput = CGPreflightListenEventAccess()
        let hasMic = MicStreamer.permission == .authorized
        if screen != hasScreen { screen = hasScreen }
        if accessibility != hasAccess { accessibility = hasAccess }
        if input != hasInput { input = hasInput }
        if microphone != hasMic { microphone = hasMic }
    }
    deinit { timer?.invalidate() }

    static func request(_ pane: String) {
        switch pane {
        case "Privacy_Microphone" where MicStreamer.permission == .notDetermined:
            AVCaptureDevice.requestAccess(for: .audio) { _ in }
        case "Privacy_ScreenCapture" where !CGPreflightScreenCaptureAccess():
            if !CGRequestScreenCaptureAccess() { open(pane) }
        case "Privacy_ListenEvent" where !CGPreflightListenEventAccess():
            if !CGRequestListenEventAccess() { open(pane) }
        case "Privacy_Accessibility" where !AXIsProcessTrusted():
            _ = AXPermission.check(prompt: true)
        default: open(pane)
        }
    }
    static func open(_ pane: String) {
        if let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") { NSWorkspace.shared.open(u) }
    }
}
