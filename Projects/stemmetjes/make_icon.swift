// Draws the icon of Stemmetjes: a choir of three. build.sh makes AppIcon.icns from it.
// usage: swift make_icon.swift AppIcon.iconset

import AppKit

func color(_ hex: Int, _ alpha: CGFloat = 1) -> NSColor {
    NSColor(srgbRed: CGFloat(hex >> 16 & 255) / 255, green: CGFloat(hex >> 8 & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: alpha)
}

func oval(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat) -> NSBezierPath {
    NSBezierPath(ovalIn: NSRect(x: x - w, y: y - h, width: 2 * w, height: 2 * h))
}

// A round face with its eyes and mouth open. `wide` and `tall` make every one of them sing another note.
func face(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat, _ skin: Int, wide: CGFloat, tall: CGFloat) {
    let dark = color(0x2B1B4D)
    NSGraphicsContext.saveGraphicsState()
    let shadow = NSShadow()
    shadow.shadowColor = color(0x1A0F3C, 0.35); shadow.shadowBlurRadius = 26; shadow.shadowOffset = NSSize(width: 0, height: -10)
    shadow.set()
    color(skin).setFill(); oval(x, y, r, r).fill()
    NSGraphicsContext.restoreGraphicsState()
    for side: CGFloat in [-1, 1] {
        dark.setFill(); oval(x + side * r * 0.36, y + r * 0.3, r * 0.12, r * 0.14).fill()
        color(0xFFFFFF).setFill(); oval(x + side * r * 0.36 + r * 0.04, y + r * 0.35, r * 0.045, r * 0.045).fill()
        color(0xFF5E7A, 0.35).setFill(); oval(x + side * r * 0.62, y - r * 0.02, r * 0.14, r * 0.1).fill()
    }
    let mouth = oval(x, y - r * 0.38, r * wide, r * tall)
    dark.setFill(); mouth.fill()
    NSGraphicsContext.saveGraphicsState()
    mouth.addClip()
    color(0xFF6B7A).setFill(); oval(x, y - r * (0.38 + tall), r * wide * 0.8, r * tall * 0.75).fill()
    NSGraphicsContext.restoreGraphicsState()
}

// On a canvas of 1024, with the origin at the bottom left
func draw() {
    let tile = NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 186, yRadius: 186)
    NSGradient(starting: color(0x3A2A8C), ending: color(0x8B5CF0))!.draw(in: tile, angle: 90)
    NSGraphicsContext.saveGraphicsState()
    tile.addClip()
    color(0xFFFFFF, 0.5).setStroke() // it can be heard
    for r: CGFloat in [250, 330, 410] {
        let wave = NSBezierPath()
        wave.appendArc(withCenter: NSPoint(x: 512, y: 470), radius: r, startAngle: 62, endAngle: 118)
        wave.lineWidth = 22; wave.lineCapStyle = .round; wave.stroke()
    }
    NSGraphicsContext.restoreGraphicsState()
    face(292, 498, 146, 0x7FE0C3, wide: 0.24, tall: 0.26)
    face(732, 498, 146, 0xFF9A76, wide: 0.32, tall: 0.17)
    face(512, 368, 186, 0xFFD24A, wide: 0.34, tall: 0.32)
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
