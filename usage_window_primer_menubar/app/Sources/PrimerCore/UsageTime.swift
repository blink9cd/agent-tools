import Foundation
import MenubarKitCore

/// The usage rows' times, in the same words in every locale, like the kit's `StatusTime`.
public enum UsageTime {
  /// How many days ahead a weekday alone still names one day.
  private static let weekdayReach = 7
  private static let secondsPerMinute = 60
  private static let secondsPerHour = 3600
  private static let secondsPerDay = 86_400
  /// Each weekday's short name, Sunday first, as the Gregorian calendar numbers them.
  private static let weekdayNames = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
  /// Each month's short name, January first.
  private static let monthNames = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
  ]

  /// When a quota resets: `resets 1:07 AM` the same day, `resets Sun 3:00 PM` within the next
  /// seven days, else `resets Dec 27 3:00 PM`. Nil when the reset is unknown or already past.
  ///
  /// Only `calendar`'s time zone is used: the days are Gregorian ones, as in `StatusTime`. A
  /// reset on today's weekday next week reads unambiguously, since one today has no weekday.
  public static func resetText(_ reset: Date?, now: Date, calendar user: Calendar) -> String? {
    guard let reset, reset > now else { return nil }
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = user.timeZone
    // At its own instant a time reads as today's, so this is the clock alone.
    let clock = StatusTime.text(reset, now: reset, calendar: calendar)
    if calendar.isDate(reset, inSameDayAs: now) { return "resets \(clock)" }
    // Seven calendar days, which a clock change can make 167 or 169 hours. Weekdays and months
    // count from one, so each name's index is one less.
    if let reach = calendar.date(byAdding: .day, value: weekdayReach, to: now), reset <= reach {
      return "resets \(weekdayNames[calendar.component(.weekday, from: reset) - 1]) \(clock)"
    }
    let month = monthNames[calendar.component(.month, from: reset) - 1]
    return "resets \(month) \(calendar.component(.day, from: reset)) \(clock)"
  }

  /// How long before `now` a read was, in its largest whole unit: `<1m ago`, `12m ago`,
  /// `3h ago`, or `2d ago`. A read ahead of `now`, from a clock that moved, is `<1m ago`.
  public static func age(of date: Date, now: Date) -> String {
    let seconds = Int(now.timeIntervalSince(date))
    if seconds < secondsPerMinute { return "<1m ago" }
    if seconds < secondsPerHour { return "\(seconds / secondsPerMinute)m ago" }
    if seconds < secondsPerDay { return "\(seconds / secondsPerHour)h ago" }
    return "\(seconds / secondsPerDay)d ago"
  }
}
