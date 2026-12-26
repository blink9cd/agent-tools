// The STATUS section's rows: Checks, then one headed group per target, all set in the
// same three columns.
//
// Excluded from coverage as a real-host seam: it only draws the strings it is given.
import MenubarKitViews
import PrimerCore
import SwiftUI

/// The STATUS section's content, drawn as one table so every group's columns line up.
struct StatusTable: View {
  let lines: [StatusLine]
  let groups: [UsageGroup]

  var body: some View {
    ForEach(lines, id: \.label) { line in
      UsageRowView(row: UsageRow(label: line.label, value: line.value, warn: line.warn))
    }
    ForEach(groups, id: \.id) { group in
      VStack(alignment: .leading, spacing: MenuLayout.sectionRowSpacing) {
        UsageGroupHeading(name: group.name)
        // Two scoped limits may share a label, so a row is known by its place.
        ForEach(Array(group.rows.enumerated()), id: \.offset) { _, row in
          UsageRowView(row: row)
        }
      }
      .padding(.top, UsageGroupHeading.gapAbove)
    }
  }
}

/// A group's heading, set as the kit sets a section's: small, bold, and secondary.
private struct UsageGroupHeading: View {
  /// The extra gap that sets a group off from the rows above it, in points.
  static let gapAbove: CGFloat = 4

  let name: String

  var body: some View {
    Text(verbatim: name.uppercased()).font(.caption2.bold()).foregroundStyle(.secondary)
      .lineLimit(1).truncationMode(.tail)
      .padding(.horizontal, UsageRowView.inset)
      .accessibilityLabel(Text(verbatim: name))
      .accessibilityAddTraits(.isHeader)
  }
}

/// One row: fixed label and value columns, then the reset filling what is left. A row with no
/// reset lets its value use that width.
struct UsageRowView: View {
  /// The label column's width, in points: "Weekly" and a model's short name.
  static let labelWidth: CGFloat = 120
  /// The value column's width, in points: "not reported".
  static let valueWidth: CGFloat = 90
  /// The row's sideways inset, as the kit's rows have.
  static let inset: CGFloat = 10

  let row: UsageRow

  var body: some View {
    HStack(spacing: LeadingColumn.spacing) {
      cell(row.label).frame(width: Self.labelWidth, alignment: .leading)
      if let reset = row.reset {
        value.frame(width: Self.valueWidth, alignment: .leading)
        cell(reset).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
      } else {
        value.frame(maxWidth: .infinity, alignment: .leading)
      }
    }
    .padding(.horizontal, Self.inset)
    .accessibilityElement(children: .combine)
  }

  private var value: some View {
    cell(row.value).foregroundStyle(row.warn ? Color.orange : Color.secondary)
  }

  private func cell(_ text: String) -> some View {
    Text(verbatim: text).monospacedDigit().lineLimit(1).truncationMode(.tail)
  }
}
