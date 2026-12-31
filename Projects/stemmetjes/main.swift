// Stemmetjes: a mouth in the menu bar that says one line, every time in another voice.
// Click the mouth, and one of the ticked voices is picked at random. Right-click it for the line, the list and the rest.
//
// It is there for a camera that does not always listen to its owner: "Position One" sends an OBSBOT Tiny 3 back to its
// first preset. That camera wants a second of silence before a command, so the mouth waits for that by itself.
//
// It can also do it without a voice. OBSBOT Center takes the same command as a message (OSC), as long as it is open.
//
// Who said what is in ~/Library/Logs/stemmetjes.log. Build: ./build.sh

// source conversation:
// https://claude.ai/chat/aae393cd-b4c4-3a88-83cb-c10779e9f94e

import AVFoundation
import Combine
import ServiceManagement
import SwiftUI

typealias Voice = AVSpeechSynthesisVoice

enum Kind: String, CaseIterable { case real = "Echte stemmen", robot = "Robots", joker = "Grappenmakers" }

extension Voice {
    // Only the real ones were made from recordings of a person. The command `say` takes one of those, Samantha, when you
    // name nobody. The robots are calculated from start to finish: Fred comes from the very first Mac, and Flo and her
    // friends from screen readers. The jokers sing, bubble or wobble.
    var kind: Kind {
        if voiceTraits.contains(.isNoveltyVoice) { return .joker }
        let calculated = ["com.apple.eloquence.", "com.apple.speech.synthesis.voice."]
        return name != "Alex" && calculated.contains { identifier.hasPrefix($0) } ? .robot : .real
    }
    var region: String { Locale(identifier: language).region?.identifier ?? "" }
    var flag: String { region.unicodeScalars.compactMap { UnicodeScalar(0x1F1A5 + $0.value) }.map(String.init).joined() }
    var title: String { kind == .joker ? name : "\(name) \(flag)" }
}

enum Way: String, CaseIterable { case aloud = "Hardop", silent = "Stil", both = "Allebei" }

// What to send to OBSBOT Center instead of saying it
let commands: [String: (address: String, value: Int32)] = [
    "position one": ("/OBSBOT/WebCam/Tiny/TriggerPreset", 0),
    "position two": ("/OBSBOT/WebCam/Tiny/TriggerPreset", 1),
    "position three": ("/OBSBOT/WebCam/Tiny/TriggerPreset", 2),
]

// An OSC message with one whole number. Every part of it is filled up with zeros to a multiple of four bytes.
func osc(_ address: String, _ value: Int32) -> Data {
    func part(_ text: String) -> Data { Data(text.utf8) + Data(count: 4 - text.utf8.count % 4) }
    return part(address) + part(",i") + withUnsafeBytes(of: value.bigEndian) { Data($0) }
}

// Sends it over UDP. Nobody ever says that it arrived, but when nobody is there at all, macOS gives an error.
func deliver(_ message: Data, to host: String, _ port: String) -> Bool {
    var kind = addrinfo(), found: UnsafeMutablePointer<addrinfo>?
    (kind.ai_family, kind.ai_socktype) = (AF_INET, SOCK_DGRAM)
    guard getaddrinfo(host, port, &kind, &found) == 0, let place = found?.pointee else { return false }
    defer { freeaddrinfo(found) }
    let line = socket(AF_INET, SOCK_DGRAM, 0)
    defer { close(line) }
    guard connect(line, place.ai_addr, place.ai_addrlen) == 0,
          message.withUnsafeBytes({ send(line, $0.baseAddress, $0.count, 0) }) == message.count else { return false }
    usleep(200_000)
    var answer: UInt8 = 0
    return recv(line, &answer, 1, MSG_DONTWAIT) >= 0 || errno == EAGAIN
}

let logFile = URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Logs/stemmetjes.log")

func log(_ text: String) {
    let f = DateFormatter()
    f.locale = Locale(identifier: "en_US_POSIX")
    f.dateFormat = "yyyy-MM-dd HH.mm.ss"
    let line = Data("\(f.string(from: .now)) \(text)\n".utf8)
    guard let file = try? FileHandle(forWritingTo: logFile) else { try? line.write(to: logFile); return }
    _ = try? file.seekToEnd()
    try? file.write(contentsOf: line)
    try? file.close()
}

// MARK: - What it does

final class Store: NSObject, ObservableObject, AVSpeechSynthesizerDelegate {
    static let shared = Store()
    static let usual = "Position One", home = "127.0.0.1:16284"

    @Published var voices: [Voice] = []
    @Published var line: String { didSet { kept.set(line, forKey: "line") } }
    @Published var way: Way { didSet { kept.set(way.rawValue, forKey: "way"); warning = nil } }
    @Published var center: String { didSet { kept.set(center, forKey: "center") } }
    @Published private var ticked: [String: Bool] { didSet { kept.set(ticked, forKey: "ticked") } } // only what you chose
    @Published var last: Voice?
    @Published var warning: String?
    @Published var isTalking = false

