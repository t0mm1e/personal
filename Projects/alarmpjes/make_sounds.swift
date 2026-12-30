// Makes the sounds of Alarmpjes. Those of macOS are far too soft and too short to be an alarm.
// build.sh puts them in the app.
// usage: swift make_sounds.swift <folder>

import Foundation

let rate = 48_000.0
let tau = 2 * Double.pi

func noise() -> Double { .random(in: -1...1) }
func silence(_ length: Double) -> [Double] { Array(repeating: 0, count: Int(length * rate)) }

// Goes from 0 to 1 between a and b, without corners
func ease(_ t: Double, _ a: Double, _ b: Double) -> Double {
    let x = min(1, max(0, (t - a) / (b - a)))
    return x * x * (3 - 2 * x)
}

// Swells in the first seconds of a sound and dies out in the last ones
func swell(_ t: Double, _ length: Double, _ rise: Double, _ fall: Double) -> Double {
    ease(t, 0, rise) * (1 - ease(t, length - fall, length))
}

// Calls f with the time for every sample
func render(_ length: Double, _ f: (Double) -> Double) -> [Double] { (0..<Int(length * rate)).map { f(Double($0) / rate) } }

// Adds a sound to another one, from a moment on
func add(_ part: [Double], at start: Double, to whole: inout [Double], _ level: Double = 1) {
    let first = Int(start * rate)
    for i in part.indices where first + i < whole.count { whole[first + i] += part[i] * level }
}

// A few echoes close together: the box of the clock, or the kitchen
func room(_ dry: [Double], _ amount: Double) -> [Double] {
    var wet = dry + silence(0.4)
    for (delay, level) in [(0.023, 0.5), (0.041, 0.4), (0.067, 0.3), (0.109, 0.2), (0.171, 0.12)] { add(dry, at: delay, to: &wet, level * amount) }
    return wet
}

// A voice or a reed: a buzz of many overtones, of which the ones near the formants come through
func buzz(_ phase: Double, _ pitch: Double, _ formants: [(Double, Double, Double)]) -> Double {
    (1...24).reduce(0) { sum, n in
        let f = pitch * Double(n)
        let level = formants.reduce(0.03) { $0 + $1.2 / (1 + pow((f - $1.0) / $1.1, 2)) }
        return sum + level * sin(phase * Double(n))
    }
}

// Two calls of a cuckoo clock: small wooden organ pipes, with the puff of air at the start of a note
func cuckoo() -> [Double] {
    func pipe(_ pitch: Double, _ length: Double) -> [Double] {
        var phase = 0.0, breath = 0.0
        return render(length) { t in
            phase += tau * pitch * (1 - 0.05 * exp(-t / 0.02)) / rate
            breath += (noise() - breath) * 0.12
            let tone = sin(phase) + 0.30 * sin(2 * phase) + 0.22 * sin(3 * phase) + 0.07 * sin(5 * phase)
            return swell(t, length, 0.025, 0.08) * (tone + breath * (0.25 + 1.6 * exp(-t / 0.03)))
        }
    }
    let call = pipe(740, 0.2) + silence(0.07) + pipe(587, 0.36) + silence(0.42)
    return room(call + call, 0.7)
}

// It starts with hissing, the pitch climbs, it screams, and then someone takes it off the fire
func kettle() -> [Double] {
    let length = 6.5
    var low = 0.0, high = 0.0, hiss = 0.0
    return room(render(length) { t in
        let off = ease(t, length - 0.8, length)
        let wobble = 1 + 0.010 * sin(tau * 6.1 * t) + 0.006 * sin(tau * 1.7 * t)
        let pitch = (950 + 1450 * ease(t, 0.3, 3.0) - 900 * off) * wobble
        low += tau * pitch / rate
        high += tau * pitch * 1.26 / rate // two holes in the whistle
        let white = noise()
        hiss += (white - hiss) * 0.35
        let steam = (white - hiss) * (0.20 * ease(t, 0, 0.6) + 0.10 * ease(t, 1.5, 3))
        let whistle = (sin(low) + 0.25 * sin(2 * low) + 0.55 * sin(high) + 0.10 * sin(2 * high)) * pow(ease(t, 0.4, 3.0), 1.5)
        return (whistle * (1 + 0.12 * hiss) + steam) * (1 - off)
    }, 0.35)
}

