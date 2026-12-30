// Native notification wiring for `AppState`: permission sync, alert-notice hand-off, and
// click routing to the status window.
//
// Excluded from coverage as a real-host seam: delegates to `MenubarNotifier`.
import MenubarKitCore
import MenubarKitViews

extension AppState {
  /// Configure and start `MenubarNotifier` beside `stateFile`.
  func startNotifier(beside stateFile: String) {
    notifier.onOpen = { [weak self] in self?.openStatusWindow() }
    notifier.configure(
      permissionFile: NotificationsPermissionFile.path(beside: stateFile),
      noticeFile: AlertNotice.path(beside: stateFile))
    Task {
      await notifier.start()
    }
  }

  /// Handle a `usage-window-primer://alert` hand-off by posting the latest alert notice.
  public func handleAlertURL() {
    Task {
      await notifier.postLatestNotice()
    }
  }

  /// Re-sync notification authorization status to `app-notifications.json`.
  public func syncNotificationPermission() {
    Task {
      await notifier.syncPermission()
    }
  }
}
