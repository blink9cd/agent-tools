// Native AppKit/CoreGraphics drawing for the monochrome primer mark: a 16x16 monochrome
// template glyph for the menu bar. The app's icon is the bundle's AppIcon.icns, not drawn here.
//
// Excluded from coverage as a real-host seam: AppKit drawing only; geometry lives in
// PrimerCore's `PrimerMark` and pixels are checked by `PrimerLiveSmokeTests`.
import AppKit
import CoreGraphics
import PrimerCore

/// Draws the primer mark (open 300-degree rolling-window arc + centered 4-point AI spark)
/// natively for the menu bar.
public enum BarLabel {
  /// Menu-bar glyph side length in points.
  public static let side: CGFloat = 16

  /// Draw the primer mark onto `context`, scaled from `PrimerMark.grid` into `rect`.
  public static func drawMark(in context: CGContext, rect: CGRect, color: CGColor) {
    context.saveGState()
    let scaleX = rect.width / PrimerMark.grid
    let scaleY = rect.height / PrimerMark.grid
    context.translateBy(x: rect.minX, y: rect.minY)
    context.scaleBy(x: scaleX, y: scaleY)

    context.setStrokeColor(color)
    context.setLineWidth(PrimerMark.arcLineWidth)
    context.setLineCap(.round)
    context.addPath(PrimerMark.arcPath)
    context.strokePath()

    context.setFillColor(color)
    context.addPath(PrimerMark.sparkPath)
    context.fillPath()
    context.restoreGState()
  }

  /// Monochrome 16x16 template glyph for `BarLabelImage`, tinted automatically by the menu bar.
  @Sendable public static func template() -> NSImage {
    let image = NSImage(size: NSSize(width: side, height: side), flipped: true) { rect in
      guard let context = NSGraphicsContext.current?.cgContext else { return false }
      drawMark(in: context, rect: rect, color: NSColor.black.cgColor)
      return true
    }
    image.isTemplate = true
    image.accessibilityDescription = Settings.displayName
    return image
  }
}
