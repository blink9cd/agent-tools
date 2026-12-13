// The Settings disclosure content: Primer agent switch, per-target toggles, and Start at login.
//
// Excluded from coverage as a real-host seam: SwiftUI switch wiring only.
import MenubarKitViews
import SwiftUI

/// Settings switches for the primer launchd agent, per-target priming toggles, and Start at login.
struct SettingsView: View {
  @ObservedObject var state: AppState

  var body: some View {
    SettingsStack {
      SectionHeader("AGENTS")
      switchRow(
        id: state.primerLabel,
        name: "Primer agent",
        isOn: state.primerOn,
        action: { state.togglePrimer() })
      SectionHeader("TARGETS")
      ForEach(state.menu.targetToggles, id: \.id) { toggle in
        switchRow(
          id: AppState.targetSwitchID(toggle.id),
          name: toggle.label,
          isOn: toggle.enabled,
          action: { state.toggleTarget(toggle.id) })
      }
      SectionHeader("APP")
      switchRow(
        id: AppState.loginID,
        name: "Start at login",
        isOn: state.loginOn,
        action: { state.toggleLogin() })
    }
  }

  @ViewBuilder
  private func switchRow(id: String, name: String, isOn: Bool, action: @escaping () -> Void)
    -> some View
  {
    SwitchRow(
      name: name,
      isOn: isOn,
      pending: state.pending.contains(id),
      failure: state.failures[id],
      action: action
    )
    .disabled(!state.canSwitch)
    if let failure = state.failures[id] { NoteLine(text: failure) }
  }
}
