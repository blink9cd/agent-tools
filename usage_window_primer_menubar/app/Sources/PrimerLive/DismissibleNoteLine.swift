// Dismissible note line for sticky errors and status notes in `MenuView` and `SettingsView`.
//
// Excluded from coverage as a real-host seam: SwiftUI layout wiring only.
import MenubarKitViews
import SwiftUI

/// Compact note line with a trailing Dismiss button so sticky errors can always be cleared.
struct DismissibleNoteLine: View {
  /// Maximum lines a note wraps to before truncation.
  static let lineLimit = 2

  let text: String
  let onDismiss: @MainActor () -> Void

  var body: some View {
    HStack(alignment: .firstTextBaseline, spacing: 6) {
      Text(verbatim: text)
        .font(.caption)
        .foregroundStyle(.secondary)
        .lineLimit(Self.lineLimit)
        .frame(maxWidth: .infinity, alignment: .leading)
      Button {
        onDismiss()
      } label: {
        Image(systemName: "xmark.circle")
          .font(.caption)
          .foregroundStyle(.secondary)
      }
      .buttonStyle(.plain)
      .help("Dismiss")
      .accessibilityLabel("Dismiss message")
    }
    .padding(.leading, 10 + LeadingColumn.width + LeadingColumn.spacing)
    .padding(.trailing, 10)
  }
}
