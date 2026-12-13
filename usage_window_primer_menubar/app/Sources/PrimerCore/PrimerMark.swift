import CoreGraphics

/// Pure geometry for the primer mark: an open 300-degree rolling-window arc enclosing a
/// centered 4-point AI spark, defined on a 24x24 grid with y running downward.
///
/// Drawn natively in `BarLabel` as both a 16x16 monochrome template image for the menu bar and
/// a 128x128 rounded-squircle Dock icon, with zero external image assets required.
public enum PrimerMark {
  /// Side length of the design grid.
  public static let grid: CGFloat = 24
  /// Center of the 24x24 grid.
  public static let center = CGPoint(x: 12, y: 12)
  /// Radius of the rolling-window arc.
  public static let arcRadius: CGFloat = 9.0
  /// Stroke width of the rolling-window arc on the 24-unit grid.
  public static let arcLineWidth: CGFloat = 2.2
  /// Starting angle of the arc in degrees (2 o'clock in y-down coordinates).
  public static let arcStartDegrees: CGFloat = -30
  /// Sweep of the open rolling-window arc in degrees (leaving a 60-degree opening).
  public static let arcSweepDegrees: CGFloat = 300
  /// Outer tip radius of the centered 4-point AI spark.
  public static let sparkOuterRadius: CGFloat = 5.4
  /// Side length of the rendered Dock icon in points.
  public static let dockIconSize: CGFloat = 128
  /// Corner radius of the Dock icon's rounded squircle.
  public static let dockCornerRadius: CGFloat = 28

  /// Open 300-degree rolling-window arc path on the 24-unit grid.
  public static var arcPath: CGPath {
    let path = CGMutablePath()
    let start = arcStartDegrees * .pi / 180
    let end = (arcStartDegrees + arcSweepDegrees) * .pi / 180
    path.addArc(
      center: center, radius: arcRadius, startAngle: start, endAngle: end, clockwise: false)
    return path
  }

  /// Centered 4-point concave AI spark path on the 24-unit grid.
  public static var sparkPath: CGPath {
    let path = CGMutablePath()
    let top = CGPoint(x: center.x, y: center.y - sparkOuterRadius)
    let right = CGPoint(x: center.x + sparkOuterRadius, y: center.y)
    let bottom = CGPoint(x: center.x, y: center.y + sparkOuterRadius)
    let left = CGPoint(x: center.x - sparkOuterRadius, y: center.y)
    path.move(to: top)
    path.addQuadCurve(to: right, control: center)
    path.addQuadCurve(to: bottom, control: center)
    path.addQuadCurve(to: left, control: center)
    path.addQuadCurve(to: top, control: center)
    path.closeSubpath()
    return path
  }
}
