// Alarmpjes: timers with a name, in the menu bar.
// Click the icon for the buttons that start one, and below them what is running. When the time is up, macOS shows an
// ordinary notification with the name, which stays until you click it away. macOS keeps the time for that by itself, so
// it also comes when Alarmpjes is closed. Do Not Disturb hides it, but not the sound, and not the icon that rings.
//
//   +                      make a button, or start a timer just once
//   right-click a button   change it, or take it away
//   click a name           give a timer that is running another name
//
// Everything that was started, stopped or taken away is in ~/Library/Logs/alarmpjes.log. Build: ./build.sh

// source converations:
// https://claude.ai/chat/96ee4ce1-29ec-3ac6-b026-956f22abc931
// https://claude.ai/chat/d8b62d6a-6a15-3a06-ade5-4d5653ff52df

import ServiceManagement
import SwiftUI
import UserNotifications

// MARK: - Time

// "3,5u", "3u30", "90m", "1:30" (hours and minutes), "20 sec"; a bare number is minutes
func seconds(_ text: String) -> Int? {
    let t = text.lowercased().replacingOccurrences(of: ",", with: ".").replacingOccurrences(of: " en ", with: " ")
    var total = 0.0
    if t.contains(":") {
        let parts = t.components(separatedBy: ":").map { Double($0.trimmingCharacters(in: .whitespaces)) }
        guard parts.count <= 3, !parts.contains(nil) else { return nil }
        for (part, unit) in zip(parts, [3600.0, 60, 1]) { total += part! * unit }
    } else {
        let scanner = Scanner(string: t)
        var unit = 60.0
        while !scanner.isAtEnd {
            guard let number = scanner.scanDouble() else { return nil }
            switch scanner.scanCharacters(from: .letters)?.first {
            case "u", "h": unit = 3600
            case "m": unit = 60
            case "s": unit = 1
            case nil: break
            default: return nil
            }
            total += number * unit
            unit = unit == 3600 ? 60 : 1 // the 30 in "3u30" is minutes
        }
    }
    return total >= 1 && total < 360_000 ? Int(total.rounded()) : nil // up to 100 hours
}

// 12600 is "3,5 uur", 4500 is "1 uur 15 min", 90 is "1 min 30 sec"
func label(_ s: Int) -> String {
    if s >= 3600, s % 1800 == 0 { return "\(s / 3600)\(s % 3600 == 0 ? "" : ",5") uur" }
    return [(s / 3600, "uur"), (s / 60 % 60, "min"), (s % 60, "sec")]
        .filter { $0.0 > 0 }.map { "\($0.0) \($0.1)" }.joined(separator: " ")
}

// 8049 is "2:14:09", 245 is "4:05"
func countdown(_ s: Int) -> String {
    s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
}

func format(_ d: Date, _ pattern: String = "HH:mm") -> String {
    let f = DateFormatter()
    f.locale = Locale(identifier: "en_US_POSIX")
    f.dateFormat = pattern
    return f.string(from: d)
}

// MARK: - What there is

struct Preset: Codable, Identifiable {
    var id = UUID()
    var name = "" // empty: it goes by its duration
    var seconds = 0
    var sound = "Koekoek.wav"
    var title: String { name.isEmpty ? label(seconds) : name }
    var full: String { "\(title) (\(label(seconds)), \(sound))" }

    // The two lines on the button: "Thee" and "4 min", or without a name "3,5" and "uur"
    var lines: (String, String) {
        if !name.isEmpty { return (name, label(seconds)) }
        let words = label(seconds).components(separatedBy: " ")
        if words.count == 2 { return (words[0], words[1]) }
        let time = countdown(seconds)
        return seconds < 3600 ? (time, "min") : (seconds % 60 == 0 ? String(time.dropLast(3)) : time, "uur")
    }
}

struct Alarm: Codable, Identifiable {
    var id = UUID()
    var name: String
    var seconds: Int
    var end: Date
    var sound: String
    var rang = false // the time is up, but it was not clicked away yet
}

struct Undo {
    let text: String
    let back: () -> Void
}

func fetch<T: Decodable>(_ key: String) -> T? {
    UserDefaults.standard.string(forKey: key).flatMap { try? JSONDecoder().decode(T.self, from: Data($0.utf8)) }
}

func keep<T: Encodable>(_ value: T, _ key: String) {
    guard let data = try? JSONEncoder().encode(value) else { return }
    UserDefaults.standard.set(String(decoding: data, as: UTF8.self), forKey: key)
}

