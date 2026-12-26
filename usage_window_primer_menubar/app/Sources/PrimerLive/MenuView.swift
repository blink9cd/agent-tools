// The 420 px menu window: TitleRow, the problem rows, STATUS section (Checks, then a
// group per target), actions (Open Status Window, Open Log, Ping Now), Settings disclosure, and Quit.
//
// Excluded from coverage as a real-host seam: SwiftUI layout wiring only.
import AppKit
import MenubarKitCore
import MenubarKitViews
import PrimerCore
import SwiftUI

/// The menu-bar window content driven by `AppState`.
public struct MenuView: View {
  @ObservedObject var state: AppState
  @Environment(\.openWindow) private var openWindow

  /// Build the menu view bound to `state`.
  public init(state: AppState) {
    self.state = state
  }

  public var body: some View {
    MenuStack {
      TitleRow(title: state.menu.title, version: state.menu.version)
      if case .failure(let problem) = state.settings, !state.settingsBannerDismissed {
        MenuGroup { settingsFailureBanner(problem.text) }
      }
      if !state.menu.healthRows.isEmpty { MenuGroup { health } }
      AcknowledgedGroup(count: state.menu.acknowledgedRows.count) {
        ForEach(state.menu.acknowledgedRows, id: \.problem.id) { row in
          healthRow(row, control: .undo { state.undoAcknowledge(row) })
        }
      }
      MenuSection(
        header: "STATUS",
        isEmpty: state.menu.usageGroups.isEmpty && state.menu.statusRows.isEmpty,
        whenEmpty: .hide
      ) {
        StatusTable(lines: state.menu.statusRows, groups: state.menu.usageGroups)
      }
      actions
      MenuGroup { settings }
      QuitGroup(title: "Quit")
    }
    .menuBarWindow()
    .onAppear { state.menuOpened() }
  }

  /// The rows that need a look, or the row of a primer that is off.
  @ViewBuilder private var health: some View {
    CappedRows(state.menu.healthRows, id: \.problem.id, light: \.light) { row in
      healthRow(
        row, control: row.offersAcknowledge ? .acknowledge { state.acknowledge(row) } : .none)
    }
    AcknowledgeAllItem(
      offered: state.menu.offersAcknowledgeAll, count: state.menu.acknowledgeable.count
    ) { state.acknowledgeAll() }
  }

  /// One row. The tooltip names it in full, since the name column can cut a long one off.
  /// Under a file's row is why its button could not clear it.
  @ViewBuilder private func healthRow(
    _ row: HealthSummary, control: AcknowledgeControl
  ) -> some View {
    ProblemRow(
      light: row.light, name: row.name, detail: row.detail, help: row.name, control: control,
      actions: actions(for: row))
    if row.offersSetAside, let note = state.setAsideNote {
      DismissibleNoteLine(text: note.text) { state.dismissSetAsideNote() }
    }
    if row.offersReset, let note = state.resetNote {
      DismissibleNoteLine(text: note.text) { state.dismissResetNote() }
    }
  }

  private func actions(for row: HealthSummary) -> [RowAction] {
    if row.offersSetAside { return [setAside] }
    return row.offersReset ? [reset] : []
  }

  /// Puts defaults that ping nothing in place of a bad or missing `config.json`, once confirmed.
  private var reset: RowAction {
    RowAction(
      title: Commands.resetTitle,
      help: "Start from settings that ping nothing; a file that is there is kept, renamed",
      pending: state.resetInFlight
    ) { state.resetConfig { MenuActions.confirm($0) } }
  }

  /// Moves an unreadable `state.json` out of the way.
  private var setAside: RowAction {
    RowAction(
      title: "Move Aside",
      help: "Keep this file under another name, so the next check starts clean",
      pending: state.setAsideInFlight
    ) { state.setStateAside() }
  }

  private var actions: some View {
    MenuGroup {
      MenuItem(
        title: "Open Status Window",
        symbol: "doc.text.magnifyingglass",
        shortcut: "o"
      ) { state.openStatusWindow() }
      if let failure = state.openStatusFailure {
        DismissibleNoteLine(text: failure) { state.dismissOpenStatusFailure() }
      }
      MenuItem(
        title: "Open Log",
        symbol: "doc.plaintext",
        enabled: state.canOpenLog
      ) { state.openLog() }
      MenuItem(
        title: "Ping Now",
        symbol: "bolt.fill",
        trailingText: state.pingInFlight ? "Pinging…" : nil,
        closes: false,
        enabled: state.menu.pingNowEnabled,
        shortcut: "p"
      ) { state.pingNow() }
      if let failure = state.pingFailure {
        DismissibleNoteLine(text: failure) { state.dismissPingFailure() }
      }
      MenuItem(
        title: "Doctor / Preflight…",
        symbol: "stethoscope",
        shortcut: "d"
      ) {
        state.runDoctor()
        openWindow(id: PrimerWindowID.doctor)
        NSApp.activate(ignoringOtherApps: true)
      }
      MenuItem(
        title: "Edit Settings…",
        symbol: "slider.horizontal.3",
        shortcut: "e"
      ) {
        state.prepareSettingsEditor()
        openWindow(id: PrimerWindowID.settingsEditor)
        NSApp.activate(ignoringOtherApps: true)
      }
    }
  }

  private func settingsFailureBanner(_ message: String) -> some View {
    VStack(alignment: .leading, spacing: 6) {
      DismissibleNoteLine(text: "Tray settings unavailable: \(message)") {
        state.dismissSettingsBanner()
      }
      HStack {
        Spacer()
        Button("Repair Settings") {
          state.repairTraySettings()
        }
        .controlSize(.small)
      }
      .padding(.horizontal, 10)
    }
    .padding(.vertical, 4)
  }

  @ViewBuilder private var settings: some View {
    MenuItem(
      title: "Settings",
      symbol: "gearshape",
      disclosure: state.settingsOpen,
      closes: false,
      shortcut: ","
    ) { state.settingsOpen.toggle() }
    if state.settingsOpen { SettingsView(state: state) }
  }
}
