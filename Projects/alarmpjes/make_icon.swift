// Draws the icon of Alarmpjes: an alarm clock that is happy to ring. build.sh makes AppIcon.icns from it.
// usage: swift make_icon.swift AppIcon.iconset

import AppKit

func color(_ hex: Int, _ alpha: CGFloat = 1) -> NSColor {
    NSColor(srgbRed: CGFloat(hex >> 16 & 255) / 255, green: CGFloat(hex >> 8 & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: alpha)
}

func circle(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat) -> NSBezierPath {
    NSBezierPath(ovalIn: NSRect(x: x - r, y: y - r, width: 2 * r, height: 2 * r))
}

func line(_ points: [(CGFloat, CGFloat)], _ width: CGFloat, _ c: NSColor) {
    let p = NSBezierPath()
    p.move(to: NSPoint(x: points[0].0, y: points[0].1))
    for q in points.dropFirst() { p.line(to: NSPoint(x: q.0, y: q.1)) }
    p.lineWidth = width; p.lineCapStyle = .round
    c.setStroke(); p.stroke()
}

func arc(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat, _ from: CGFloat, _ to: CGFloat) -> NSBezierPath {
    let p = NSBezierPath()
    p.appendArc(withCenter: NSPoint(x: x, y: y), radius: r, startAngle: from, endAngle: to)
    p.lineCapStyle = .round
    return p
}

// On a canvas of 1024, with the origin at the bottom left
func draw() {
    let dark = color(0x2B1B4D), orange = color(0xFF8A1F), x: CGFloat = 512, y: CGFloat = 482
    NSGradient(starting: color(0x3A2A8C), ending: color(0x8B5CF0))!
        .draw(in: NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 186, yRadius: 186), angle: 90)

    line([(x - 140, y - 190), (x - 205, y - 285)], 46, orange) // feet
    line([(x + 140, y - 190), (x + 205, y - 285)], 46, orange)
    line([(x, y + 220), (x, y + 318)], 26, orange) // hammer
    color(0xFFFFFF).setFill(); circle(x, y + 326, 32).fill()
    for side: CGFloat in [-1, 1] { // bells
        NSGraphicsContext.saveGraphicsState()
        let t = NSAffineTransform()
        t.translateX(by: x, yBy: y); t.rotate(byDegrees: -38 * side); t.concat()
        orange.setFill()
        let bell = arc(0, 264, 112, 0, 180); bell.close(); bell.fill()
        circle(0, 382, 20).fill()
        NSGraphicsContext.restoreGraphicsState()
        color(0xFFFFFF, 0.85).setStroke() // it shakes
        for r: CGFloat in [308, 356] {
            let wave = side < 0 ? arc(x, y, r, 164, 196) : arc(x, y, r, -16, 16)
            wave.lineWidth = 22; wave.stroke()
        }
    }
    color(0xFFC83D).setFill(); circle(x, y, 246).fill()
    color(0xFFF8E3).setFill(); circle(x, y, 196).fill()

    dark.setFill(); circle(x - 74, y + 44, 30).fill(); circle(x + 74, y + 44, 30).fill() // eyes
    color(0xFFFFFF).setFill(); circle(x - 64, y + 55, 10).fill(); circle(x + 84, y + 55, 10).fill()
    color(0xFF9FA8, 0.8).setFill(); circle(x - 122, y - 22, 26).fill(); circle(x + 122, y - 22, 26).fill() // cheeks
    let mouth = arc(x, y - 22, 66, 180, 360); mouth.close() // wide open
    dark.setFill(); mouth.fill()
    NSGraphicsContext.saveGraphicsState()
    mouth.addClip(); color(0xFF6B7A).setFill(); circle(x, y - 92, 40).fill()
    NSGraphicsContext.restoreGraphicsState()
}

let folder = URL(fileURLWithPath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = points * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8, samplesPerPixel: 4,
                                      hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        let t = NSAffineTransform()
        t.scale(by: CGFloat(pixels) / 1024); t.concat()
        draw()
        let name = "icon_\(points)x\(points)\(scale == 2 ? "@2x" : "").png"
        try bitmap.representation(using: .png, properties: [:])!.write(to: folder.appendingPathComponent(name))
    }
}