let logFile = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Logs/alarmpjes.log")

func log(_ text: String) {
    let line = Data("\(format(.now, "yyyy-MM-dd HH.mm.ss")) \(text)\n".utf8)
    guard let file = try? FileHandle(forWritingTo: logFile) else { try? line.write(to: logFile); return }
    _ = try? file.seekToEnd()
    try? file.write(contentsOf: line)
    try? file.close()
}

struct SoundFolder: Identifiable {
    let id: String
    let path: String
    var files: [String] {
        ((try? FileManager.default.contentsOfDirectory(atPath: path)) ?? [])
            .filter { ["aiff", "aif", "wav", "caf"].contains(($0 as NSString).pathExtension.lowercased()) }.sorted()
    }
}

let soundFolders = [
    SoundFolder(id: "Alarmpjes", path: Bundle.main.resourcePath ?? ""), // from make_sounds.swift
    SoundFolder(id: "Van jezelf", path: NSHomeDirectory() + "/Library/Sounds"),
    SoundFolder(id: "macOS (heel zacht)", path: "/System/Library/Sounds"),
]

// Rings for half a minute, or until you react: the same sound again and again, from soft to loud. The sound of a
// notification does not do for an alarm: it comes only once, and macOS can cut it off after a tenth of a second.
final class Bell: NSObject, NSSoundDelegate {
    private var current: NSSound?
    private var began = Date.now

    func ring(_ name: String, once: Bool = false) {
        stop()
        current = soundFolders.lazy.compactMap { NSSound(contentsOfFile: "\($0.path)/\(name)", byReference: true) }.first
        began = .now
        if once { current?.volume = 0.5; current?.play() } else { current?.delegate = self; strike() }
    }

    func stop() {
        current?.delegate = nil
        current?.stop()
        current = nil
    }

    private func strike() {
        let passed = Date.now.timeIntervalSince(began)
        guard passed < 30 else { return stop() }
        current?.volume = Float(min(1, 0.3 + passed / 15))
        current?.play()
    }

    func sound(_ sound: NSSound, didFinishPlaying finished: Bool) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { if sound === self.current { self.strike() } }
    }
}

final class Store: NSObject, ObservableObject, UNUserNotificationCenterDelegate {
    static let shared = Store()

    @Published var presets: [Preset] { didSet { keep(presets, "presets") } }
    @Published var alarms: [Alarm] { didSet { keep(alarms, "alarms"); waitForNext() } }
    @Published var undo: Undo?
    @Published var warning: String?
    let bell = Bell()
    private var next: Timer?
    private var closing = false
    private lazy var center = UNUserNotificationCenter.current()

    var icon: String {
        if alarms.contains(where: \.rang) { return "alarm.waves.left.and.right.fill" }
        return alarms.isEmpty ? "alarm" : "alarm.fill"
    }

    override init() {
        presets = fetch("presets") ?? zip([5, 15, 30, 60, 210, 330], ["Wekker", "Stuiterbal", "Toeter", "Eend", "Koekoek", "Fluitketel"])
            .map { Preset(seconds: $0 * 60, sound: $1 + ".wav") }
        alarms = fetch("alarms") ?? []
    }

    func begin() {
        center.delegate = self
        // .customDismissAction: also hear about it when a notification is clicked away
        center.setNotificationCategories([
            UNNotificationCategory(identifier: "alarm", actions: [], intentIdentifiers: [], options: .customDismissAction),
        ])
        checkSettings()
        center.getPendingNotificationRequests { requests in
            let waiting = Set(requests.map(\.identifier))
            DispatchQueue.main.async {
                // What should have rung while the Mac was off, rings now. The rest was up to macOS, while this was closed.
                let late = self.alarms.filter { $0.end <= .now && waiting.contains($0.id.uuidString) }
                late.forEach { self.post($0) }
                self.ring(aloud: !late.isEmpty)
            }
        }
        // From here on the notifications have to make the sound themselves
        NotificationCenter.default.addObserver(forName: NSApplication.willTerminateNotification, object: nil, queue: nil) { _ in
            self.closing = true
            let sent = DispatchGroup()
            for a in self.alarms where a.end > .now { sent.enter(); self.post(a) { sent.leave() } }
            _ = sent.wait(timeout: .now() + 2)
        }
    }

