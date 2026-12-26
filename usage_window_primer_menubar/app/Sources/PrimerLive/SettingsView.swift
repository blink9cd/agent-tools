// The Settings disclosure content: the Primer agent switch, each target's usage and ping
// switches, and Start at login.
//
// Excluded from coverage as a real-host seam: SwiftUI switch wiring only.
import MenubarKitViews
import SwiftUI

/// Settings switches for the primer launchd agent, which targets' usage to show,
/// which targets to ping, and Start at login.
struct SettingsView: View {
  @ObservedObject var state: AppState

  var body: some View {
    SettingsStack {
      if case .failure(let problem) = state.settings {
        VStack(alignment: .leading, spacing: 4) {
          NoteLine(text: "Switches disabled: \(problem.text)")
          HStack {
            Spacer()
            Button("Repair Settings") {
              state.repairTraySettings()
            }
            .controlSize(.small)
          }
          .padding(.horizontal, 10)
        }
      }
      SectionHeader("AGENTS")
      switchRow(
        id: state.primerLabel,
        name: "Primer agent",
        isOn: state.primerOn,
        action: { state.togglePrimer() })
      SectionHeader("SHOW USAGE")
      ForEach(state.menu.usageToggles, id: \.id) { toggle in
        switchRow(
          id: AppState.usageSwitchID(toggle.id),
          name: toggle.label,
          isOn: toggle.enabled,
          action: { state.toggleUsage(toggle.id) })
      }
      SectionHeader("SEND PINGS")
      ForEach(state.menu.pingToggles, id: \.id) { toggle in
        switchRow(
          id: AppState.pingSwitchID(toggle.id),
          name: toggle.label,
          isOn: toggle.enabled,
          action: { state.togglePings(toggle.id) })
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
    if let failure = state.failures[id] {
      DismissibleNoteLine(text: failure) { state.dismissSwitchFailure(id) }
    }
  }
}
