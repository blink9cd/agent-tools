// The menu-bar application entry point: assigns the native primer Dock icon at startup and
// hosts the window-style MenuBarExtra.
//
// Excluded from coverage as a real-host seam: SwiftUI and AppKit lifecycle only.
import AppKit
import MenubarKitViews
import PrimerLive
import SwiftUI

/// Usage Window Primer menu-bar app.
struct UsageWindowPrimerApp: App {
  @StateObject private var state = AppState.live()

  init() {
    NSApplication.shared.applicationIconImage = BarLabel.dockIcon()
  }

  var body: some Scene {
    MenuBarExtra {
      MenuView(state: state)
    } label: {
      BarLabelImage(state: state.bar, template: BarLabel.template, spoken: state.barSpoken)
    }
    .menuBarExtraStyle(.window)
  }
}

UsageWindowPrimerApp.main()