    // Asks for permission the first time. After that it says so when a notification would not stay on the screen.
    func checkSettings() {
        center.getNotificationSettings { settings in
            DispatchQueue.main.async {
                switch settings.alertStyle {
                case _ where settings.authorizationStatus == .notDetermined:
                    self.warning = "Mag Alarmpjes meldingen geven? Dat vraagt macOS nu rechtsboven."
                    self.center.requestAuthorization(options: [.alert, .sound]) { _, _ in self.checkSettings() }
                case .alert: self.warning = nil
                case .banner: self.warning = "Meldingen verdwijnen nu vanzelf. Zet Alert Style op Persistent."
                default: self.warning = "Meldingen staan uit, dus je ziet straks niks."
                }
                // Again for all that runs: macOS did not take the ones from before the permission
                if settings.authorizationStatus == .authorized { self.alarms.filter { $0.end > .now }.forEach { self.post($0) } }
            }
        }
    }

    func post(_ a: Alarm, _ done: @escaping () -> Void = {}) {
        let c = UNMutableNotificationContent()
        c.title = a.name
        let lasted = label(a.seconds)
        c.body = "\(a.name == lasted ? "De tijd" : lasted) is om, gestart om \(format(a.end - Double(a.seconds)))"
        c.sound = closing ? UNNotificationSound(named: UNNotificationSoundName(a.sound)) : nil // otherwise the bell does it
        c.categoryIdentifier = "alarm"
        c.threadIdentifier = a.id.uuidString // each on its own, instead of in one pile
        let trigger = UNTimeIntervalNotificationTrigger(timeInterval: max(a.end.timeIntervalSinceNow, 0.1), repeats: false)
        center.add(UNNotificationRequest(identifier: a.id.uuidString, content: c, trigger: trigger)) { error in
            if let error { log("melding niet gelukt: \(a.name): \(error.localizedDescription)") }
            done()
        }
    }

    func start(_ p: Preset) {
        let a = Alarm(name: p.title, seconds: p.seconds, end: .now + Double(p.seconds), sound: p.sound)
        alarms.append(a)
        post(a)
        undo = nil
        log("gestart: \(p.full), klaar om \(format(a.end))")
    }

    func rename(_ a: Alarm, to name: String) {
        guard let i = alarms.firstIndex(where: { $0.id == a.id }), !name.isEmpty, name != a.name else { return }
        alarms[i].name = name
        if !a.rang { post(alarms[i]) } // takes the place of the one with the old name
        log("andere naam: \(a.name) heet nu \(name)")
    }

    // Stops a timer, or clears one that rang, and its notification with it
    func stop(_ a: Alarm) {
        alarms.removeAll { $0.id == a.id }
        center.removePendingNotificationRequests(withIdentifiers: [a.id.uuidString])
        center.removeDeliveredNotifications(withIdentifiers: [a.id.uuidString])
        if a.rang { bell.stop(); return log("gezien: \(a.name)") }
        log("gestopt: \(a.name), had nog \(countdown(Int(a.end.timeIntervalSinceNow))) te gaan")
        undo = Undo(text: "\(a.name) is gestopt") {
            self.alarms.append(a)
            self.post(a)
            log("loopt weer: \(a.name)")
        }
    }

    func put(_ p: Preset) {
        if let i = presets.firstIndex(where: { $0.id == p.id }) {
            log("knop gewijzigd: \(presets[i].full) is nu \(p.full)")
            presets[i] = p
        } else {
            log("nieuwe knop: \(p.full)")
            presets.append(p)
        }
    }

    func remove(_ p: Preset) {
        guard let i = presets.firstIndex(where: { $0.id == p.id }) else { return }
        presets.remove(at: i)
        log("knop weg: \(p.full)")
        undo = Undo(text: "Knop \(p.title) is weg") {
            self.presets.insert(p, at: min(i, self.presets.count))
            log("knop terug: \(p.full)")
        }
    }

    // The notification comes from macOS. This is for the sound, the icon, the list and the log.
    private func ring(aloud: Bool = true) {
        for i in alarms.indices where !alarms[i].rang && alarms[i].end <= .now + 0.1 {
            alarms[i].rang = true
            if aloud { bell.ring(alarms[i].sound) }
            log("klaar: \(alarms[i].name)")
        }
        waitForNext() // also when nothing rang: this is what starts the waiting after Alarmpjes is opened
    }

