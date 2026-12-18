// The menu-bar application entry point: hosts the window-style MenuBarExtra. The app's icon
// is the bundle's AppIcon.icns; nothing overrides it at run time.
//
// Excluded from coverage as a real-host seam: SwiftUI and AppKit lifecycle only.
import MenubarKitViews
import PrimerLive
import SwiftUI

/// Usage Window Primer menu-bar app.
struct UsageWindowPrimerApp: App {
  @StateObject private var state = AppState.live()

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