    private let kept = UserDefaults.standard
    private let synthesizer = AVSpeechSynthesizer()
    private var engine = AVAudioEngine()
    private var making: AVSpeechUtterance? // not heard yet
    private var sound: [Float] = [], rate = 0.0
    private var quietSince = Date.distantPast

    override init() {
        line = kept.string(forKey: "line") ?? Store.usual
        way = Way(rawValue: kept.string(forKey: "way") ?? "") ?? .aloud
        center = kept.string(forKey: "center") ?? Store.home
        ticked = kept.dictionary(forKey: "ticked") as? [String: Bool] ?? [:]
        super.init()
        synthesizer.delegate = self
        look()
    }

    // The cameras only know English and Chinese, so voices in other languages would be there for nothing
    func look() {
        voices = Voice.speechVoices().filter { $0.language.hasPrefix("en") }
            .sorted { ($0.name, $0.region) < ($1.name, $1.region) }
    }

    func mayTalk(_ v: Voice) -> Bool { ticked[v.identifier] ?? (v.kind == .real) }
    func tick(_ some: [Voice], _ on: Bool) { for v in some { ticked[v.identifier] = on } }

    var text: String {
        let t = line.trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? Store.usual : t
    }

    func click() {
        guard !isTalking else { return }
        warning = nil
        if way != .aloud { tellCenter() }
        guard way != .silent else { return }
        guard let v = pick() else { return warning = "Er mag nu geen enkele stem meedoen. Vink er een aan." }
        say(with: v)
    }

    // Never the same one twice in a row, unless it is alone
    func pick() -> Voice? {
        let choir = voices.filter(mayTalk)
        return choir.filter { $0 != last || choir.count == 1 }.randomElement()
    }

    // The sound is made first and played after that. That way every voice is about as loud as the others (Ralph is a lot
    // softer than Samantha), and the start of the first word is not lost while the speakers wake up.
    func say(with v: Voice) {
        guard !isTalking else { return }
        let u = AVSpeechUtterance(string: text)
        u.voice = v
        (isTalking, last, making, sound) = (true, v, u, [])
        log("\(v.name) (\(v.language)): \(text)")
        synthesizer.write(u) { buffer in
            guard let b = buffer as? AVAudioPCMBuffer, let data = b.floatChannelData else { return }
            let part = Array(UnsafeBufferPointer(start: data[0], count: Int(b.frameLength))), rate = b.format.sampleRate
            DispatchQueue.main.async { if u === self.making { self.sound += part; self.rate = rate } }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) { if u === self.making { self.play() } } // it never finished
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish u: AVSpeechUtterance) {
        DispatchQueue.main.async { if u === self.making { self.play() } }
    }

    private func play() {
        making = nil
        guard let peak = sound.map(abs).max(), peak > 0.001,
              let format = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1)
        else { return fail("\(last?.name ?? "Deze stem") krijgt er geen woord uit.") }
        let silence = max(0.3, 1.2 + quietSince.timeIntervalSinceNow) // a whole second only right after the last time
        let samples = [Float](repeating: 0, count: Int(silence * rate)) + sound.map { $0 * 0.9 / peak }
        let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(samples.count))!
        buffer.frameLength = buffer.frameCapacity
        buffer.floatChannelData![0].update(from: samples, count: samples.count)

        engine = AVAudioEngine() // a new one, for the speakers that are chosen now
        let player = AVAudioPlayerNode()
        engine.attach(player)
        do {
            try engine.connectNode(player, to: engine.mainMixerNode, format: format)
            try engine.start()
            player.scheduleBuffer(buffer)
            try player.playAudio()
        } catch { return fail("Het geluid doet het niet: \(error.localizedDescription)") }
        DispatchQueue.main.asyncAfter(deadline: .now() + Double(samples.count) / rate + 0.2) {
            self.engine.stop()
            self.quietSince = .now
            self.isTalking = false
        }
    }

    private func fail(_ text: String) {
        isTalking = false
        complain(text)
    }

    private func complain(_ text: String) {
        warning = text
        log(text)
    }

    func tellCenter() {
        guard let command = commands[text.lowercased()] else {
            return complain("Stil kan alleen met Position One, Two of Three, niet met \(text).")
        }
        for place in (center.isEmpty ? Store.home : center).split(whereSeparator: { ", ".contains($0) }) {
            let parts = place.split(separator: ":").map(String.init)
            log("stil naar \(place): \(text)")
            DispatchQueue.global().async {
                let arrived = deliver(osc(command.address, command.value), to: parts[0], parts.count > 1 ? parts[1] : "16284")
                if !arrived { DispatchQueue.main.async { self.complain("OBSBOT Center luistert niet op \(place).") } }
            }
        }
    }

    var atLogin: Bool {
        get { SMAppService.mainApp.status == .enabled }
        set {
            do { if newValue { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() } }
            catch { log("start bij inloggen: \(error.localizedDescription)") }
            objectWillChange.send()
        }
    }
}

// MARK: - What you see