    private func waitForNext() {
        next?.invalidate()
        guard let end = alarms.filter({ !$0.rang }).map(\.end).min() else { return }
        let timer = Timer(fire: end, interval: 0, repeats: false) { [weak self] _ in self?.ring() }
        RunLoop.main.add(timer, forMode: .common)
        next = timer
    }

    var atLogin: Bool {
        get { SMAppService.mainApp.status == .enabled }
        set {
            do { if newValue { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() } }
            catch { log("start bij inloggen: \(error.localizedDescription)") }
            objectWillChange.send()
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .list, .sound])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        let id = response.notification.request.identifier
        DispatchQueue.main.async {
            if let a = self.alarms.first(where: { $0.id.uuidString == id }) { self.stop(a) }
            done()
        }
    }
}

// MARK: - What you see

// @State became a macro in the SDK of macOS 27, and that needs all of Xcode. The struct behind it does not.
typealias ViewState = SwiftUI.State

struct Tile: ButtonStyle {
    struct Face: View {
        let button: ButtonStyleConfiguration
        @ViewState private var over = false
        var body: some View {
            button.label
                .frame(maxWidth: .infinity).padding(.vertical, 8).padding(.horizontal, 6)
                .background(Color.primary.opacity(button.isPressed ? 0.3 : over ? 0.2 : 0.12), in: .rect(cornerRadius: 10))
                .contentShape(.rect(cornerRadius: 10))
                .onHover { over = $0 }
        }
    }
    func makeBody(configuration: Configuration) -> some View { Face(button: configuration) }
}

struct Panel: View {
    @ObservedObject var store: Store
    @ViewState var draft: Preset? // the button that is being made or changed
    @ViewState private var isOpen = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 16) {
                Text("Alarmpjes").font(.headline)
                Spacer()
                Button { draft = draft == nil ? Preset() : nil } label: { Image(systemName: "plus") }
                    .help("Nieuwe knop, of één keer een andere tijd").accessibilityLabel("Nieuwe knop")
                Menu {
                    Toggle("Start bij inloggen", isOn: Binding { store.atLogin } set: { store.atLogin = $0 })
                    Button("Meldingen instellen…", action: openSettings)
                    Button("Log bekijken") { NSWorkspace.shared.open(logFile) }
                    Divider()
                    Button("Alarmpjes afsluiten") { NSApp.terminate(nil) }
                } label: { Image(systemName: "ellipsis") }
                    .menuStyle(.button).menuIndicator(.hidden).fixedSize().accessibilityLabel("Meer")
            }
            .buttonStyle(.plain)

            if let warning = store.warning {
                HStack {
                    Label(warning, systemImage: "bell.slash.fill").font(.callout).foregroundStyle(.orange)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    Button("Open", action: openSettings)
                }
            }

            if let draft {
                Editor(store: store, preset: draft) { self.draft = nil }.id(draft.id)
            } else {
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 3), spacing: 8) {
                    ForEach(store.presets) { p in
                        Button { store.start(p) } label: {
                            VStack(spacing: 1) {
                                Text(p.lines.0).font(.system(size: 15, weight: .semibold)).lineLimit(1).minimumScaleFactor(0.7)
                                Text(p.lines.1).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                            }
                            .frame(height: 32)
                        }
                        .buttonStyle(Tile())
                        .contextMenu {
                            Button("Wijzig…") { self.draft = p }
                            Button("Haal weg") { store.remove(p) }
                        }
                        .help("Start \(p.title). Rechtsklik om hem te wijzigen.").accessibilityLabel("Start \(p.title)")
                    }
                }
            }

            Divider()
            TimelineView(.animation(minimumInterval: 0.5, paused: !isOpen)) { time in list(time.date) }

            if let undo = store.undo {
                HStack {
                    Text(undo.text).font(.callout).foregroundStyle(.secondary).lineLimit(1)
                    Spacer()
                    Button("Zet terug") { undo.back(); store.undo = nil }
                }
            }
        }
        .padding(16)
        .frame(width: 320)
        .tint(.orange)
        .onAppear { isOpen = true; store.bell.stop(); store.checkSettings() }
        .onDisappear { isOpen = false; store.undo = nil; draft = nil }
    }

    @ViewBuilder func list(_ now: Date) -> some View {
        let alarms = store.alarms.sorted { $0.end < $1.end }
        let rows = VStack(spacing: 12) { ForEach(alarms) { Row(store: store, alarm: $0, now: now) } }
        if alarms.isEmpty {
            Text("Er loopt nu niks.").font(.callout).foregroundStyle(.secondary).frame(maxWidth: .infinity)
        } else if alarms.count > 6 {
            ScrollView { rows }.frame(height: 300)
        } else {
            rows
        }
    }

    func openSettings() {
        let id = Bundle.main.bundleIdentifier ?? ""
        NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension?id=\(id)")!)
    }
}

