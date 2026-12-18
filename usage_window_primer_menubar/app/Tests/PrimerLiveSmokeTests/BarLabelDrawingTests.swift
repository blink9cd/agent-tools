import AppKit
import MenubarKitCore
import MenubarKitViews
import PrimerCore
import Testing

@testable import PrimerLive

@MainActor
private func bitmap(width: Int, height: Int, _ draw: () -> Void) -> NSBitmapImageRep {
  guard
    let rep = NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: width, pixelsHigh: height, bitsPerSample: 8,
      samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
      bytesPerRow: 0, bitsPerPixel: 0)
  else { fatalError("bitmap \(width)x\(height)") }
  let appearance = NSAppearance(named: .aqua) ?? NSAppearance.currentDrawing()
  appearance.performAsCurrentDrawingAppearance {
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    draw()
    NSGraphicsContext.restoreGraphicsState()
  }
  return rep
}

@MainActor
@Test func templateGlyphIsSixteenSquareTemplateAndDrawsArcAndSpark() {
  let glyph = BarLabel.template()
  #expect(glyph.size == NSSize(width: 16, height: 16))
  #expect(glyph.isTemplate)
  #expect(glyph.accessibilityDescription == Settings.displayName)

  let scale = 8
  let side = Int(PrimerMark.grid) * scale
  let rep = bitmap(width: side, height: side) {
    glyph.draw(in: NSRect(x: 0, y: 0, width: side, height: side))
  }
  // Center of the 4-point spark is filled.
  let centerAlpha = rep.colorAt(x: 12 * scale, y: 12 * scale)?.alphaComponent ?? 0
  #expect(centerAlpha > 0.9)
  // Bottom of the rolling-window arc (angle 90 deg -> (12, 21)) is filled.
  let arcBottomAlpha = rep.colorAt(x: 12 * scale, y: 21 * scale)?.alphaComponent ?? 0
  #expect(arcBottomAlpha > 0.9)
  // Opening gap at 11 o'clock (~ -120 deg -> (7.5, 4.2)) is clear.
  let gapAlpha =
    rep.colorAt(x: Int(7.5 * CGFloat(scale)), y: Int(4.2 * CGFloat(scale)))?.alphaComponent ?? 1
  #expect(gapAlpha < 0.1)
  // 1 o'clock (~ -60 deg -> (16.5, 4.2)) lies on the arc.
  let oneOClockAlpha =
    rep.colorAt(x: Int(16.5 * CGFloat(scale)), y: Int(4.2 * CGFloat(scale)))?.alphaComponent ?? 0
  #expect(oneOClockAlpha > 0.9)
}

@MainActor
@Test func quietMenuBarStaysTemplateWithoutDotAndDisablesTemplateWithDot() {
  let quiet = BarLabelDrawing.image(
    for: BarState(count: nil, dot: nil), template: BarLabel.template,
    spoken: "Usage Window Primer: Waiting")
  #expect(quiet.isTemplate)

  let attention = BarLabelDrawing.image(
    for: BarState(count: nil, dot: .attention), template: BarLabel.template,
    spoken: "Usage Window Primer: 1 failure")
  #expect(!attention.isTemplate)

  let failed = BarLabelDrawing.image(
    for: BarState(count: nil, dot: .failed), template: BarLabel.template,
    spoken: "Usage Window Primer: Failing (12)")
  #expect(!failed.isTemplate)
}