struct Panel: View {
    @ObservedObject var store: Store

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Stemmetjes").font(.headline)
                if let last = store.last { Text("zojuist: \(last.title)").font(.callout).foregroundStyle(.secondary) }
                Spacer()
                Menu {
                    Toggle("Start bij inloggen", isOn: Binding { store.atLogin } set: { store.atLogin = $0 })
                    Button("Log bekijken") { NSWorkspace.shared.open(logFile) }
                    Divider()
                    Button("Stemmetjes afsluiten") { NSApp.terminate(nil) }
                } label: { Image(systemName: "ellipsis") }
                    .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize().accessibilityLabel("Meer")
            }
            TextField(Store.usual, text: $store.line).textFieldStyle(.roundedBorder).accessibilityLabel("Wat ze zeggen")
            if let warning = store.warning {
                Label(warning, systemImage: "exclamationmark.triangle.fill").font(.callout).foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }
            ForEach(Kind.allCases, id: \.self) { kind in choir(kind.rawValue, store.voices.filter { $0.kind == kind }) }
            Divider()
            HStack {
                Text("Een klik doet het")
                Picker("Een klik doet het", selection: $store.way) { ForEach(Way.allCases, id: \.self) { Text($0.rawValue) } }
                    .pickerStyle(.segmented).labelsHidden()
            }
            if store.way != .aloud {
                HStack {
                    Text("OBSBOT Center op")
                    TextField(Store.home, text: $store.center).textFieldStyle(.roundedBorder)
                }
                Text("Center moet openstaan, met OSC aan. Meer Macs kan ook, met een komma ertussen.")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(16)
        .frame(width: 440)
        .tint(.purple)
    }

    func choir(_ title: String, _ voices: [Voice]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                Text(title).font(.subheadline.weight(.semibold))
                Text("\(voices.filter(store.mayTalk).count) van \(voices.count)").foregroundStyle(.secondary)
                Spacer()
                Button("alles") { store.tick(voices, true) }
                Button("niets") { store.tick(voices, false) }
            }
            .font(.caption).buttonStyle(.link)
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 14), count: 3), spacing: 5) {
                ForEach(voices, id: \.identifier) { v in
                    HStack(spacing: 4) {
                        Toggle(isOn: Binding { store.mayTalk(v) } set: { store.tick([v], $0) }) {
                            Text(v.title).lineLimit(1).fontWeight(v == store.last ? .bold : .regular)
                                .foregroundStyle(v == store.last ? .purple : .primary)
                        }
                        .toggleStyle(.checkbox)
                        Spacer(minLength: 0)
                        Button { store.say(with: v) } label: { Image(systemName: "play.fill").font(.caption2) }
                            .buttonStyle(.plain).foregroundStyle(.secondary).disabled(store.isTalking)
                            .help("Laat \(v.name) het zeggen").accessibilityLabel("Laat \(v.name) het zeggen")
                    }
                }
            }
        }
    }
}

final class Mouth: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    private let store = Store.shared
    private var item: NSStatusItem!
    private let popover = NSPopover()
    private var closed = Date.distantPast
    private var watching: [AnyCancellable] = []

    func applicationDidFinishLaunching(_ notification: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.target = self
        item.button?.action = #selector(clicked)
        item.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
        let panel = NSHostingController(rootView: Panel(store: store))
        panel.sizingOptions = .preferredContentSize
        popover.contentViewController = panel
        popover.behavior = .transient
        popover.animates = false // like a menu
        popover.delegate = self
        watching = [
            store.objectWillChange.sink { DispatchQueue.main.async { self.show() } },
            store.$warning.sink { if $0 != nil { DispatchQueue.main.async { self.open() } } }, // it says itself what is wrong
        ]
        show()
    }

    func popoverWillClose(_ notification: Notification) { closed = .now }

    // The mouth is open while it talks
    private func show() {
        let symbol = store.isTalking ? "mouth.fill" : "mouth"
        item.button?.image = NSImage(systemSymbolName: symbol, accessibilityDescription: "Stemmetjes")
        item.button?.toolTip = store.last.map { "Zojuist: \($0.title)" } ?? "Klik voor \(store.text), rechtsklik voor de stemmen"
    }

    @objc private func clicked() {
        let event = NSApp.currentEvent
        guard event?.type == .rightMouseUp || event?.modifierFlags.contains(.control) == true else { return store.click() }
        if popover.isShown { return popover.close() }
        // Pressing the button may have closed the panel already. Then letting it go must not open it again.
        if closed.timeIntervalSinceNow < -0.5 { store.warning = nil; open() }
    }

    private func open() {
        guard let button = item.button, !popover.isShown else { return }
        store.look()
        NSApp.activate()
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        popover.contentViewController?.view.window?.makeFirstResponder(nil) // or a stray key would replace the line
    }
}

// Being a SwiftUI app gives it the Edit menu, and without that you cannot paste in the text fields
struct Stemmetjes: App {
    @NSApplicationDelegateAdaptor(Mouth.self) private var mouth
    var body: some Scene { Settings { EmptyView() } }
}

Stemmetjes.main()
