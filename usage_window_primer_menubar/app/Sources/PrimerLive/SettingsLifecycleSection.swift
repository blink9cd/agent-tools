// Setup, scheduler lifecycle, and local timestamp picker helpers for `SettingsEditorView`.
//
// Excluded from coverage as a real-host seam: SwiftUI controls wired to `AppState`.
import Foundation
import MenubarKitViews
import PrimerCore
import SwiftUI

/// Lifecycle controls exposing install (with optional `--last-run`), apply-schedule, and uninstall.
struct SettingsLifecycleSection: View {
  @ObservedObject var state: AppState

  var body: some View {
    GroupBox("Setup & Scheduler") {
      VStack(alignment: .leading, spacing: 10) {
        if state.configLoadError != nil {
          HStack {
            Text("Poll interval")
              .frame(width: 120, alignment: .leading)
            Picker("Poll interval", selection: $state.configDraft.pollMinutes) {
              ForEach(ConfigDraft.pollMinuteChoices, id: \.self) { minutes in
                Text("Every \(minutes) min").tag(minutes)
              }
            }
            .labelsHidden()
            .frame(width: 160)
          }
          HStack(alignment: .top) {
            Text("Enable targets")
              .frame(width: 120, alignment: .leading)
            VStack(alignment: .leading, spacing: 4) {
              ForEach($state.configDraft.targets) { $target in
                Toggle(target.label, isOn: $target.enabled)
              }
            }
          }
        }
        HStack {
          Text("Last run")
            .frame(width: 120, alignment: .leading)
          TextField("Optional ISO 8601 (local or UTC)", text: $state.lastRunText)
            .textFieldStyle(.roundedBorder)
          TimestampPickerButton(text: $state.lastRunText)
          Button("Clear") {
            state.lastRunText = ""
          }
          .disabled(state.lastRunText.isEmpty)
        }
        Text(
          "Install writes fresh defaults for selected targets; Apply Schedule loads/enables "
            + "the scheduler job while preserving targets."
        )
        .font(.caption)
        .foregroundStyle(.secondary)
        HStack(spacing: 10) {
          Button("Install / Reinstall") {
            state.installPrimer { MenuActions.confirm($0) }
          }
          .disabled(state.configSaveInFlight || !state.canSwitch)
          Button("Apply Schedule") {
            state.applyScheduleNow()
          }
          .disabled(state.configSaveInFlight || !state.canSwitch || state.configLoadError != nil)
          Spacer()
          Button("Uninstall Scheduler", role: .destructive) {
            state.uninstallPrimer { MenuActions.confirm($0) }
          }
          .disabled(state.configSaveInFlight || !state.canSwitch)
        }
      }
      .padding(6)
    }
  }
}

/// Compact popover `DatePicker` that writes a naive local ISO 8601 timestamp into `text`.
struct TimestampPickerButton: View {
  @Binding var text: String
  @State private var showing = false
  @State private var chosenDate = Date()

  var body: some View {
    Button("Pick…") {
      if let parsed = ISOInstant.userInstant(
        text.trimmingCharacters(in: .whitespacesAndNewlines))
      {
        chosenDate = parsed
      }
      showing = true
    }
    .popover(isPresented: $showing) {
      VStack(alignment: .leading, spacing: 10) {
        DatePicker("Date & time", selection: $chosenDate)
          .datePickerStyle(.graphical)
        HStack {
          Spacer()
          Button("Cancel") { showing = false }
          Button("Use") {
            text = Self.localISOString(chosenDate)
            showing = false
          }
          .buttonStyle(.borderedProminent)
        }
      }
      .padding(12)
      .frame(width: 300)
    }
  }

  private static func localISOString(_ date: Date) -> String {
    let formatter = DateFormatter()
    formatter.calendar = Calendar(identifier: .gregorian)
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = .current
    formatter.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
    return formatter.string(from: date)
  }
}
