import CoreGraphics
import Testing

@testable import PrimerCore

@Test func primerMarkGeometryPinsGridArcAndSpark() {
  #expect(PrimerMark.grid == 24)
  #expect(PrimerMark.center == CGPoint(x: 12, y: 12))
  #expect(PrimerMark.arcSweepDegrees == 300)
  #expect(PrimerMark.arcRadius > PrimerMark.sparkOuterRadius)
  #expect(PrimerMark.dockIconSize == 128)
  #expect(PrimerMark.dockCornerRadius > 0)

  let arcBounds = PrimerMark.arcPath.boundingBoxOfPath
  #expect(arcBounds.width > 16 && arcBounds.height > 16)
  #expect(arcBounds.minX >= 0 && arcBounds.maxX <= PrimerMark.grid)
  #expect(arcBounds.minY >= 0 && arcBounds.maxY <= PrimerMark.grid)

  let sparkBounds = PrimerMark.sparkPath.boundingBoxOfPath
  #expect(abs(sparkBounds.midX - PrimerMark.center.x) < 0.01)
  #expect(abs(sparkBounds.midY - PrimerMark.center.y) < 0.01)
  #expect(PrimerMark.sparkPath.contains(PrimerMark.center))
  // Corner outside the concave spark must not be inside it.
  #expect(!PrimerMark.sparkPath.contains(CGPoint(x: 16, y: 8)))
}
