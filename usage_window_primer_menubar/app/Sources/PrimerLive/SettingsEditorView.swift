// In-app Settings editor window: lets GUI users inspect and update `config.json` with
// live validation and atomic writes via `usage_window_primer.py --mode set-config`.
//
// Excluded from coverage as a real-host seam: SwiftUI form layout wiring only.
import MenubarKitViews
import PrimerCore
import SwiftUI

/// In-app Settings editor window bound to `AppState`.
public struct SettingsEditorView: View {
  @ObservedObject var state: AppState

  /// Build the Settings editor window bound to `state`.
  public init(state: AppState) {
    self.state = state
  }

  public var body: some View {
    VStack(alignment: .leading, spacing: 12) {
      header
      Divider()
      editorBody
      Divider()
      footer
    }
    .padding(16)
    .frame(minWidth: 560, minHeight: 500)
    .onAppear {
      state.prepareSettingsEditor()
    }
  }

  private var header: some View {
    VStack(alignment: .leading, spacing: 2) {
      Text("Primer Settings")
        .font(.headline)
      Text("Changes are validated and written atomically to config.json.")
        .font(.subheadline)
        .foregroundStyle(.secondary)
    }
  }

  @ViewBuilder private var editorBody: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 16) {
        if case .failure(let problem) = state.settings {
          settingsUnavailableBanner(problem.text)
        }
        if let loadError = state.configLoadError {
          unavailableConfigBox(loadError)
        } else {
          checksSection
          ForEach($state.configDraft.targets) { $target in
            targetSection($target)
          }
        }
        SettingsLifecycleSection(state: state)
        if !state.configValidationErrors.isEmpty {
          validationBox(state.configValidationErrors)
        }
        if let error = state.configSaveError {
          HStack(spacing: 8) {
            Text(error)
              .font(.callout)
              .foregroundStyle(.red)
              .textSelection(.enabled)
            Spacer()
            Button("Dismiss") { state.dismissConfigSaveError() }
              .controlSize(.small)
          }
        }
        if let message = state.configSaveMessage {
          HStack(spacing: 8) {
            Text(message)
              .font(.callout)
              .foregroundStyle(.green)
            Spacer()
            Button("Dismiss") { state.dismissConfigSaveMessage() }
              .controlSize(.small)
          }
        }
      }
      .frame(maxWidth: .infinity, alignment: .leading)
    }
  }

  private func settingsUnavailableBanner(_ message: String) -> some View {
    HStack(spacing: 8) {
      Image(systemName: "exclamationmark.triangle.fill")
        .foregroundStyle(.orange)
      Text("Tray settings unavailable: \(message)")
        .font(.callout)
      Spacer()
      Button("Repair Settings") {
        state.repairTraySettings()
      }
      .controlSize(.small)
    }
    .padding(10)
    .background(RoundedRectangle(cornerRadius: 6).fill(Color.orange.opacity(0.1)))
  }

  private func unavailableConfigBox(_ loadError: String) -> some View {
    VStack(alignment: .leading, spacing: 10) {
      Label("Configuration unavailable", systemImage: "exclamationmark.triangle.fill")
        .foregroundStyle(.orange)
        .font(.subheadline.weight(.semibold))
      Text(loadError)
        .font(.callout)
        .foregroundStyle(.secondary)
      HStack(spacing: 8) {
        Button(Commands.resetTitle) {
          state.resetConfig { MenuActions.confirm($0) }
        }
        .disabled(state.resetInFlight)
        Button("Retry") {
          state.prepareSettingsEditor()
        }
      }
    }
    .padding(12)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(RoundedRectangle(cornerRadius: 6).fill(Color.orange.opacity(0.08)))
  }

  private var checksSection: some View {
    GroupBox("Checks") {
      VStack(alignment: .leading, spacing: 10) {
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
          if state.scheduleNeedsApply {
            Button("Apply Schedule") {
              state.applyScheduleNow()
            }
            .disabled(state.configSaveInFlight || !state.canSwitch)
          }
        }
        Text(
          state.primerOn
            ? "Saving a new poll interval updates the OS scheduler without resetting targets."
            : "Primer agent is off; Apply Schedule loads and enables the scheduler job."
        )
        .font(.caption)
        .foregroundStyle(.secondary)
        HStack {
          Text("Earliest start")
            .frame(width: 120, alignment: .leading)
          TextField("ISO 8601 local or UTC (empty for none)", text: $state.configDraft.startText)
            .textFieldStyle(.roundedBorder)
          TimestampPickerButton(text: $state.configDraft.startText)
          Button("Clear") {
            state.configDraft.startText = ""
          }
          .disabled(state.configDraft.startText.isEmpty)
        }
      }
      .padding(6)
    }
  }

  private func targetSection(_ target: Binding<TargetDraft>) -> some View {
    GroupBox(target.wrappedValue.label) {
      VStack(alignment: .leading, spacing: 8) {
        HStack(spacing: 24) {
          Toggle("Show usage", isOn: target.showUsage)
          Toggle("Send pings", isOn: target.enabled)
        }
        HStack {
          Text("CLI path")
            .frame(width: 120, alignment: .leading)
          TextField("Auto-detected when enabled", text: target.binaryPath)
            .textFieldStyle(.roundedBorder)
          Button("Detect") {
            state.detectBinary(for: target.wrappedValue.id)
          }
          Button("Choose…") {
            state.chooseBinary(for: target.wrappedValue.id)
          }
        }
        HStack {
          Text("Model")
            .frame(width: 120, alignment: .leading)
          TextField("Model name", text: target.model)
            .textFieldStyle(.roundedBorder)
        }
        HStack {
          Text("Prompt")
            .frame(width: 120, alignment: .leading)
          TextField("At least two words", text: target.prompt)
            .textFieldStyle(.roundedBorder)
        }
        HStack {
          Text("Weekly floor (%)")
            .frame(width: 120, alignment: .leading)
          TextField("0", text: target.weeklyFloorPercentText)
            .textFieldStyle(.roundedBorder)
            .frame(width: 90)
          Text("Skip priming at or below this weekly remaining percentage.")
            .font(.caption)
            .foregroundStyle(.secondary)
        }
      }
      .padding(6)
    }
  }

  private func validationBox(_ errors: [String]) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      ForEach(errors, id: \.self) { error in
        Text("• \(error)")
          .font(.callout)
          .foregroundStyle(.red)
      }
    }
    .padding(10)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(RoundedRectangle(cornerRadius: 6).fill(Color.red.opacity(0.08)))
  }

  private var footer: some View {
    HStack {
      Button("Revert") {
        state.prepareSettingsEditor()
      }
      .disabled(state.configSaveInFlight)
      Spacer()
      if state.configSaveInFlight {
        ProgressView()
          .controlSize(.small)
      }
      Button("Save Settings") {
        state.saveConfigDraft()
      }
      .buttonStyle(.borderedProminent)
      .disabled(state.configSaveInFlight || state.configLoadError != nil || !state.canSwitch)
    }
  }
}
