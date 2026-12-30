// The menu-bar application entry point: hosts the window-style MenuBarExtra. The app's icon
// is the bundle's AppIcon.icns; nothing overrides it at run time.
//
// Excluded from coverage as a real-host seam: SwiftUI and AppKit lifecycle only.
import AppKit
import MenubarKitCore
import MenubarKitViews
import PrimerCore
import PrimerLive
import SwiftUI

private let standaloneMenuWindowID = "standalone-menu"

/// App delegate that handles `usage-window-primer://alert` hand-off URLs, re-syncs
/// notification permission on activation, and opens the standalone menu window when reopened
/// from Spotlight or Applications.
@MainActor
private final class UsageWindowPrimerAppDelegate: NSObject, NSApplicationDelegate {
  let state = AppState.live()
  var openStandaloneMenu: (@MainActor () -> Void)?
  private let fallbackMenuWindow = StandaloneMenuWindowController()

  func applicationDidFinishLaunching(_ notification: Notification) {
    guard !LaunchContext.isLaunchAgent() else { return }
    showStandaloneMenu()
  }

  func application(_ application: NSApplication, open urls: [URL]) {
    if urls.contains(where: { AlertURL.isAlert($0, scheme: Settings.alertScheme) }) {
      state.handleAlertURL()
    }
  }

  func applicationDidBecomeActive(_ notification: Notification) {
    state.syncNotificationPermission()
  }

  func applicationShouldHandleReopen(
    _ sender: NSApplication, hasVisibleWindows flag: Bool
  ) -> Bool {
    showStandaloneMenu()
    return true
  }

  private func showStandaloneMenu() {
    if let openStandaloneMenu {
      openStandaloneMenu()
      NSApplication.shared.activate(ignoringOtherApps: true)
    } else {
      fallbackMenuWindow.show { MenuView(state: state) }
    }
  }
}

/// Observes `AppState` for the menu-bar icon and registers `openWindow` for reopen handling.
private struct PrimerBarLabelView: View {
  @ObservedObject var state: AppState
  let onRegisterOpenWindow: @MainActor (@escaping @MainActor () -> Void) -> Void
  @Environment(\.openWindow) private var openWindow

  var body: some View {
    BarLabelImage(state: state.bar, template: BarLabel.template, spoken: state.barSpoken)
      .onAppear {
        onRegisterOpenWindow { openWindow(id: standaloneMenuWindowID) }
      }
  }
}

/// Usage Window Primer menu-bar app.
struct UsageWindowPrimerApp: App {
  @NSApplicationDelegateAdaptor(UsageWindowPrimerAppDelegate.self) private var delegate

  var body: some Scene {
    MenuBarExtra {
      MenuView(state: delegate.state)
    } label: {
      PrimerBarLabelView(state: delegate.state) { opener in
        delegate.openStandaloneMenu = opener
      }
    }
    .menuBarExtraStyle(.window)
    Window("Usage Window Primer", id: standaloneMenuWindowID) {
      MenuView(state: delegate.state)
        .environment(\.inStandaloneWindow, true)
    }
    .defaultSize(
      width: StandaloneMenuWindowController.defaultSize.width,
      height: StandaloneMenuWindowController.defaultSize.height)
    Window("Doctor / Preflight", id: PrimerWindowID.doctor) {
      DoctorWindowView(state: delegate.state)
    }
    .defaultSize(width: 560, height: 420)
    Window("Primer Settings", id: PrimerWindowID.settingsEditor) {
      SettingsEditorView(state: delegate.state)
    }
    .defaultSize(width: 600, height: 560)
  }
}

UsageWindowPrimerApp.main()