// The two bells of an old alarm clock, with the hammer going back and forth between them
func bells() -> [Double] {
    func strike(_ pitch: Double) -> [Double] {
        render(0.9) { t in
            let ring = [(1.0, 1.0, 0.22), (1.51, 0.6, 0.16), (2.03, 0.5, 0.12), (2.71, 0.35, 0.08), (3.43, 0.2, 0.05)]
                .reduce(0.0) { $0 + $1.1 * exp(-t / $1.2) * sin(tau * pitch * $1.0 * t) }
            return ring + noise() * 0.8 * exp(-t / 0.002)
        }
    }
    let pair = [strike(1480), strike(1660)]
    var whole = silence(2.6)
    for i in 0..<32 { add(pair[i % 2], at: Double(i) / 18.5, to: &whole, .random(in: 0.85...1)) }
    return whole
}

// A rubber ball that falls, and bounces faster and faster until it lies still
func ball() -> [Double] {
    var whole = silence(3.0), at = 0.0, gap = 0.46
    for bounce in 0..<15 {
        let base = 330 + 14 * Double(bounce)
        var phase = 0.0
        add(render(0.28) { t in
            phase += tau * base * (1 + 1.3 * ease(t, 0, 0.11)) / rate
            return swell(t, 0.28, 0.003, 0.2) * exp(-t / 0.10) * (sin(phase) + 0.45 * sin(2 * phase) + 0.2 * sin(3 * phase)) + noise() * 0.5 * exp(-t / 0.004)
        }, at: at, to: &whole, pow(0.94, Double(bounce)))
        at += gap
        gap *= 0.80
    }
    return whole
}

// The rubber bulb horn of a clown
func horn() -> [Double] {
    func honk(_ length: Double) -> [Double] {
        var phase = 0.0
        return render(length) { t in
            let pitch = 305 * (0.86 + 0.14 * ease(t, 0, 0.05) - 0.16 * ease(t, length - 0.14, length))
            phase += tau * pitch / rate
            return swell(t, length, 0.012, 0.10) * buzz(phase, pitch, [(620, 260, 1), (1250, 330, 0.9), (2600, 500, 0.35)])
        }
    }
    return room(honk(0.2) + silence(0.09) + honk(0.5), 0.3)
}

// A duck that finds something very funny
func duck() -> [Double] {
    func quack(_ length: Double, _ base: Double) -> [Double] {
        var phase = 0.0
        return render(length) { t in
            let open = ease(t, 0, length * 0.35) * (1 - ease(t, length * 0.55, length)) // the beak
            let pitch = base * (1.12 - 0.30 * ease(t, 0, length))
            phase += tau * pitch / rate
            let rasp = 1 - 0.35 * (0.5 + 0.5 * sin(tau * 68 * t))
            return swell(t, length, 0.012, 0.07) * rasp * buzz(phase, pitch, [(650 + 450 * open, 170, 1), (1500 + 650 * open, 260, 0.9), (2900, 400, 0.3)])
        }
    }
    var whole: [Double] = []
    for (length, base, level) in [(0.34, 262.0, 1.0), (0.22, 250.0, 0.9), (0.20, 240.0, 0.8), (0.19, 230.0, 0.7), (0.18, 222.0, 0.6)] {
        whole += quack(length, base).map { $0 * level } + silence(0.075)
    }
    return room(whole, 0.2)
}

// As a mono WAV of 16 bits. The level is what the loudest sample becomes, so that they all sound about equally loud.
func write(_ samples: [Double], _ name: String, _ level: Double) throws {
    let peak = samples.map(abs).max()!
    let bytes = samples.flatMap { s -> [UInt8] in
        let v = UInt16(bitPattern: Int16(s / peak * level * 32767))
        return [UInt8(v & 255), UInt8(v >> 8)]
    }
    func number(_ n: Int, _ size: Int) -> [UInt8] { (0..<size).map { UInt8(n >> (8 * $0) & 255) } }
    var wav = Array("RIFF".utf8) + number(36 + bytes.count, 4) + Array("WAVEfmt ".utf8)
    wav += number(16, 4) + number(1, 2) + number(1, 2) + number(Int(rate), 4) + number(Int(rate) * 2, 4) + number(2, 2) + number(16, 2)
    wav += Array("data".utf8) + number(bytes.count, 4) + bytes
    try Data(wav).write(to: folder.appendingPathComponent(name))
}

let folder = URL(fileURLWithPath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
try write(bells(), "Wekker.wav", 0.8)
try write(ball(), "Stuiterbal.wav", 0.9)
try write(horn(), "Toeter.wav", 0.9)
try write(duck(), "Eend.wav", 0.9)
try write(cuckoo(), "Koekoek.wav", 0.7)
try write(kettle(), "Fluitketel.wav", 0.65)