struct Row: View {
    let store: Store
    let alarm: Alarm
    let now: Date
    @ViewState private var name: String? // while typing another name
    @FocusState private var typing: Bool

    var body: some View {
        let left = max(0, alarm.end.timeIntervalSince(now))
        VStack(spacing: 5) {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 1) {
                    if name != nil {
                        TextField("Naam", text: Binding { name ?? "" } set: { name = $0 })
                            .textFieldStyle(.plain).fontWeight(.medium).focused($typing).onAppear { typing = true }
                            .onSubmit(finish).onChange(of: typing) { if !typing { finish() } }
                    } else {
                        Text(alarm.name).fontWeight(.medium).lineLimit(1)
                            .onTapGesture { name = alarm.name }
                            .help("Klik om een andere naam te geven")
                    }
                    Text("klaar \(alarm.rang ? "sinds" : "om") \(format(alarm.end))").font(.caption).foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
                if alarm.rang {
                    Button("Gezien") { store.stop(alarm) }
                } else {
                    Text(countdown(Int(left.rounded(.up)))).font(.title3).monospacedDigit()
                    Button { store.stop(alarm) } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }
                        .buttonStyle(.plain).help("Stop").accessibilityLabel("Stop \(alarm.name)")
                }
            }
            if !alarm.rang { ProgressView(value: min(1, 1 - left / Double(alarm.seconds))).controlSize(.mini) }
        }
    }

    func finish() {
        if let name { store.rename(alarm, to: name.trimmingCharacters(in: .whitespaces)) }
        name = nil
    }
}

struct Editor: View {
    let store: Store
    @ViewState var preset: Preset
    let close: () -> Void
    @ViewState private var duration = ""
    @FocusState private var typing: Bool

    var body: some View {
        let isNew = !store.presets.contains { $0.id == preset.id }
        let length = seconds(duration)
        VStack(alignment: .leading, spacing: 10) {
            Grid(alignment: .leadingFirstTextBaseline, verticalSpacing: 8) {
                GridRow {
                    Text("Naam")
                    TextField("mag leeg blijven", text: $preset.name).focused($typing)
                }
                GridRow {
                    Text("Duur")
                    HStack {
                        TextField("3,5u of 90m of 1:30", text: $duration)
                        if let length { Text(label(length)).font(.caption).foregroundStyle(.secondary).fixedSize() }
                    }
                }
                GridRow {
                    Text("Geluid")
                    Picker("Geluid", selection: $preset.sound) {
                        ForEach(soundFolders) { folder in
                            Section(folder.id) { ForEach(folder.files, id: \.self) { Text(($0 as NSString).deletingPathExtension) } }
                        }
                    }
                    .labelsHidden().onChange(of: preset.sound) { store.bell.ring(preset.sound, once: true) }
                }
            }
            .textFieldStyle(.roundedBorder).onSubmit { finish { store.put($0) } }
            HStack {
                Button("Annuleer", action: close).keyboardShortcut(.cancelAction)
                Spacer()
                Button("Start één keer") { finish { store.start($0) } }.disabled(length == nil)
                Button(isNew ? "Maak knop" : "Bewaar") { finish { store.put($0) } }.disabled(length == nil)
            }
        }
        .onAppear {
            if preset.seconds > 0 { duration = label(preset.seconds) }
            typing = true
        }
    }

    func finish(_ use: (Preset) -> Void) {
        guard let length = seconds(duration) else { return }
        preset.name = preset.name.trimmingCharacters(in: .whitespaces)
        preset.seconds = length
        use(preset)
        close()
    }
}

struct Alarmpjes: App {
    @ObservedObject private var store = Store.shared

    init() { Store.shared.begin() }

    var body: some Scene {
        MenuBarExtra { Panel(store: store) } label: { Image(systemName: store.icon).accessibilityLabel("Alarmpjes") }
            .menuBarExtraStyle(.window)
    }
}

Alarmpjes.main()
