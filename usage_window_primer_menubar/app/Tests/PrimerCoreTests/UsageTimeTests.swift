import Foundation
import Testing

@testable import PrimerCore

private let newYork: Calendar = {
  var calendar = Calendar(identifier: .gregorian)
  calendar.timeZone = TimeZone(identifier: "America/New_York") ?? .gmt
  return calendar
}()

/// The instant written `text`, which must be a valid ISO 8601 one.
private func at(_ text: String) throws -> Date {
  try #require(ISOInstant.instant(text))
}

@Test(arguments: [
  // Later the same day, by the calendar's own time zone, across the UTC midnight.
  ("2026-06-15T23:30:00-04:00", "resets 11:30 PM"),
  ("2026-06-15T13:07:00-04:00", "resets 1:07 PM"),
  // After midnight, though only hours away.
  ("2026-06-16T00:05:00-04:00", "resets Tue 12:05 AM"),
  ("2026-06-21T15:00:00-04:00", "resets Sun 3:00 PM"),
  // The same weekday next week, just inside seven days, then the seventh day exactly.
  ("2026-06-22T11:59:00-04:00", "resets Mon 11:59 AM"),
  ("2026-06-22T12:00:00-04:00", "resets Mon 12:00 PM"),
  ("2026-06-22T12:01:00-04:00", "resets Jun 22 12:01 PM"),
  ("2026-12-27T15:00:00-05:00", "resets Dec 27 3:00 PM"),
  ("2027-01-02T09:00:00-05:00", "resets Jan 2 9:00 AM"),
])
func resetWordingNamesTheDayOnlyAsFarAsNeeded(reset: String, expected: String) throws {
  let now = try at("2026-06-15T12:00:00-04:00")
  #expect(UsageTime.resetText(try at(reset), now: now, calendar: newYork) == expected)
}

@Test func aPastPresentOrUnknownResetHasNoWording() throws {
  let now = try at("2026-06-15T12:00:00-04:00")
  #expect(UsageTime.resetText(nil, now: now, calendar: newYork) == nil)
  #expect(UsageTime.resetText(now, now: now, calendar: newYork) == nil)
  #expect(
    UsageTime.resetText(now.addingTimeInterval(-60), now: now, calendar: newYork) == nil)
}

@Test func resetWordingIsGregorianWhateverTheUsersCalendar() throws {
  var hebrew = Calendar(identifier: .hebrew)
  hebrew.timeZone = newYork.timeZone
  let now = try at("2026-06-15T12:00:00-04:00")
  let text = UsageTime.resetText(
    try at("2026-12-27T15:00:00-05:00"), now: now, calendar: hebrew)
  #expect(text == "resets Dec 27 3:00 PM")
}

@Test func sevenDaysAreCalendarDaysAcrossAClockChange() throws {
  // Clocks go back on Nov 1, 2026, so these seven days last 169 hours.
  let now = try at("2026-10-28T12:00:00-04:00")
  let reset = try at("2026-11-04T11:30:00-05:00")
  #expect(UsageTime.resetText(reset, now: now, calendar: newYork) == "resets Wed 11:30 AM")
}

/// Each age in seconds, with its wording.
private let ages: [(Double, String)] = [
  (-30, "<1m ago"), (59, "<1m ago"), (60, "1m ago"), (720, "12m ago"), (3599, "59m ago"),
  (3600, "1h ago"), (86_399, "23h ago"), (86_400, "1d ago"), (259_200, "3d ago"),
]

@Test(arguments: ages)
func agesUseOneUnit(seconds: Double, expected: String) {
  let now = Date(timeIntervalSince1970: 1_781_524_800)
  #expect(UsageTime.age(of: now.addingTimeInterval(-seconds), now: now) == expected)
}
