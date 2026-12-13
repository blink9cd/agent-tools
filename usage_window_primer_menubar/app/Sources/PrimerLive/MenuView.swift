// The 420 px menu window: TitleRow, conditional HealthRow, STATUS section (per-target rows and
// Schedule), actions (Open Status Window, Open Log, Ping Now), Settings disclosure, and Quit.
//
// Excluded from coverage as a real-host seam: SwiftUI layout wiring only.
import MenubarKitCore
import MenubarKitViews
import PrimerCore
import SwiftUI

/// The menu-bar window content driven by `AppState`.
public struct MenuView: View {
  @ObservedObject var state: AppState

  /// Build the menu view bound to `state`.
  public init(state: AppState) {
    self.state = state
  }

  public var body: some View {
    MenuStack {
      TitleRow(title: state.menu.title, version: state.menu.version)
      if let health = state.menu.healthRow {
        MenuGroup {
          HealthRow(light: health.light, name: health.name, detail: health.detail, help: nil)
        }
      }
      MenuSection(
        header: "STATUS",
        isEmpty: state.menu.targetRows.isEmpty && state.menu.statusRows.isEmpty,
        whenEmpty: .hide
      ) {
        ForEach(state.menu.targetRows, id: \.id) { row in
          StatusRow(label: row.label, value: row.value, warn: row.warn)
        }
        ForEach(state.menu.statusRows, id: \.label) { line in
          StatusRow(label: line.label, value: line.value, warn: line.warn)
        }
      }
      actions
      MenuGroup { settings }
      QuitGroup(title: "Quit")
    }
    .menuBarWindow()
    .onAppear { state.menuOpened() }
  }

  private var actions: some View {
    MenuGroup {
      MenuItem(
        title: "Open Status Window",
        symbol: "doc.text.magnifyingglass",
        shortcut: "o"
      ) { state.openStatusWindow() }
      if let failure = state.openStatusFailure { NoteLine(text: failure) }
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
      if let failure = state.pingFailure { NoteLine(text: failure) }
      if case .failure(let problem) = state.settings { NoteLine(text: problem.text) }
    }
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
