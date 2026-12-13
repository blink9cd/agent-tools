// Native AppKit/CoreGraphics drawing for the monochrome primer mark: a 16x16 monochrome
// template glyph for the menu bar and a 128x128 rounded-squircle Dock icon.
//
// Excluded from coverage as a real-host seam: AppKit drawing only; geometry lives in
// PrimerCore's `PrimerMark` and pixels are checked by `PrimerLiveSmokeTests`.
import AppKit
import CoreGraphics
import PrimerCore

/// Draws the primer mark (open 300-degree rolling-window arc + centered 4-point AI spark)
/// natively for both the menu bar and the Dock icon.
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

  /// Native 128x128 rounded-squircle Dock icon showing the primer mark, assigned to
  /// `NSApplication.shared.applicationIconImage` at startup.
  @Sendable public static func dockIcon() -> NSImage {
    let size = PrimerMark.dockIconSize
    let image = NSImage(size: NSSize(width: size, height: size), flipped: true) { rect in
      guard let context = NSGraphicsContext.current?.cgContext else { return false }
      let inset: CGFloat = 8
      let squircleRect = rect.insetBy(dx: inset, dy: inset)
      let squircle = CGPath(
        roundedRect: squircleRect,
        cornerWidth: PrimerMark.dockCornerRadius,
        cornerHeight: PrimerMark.dockCornerRadius,
        transform: nil)
      context.saveGState()
      context.addPath(squircle)
      context.setFillColor(CGColor(red: 0.11, green: 0.13, blue: 0.17, alpha: 1.0))
      context.fillPath()
      context.restoreGState()

      let markRect = squircleRect.insetBy(dx: 16, dy: 16)
      drawMark(
        in: context, rect: markRect, color: CGColor(red: 0.96, green: 0.97, blue: 0.99, alpha: 1.0))
      return true
    }
    image.isTemplate = false
    image.accessibilityDescription = Settings.displayName
    return image
  }
}
