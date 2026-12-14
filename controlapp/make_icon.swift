// Draws the app icon (a gauge on graphite) as a 1024 px PNG. Usage: swift make_icon.swift out.png
import Cocoa

let size = 1024.0
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size), pixelsHigh: Int(size), bitsPerSample: 8, samplesPerPixel: 4,
                           hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
let box = NSRect(x: 100, y: 100, width: 824, height: 824)
NSGradient(colors: [NSColor(red: 0.17, green: 0.19, blue: 0.22, alpha: 1), NSColor(red: 0.07, green: 0.08, blue: 0.09, alpha: 1)])!
    .draw(in: NSBezierPath(roundedRect: box, xRadius: 186, yRadius: 186), angle: -90)
let c = NSPoint(x: 512, y: 470)
func arc(_ from: Double, _ to: Double, _ color: NSColor) {
    let p = NSBezierPath()
    p.appendArc(withCenter: c, radius: 250, startAngle: from, endAngle: to, clockwise: true)
    p.lineWidth = 64; p.lineCapStyle = .round; color.setStroke(); p.stroke()
}
arc(215, -35, NSColor(white: 1, alpha: 0.13))                                  // the whole scale
arc(215, 40, NSColor(red: 0.20, green: 0.55, blue: 0.93, alpha: 1))            // how far the needle is
let text = NSAttributedString(string: "5090", attributes: [
    .font: NSFont.systemFont(ofSize: 190, weight: .heavy).rounded(), .foregroundColor: NSColor.white, .kern: -4])
let ts = text.size()
text.draw(at: NSPoint(x: 512 - ts.width / 2, y: 470 - ts.height / 2 - 30))
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))

extension NSFont {
    func rounded() -> NSFont {
        guard let d = fontDescriptor.withDesign(.rounded) else { return self }
        return NSFont(descriptor: d, size: pointSize) ?? self
    }
}
