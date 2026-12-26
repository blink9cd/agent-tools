import Foundation

/// The primer's own limits on `config.json` (its `store_fields.py`) that JSON decoding alone
/// does not hold. A config it refuses sends no ping, so the tray must not read one as good.
/// Both are tested on one table, the primer's `tests/config_cases.json`.
enum ConfigRules {
  /// The minutes in an hour, which a check interval must divide.
  private static let minutesPerHour = 60

  /// Whether `data` can be the primer's text: UTF-8 without a byte-order mark. Foundation reads
  /// UTF-16 and UTF-32 as well, which either start with a mark or hold a zero byte.
  static func isPlainText(_ data: Data) -> Bool {
    !data.contains(0) && !data.starts(with: [0xEF, 0xBB, 0xBF])
  }

  /// Whether a comma in `data` ends a list or an object, which Foundation lets pass. A comma
  /// inside a string is text.
  static func hasTrailingComma(_ data: Data) -> Bool {
    var isText = false
    var isEscaped = false
    var last: UInt8 = 0
    for byte in data where isText || !" \t\r\n".utf8.contains(byte) {
      if !isText, last == UInt8(ascii: ","), "]}".utf8.contains(byte) { return true }
      if byte == UInt8(ascii: "\""), !isEscaped { isText.toggle() }
      isEscaped = isText && byte == UInt8(ascii: "\\") && !isEscaped
      last = byte
    }
    return false
  }

  /// Whether `data` is an object whose `poll_minutes` is a whole number that divides an hour.
  /// A decoded `Int` cannot tell: it takes 5.0 too. A JSON boolean (`CFBoolean`) also bridges
  /// to `NSNumber` with `intValue == 1`, so it is refused explicitly.
  static func hasWholeInterval(_ data: Data) -> Bool {
    guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
      let number = object["poll_minutes"] as? NSNumber,
      CFGetTypeID(number) != CFBooleanGetTypeID(),
      !CFNumberIsFloatType(number)
    else { return false }
    let minutes = number.intValue
    return minutes > 0 && minutesPerHour.isMultiple(of: minutes)
  }

  /// Whether each of `texts` can go on a command line: none holds a control character.
  static func areSafe(_ texts: String?...) -> Bool {
    texts.allSatisfy { text in
      (text ?? "").unicodeScalars.allSatisfy { $0.properties.generalCategory != .control }
    }
  }

  /// The start time `text` says: `.some(nil)` when absent, and nil when it is none.
  /// Range bounds are enforced by `parseOptionalDate` against `ISOInstant.supportedRange`.
  static func start(_ text: String?) -> Date?? {
    parseOptionalDate(text)
  }
}
