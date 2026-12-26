// In-app Doctor / Preflight window: displays structured checks from
// `usage_window_primer.py --mode doctor --format json` with traffic-light indicators,
// remediation hints, and a Run Again action.
//
// Excluded from coverage as a real-host seam: SwiftUI layout wiring only.
import AppKit
import MenubarKitCore
import MenubarKitViews
import PrimerCore
import SwiftUI

/// Window identifiers for in-app auxiliary windows hosted by `UsageWindowPrimerApp`.
public enum PrimerWindowID {
  /// Window ID for the in-app Doctor / Preflight view.
  public static let doctor = "primer-doctor"
  /// Window ID for the in-app Settings editor.
  public static let settingsEditor = "primer-settings-editor"
}

/// In-app Doctor / Preflight window content bound to `AppState`.
public struct DoctorWindowView: View {
  @ObservedObject var state: AppState
  @Environment(\.openWindow) private var openWindow

  /// Build the Doctor window bound to `state`.
  public init(state: AppState) {
    self.state = state
  }

  public var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      header
      Divider()
      content
      Divider()
      footer
    }
    .padding(16)
    .frame(minWidth: 520, minHeight: 360)
    .onAppear {
      if state.doctorReport == nil && !state.doctorInFlight {
        state.runDoctor()
      }
    }
  }

  private var header: some View {
    HStack(spacing: 10) {
      if let report = state.doctorReport {
        LightDot(light: report.light)
      }
      VStack(alignment: .leading, spacing: 2) {
        Text("Doctor / Preflight")
          .font(.headline)
        Text(headerSubtitle)
          .font(.subheadline)
          .foregroundStyle(.secondary)
      }
      Spacer()
      if state.doctorInFlight {
        ProgressView()
          .controlSize(.small)
      }
    }
  }

  private var headerSubtitle: String {
    if state.doctorInFlight {
      return "Running preflight checks…"
    }
    if let report = state.doctorReport {
      return report.summary
    }
    if let error = state.doctorError {
      return error
    }
    return "Checks runtime, permissions, configuration, scheduler, and target CLIs."
  }

  @ViewBuilder private var content: some View {
    if let error = state.doctorError {
      VStack(alignment: .leading, spacing: 10) {
        Label("Doctor could not complete", systemImage: "exclamationmark.triangle.fill")
          .foregroundStyle(.orange)
          .font(.subheadline.weight(.semibold))
        Text(error)
          .font(.callout)
          .foregroundStyle(.secondary)
          .textSelection(.enabled)
        HStack(spacing: 8) {
          Button("Dismiss") {
            state.dismissDoctorError()
          }
          Button("Open Log") {
            state.openLog()
          }
          .disabled(!state.canOpenLog)
        }
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    } else if let report = state.doctorReport {
      VStack(alignment: .leading, spacing: 8) {
        if let actionError = state.doctorActionError {
          HStack(spacing: 8) {
            Text(actionError)
              .font(.caption)
              .foregroundStyle(.red)
              .textSelection(.enabled)
            Spacer()
            Button("Dismiss") {
              state.dismissDoctorActionError()
            }
            .controlSize(.small)
          }
          .padding(8)
          .background(RoundedRectangle(cornerRadius: 6).fill(Color.red.opacity(0.08)))
        }
        ScrollView {
          VStack(alignment: .leading, spacing: 10) {
            ForEach(report.checks) { check in
              checkRow(check)
            }
          }
          .frame(maxWidth: .infinity, alignment: .leading)
        }
      }
    } else if state.doctorInFlight {
      Text("Starting preflight checks…")
        .foregroundStyle(.secondary)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .center)
    } else {
      VStack(spacing: 10) {
        Text("No preflight report yet.")
          .foregroundStyle(.secondary)
        Button("Run Checks") {
          state.runDoctor()
        }
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .center)
    }
  }

  private func checkRow(_ check: DoctorCheck) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      HStack(alignment: .firstTextBaseline, spacing: 8) {
        LightDot(light: check.light)
        Text(check.label)
          .font(.subheadline.weight(.semibold))
        Spacer()
        Text(check.status.rawValue.uppercased())
          .font(.caption.monospaced())
          .foregroundStyle(.secondary)
      }
      Text(check.detail)
        .font(.callout)
        .foregroundStyle(.secondary)
        .textSelection(.enabled)
        .padding(.leading, 15)
      let actionButton: (id: String, title: String)? =
        check.status != .passed
        ? check.actionId.flatMap { id in
          DoctorActionID.buttonTitle(for: id).map { (id: id, title: $0) }
        }
        : nil
      if check.fix != nil || actionButton != nil {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
          if let fix = check.fix {
            Text("Fix: \(fix)")
              .font(.caption)
              .foregroundStyle(.orange)
              .textSelection(.enabled)
          }
          Spacer()
          if let actionButton {
            Button(actionButton.title) {
              performAction(actionButton.id)
            }
            .controlSize(.small)
            .disabled(actionButton.id == DoctorActionID.pingNow && state.pingInFlight)
          }
        }
        .padding(.leading, 15)
      }
    }
    .padding(10)
    .background(RoundedRectangle(cornerRadius: 6).fill(Color.secondary.opacity(0.08)))
  }

  private func performAction(_ actionID: String) {
    switch actionID {
    case DoctorActionID.resetConfig:
      state.resetConfig(
        confirm: { MenuActions.confirm($0) },
        then: { state.runDoctor() }
      )
    case DoctorActionID.moveStateAside:
      state.setStateAside {
        state.runDoctor()
      }
    case DoctorActionID.enableAgent:
      state.enablePrimerAgent {
        state.runDoctor()
      }
    case DoctorActionID.openSettingsEditor:
      state.prepareSettingsEditor()
      openWindow(id: PrimerWindowID.settingsEditor)
      NSApp.activate(ignoringOtherApps: true)
    case DoctorActionID.applySchedule:
      state.applyScheduleNow {
        state.runDoctor()
      }
    case DoctorActionID.repairSettings:
      state.repairTraySettings {
        state.runDoctor()
      }
    case DoctorActionID.openStateDir:
      state.openStateFolder()
    case DoctorActionID.pingNow:
      runPingNowFromDoctor()
    default:
      break
    }
  }

  private func runPingNowFromDoctor() {
    let appState = state
    appState.doctorActionError = nil
    appState.pingNow { [weak appState] in
      guard let appState else { return }
      if let failure = appState.pingFailure {
        appState.doctorActionError = failure
      }
      appState.runDoctor()
    }
  }

  private var footer: some View {
    HStack {
      Text(state.stateDir)
        .font(.caption.monospaced())
        .foregroundStyle(.secondary)
        .lineLimit(1)
        .truncationMode(.middle)
      Spacer()
      Button("Open Log") {
        state.openLog()
      }
      .disabled(!state.canOpenLog)
      Button("Run Again") {
        state.runDoctor()
      }
      .disabled(state.doctorInFlight)
    }
  }
}
