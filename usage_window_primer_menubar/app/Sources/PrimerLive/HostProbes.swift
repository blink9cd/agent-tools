// What the tray reads from the Mac itself: small files, when the Mac last woke, and whether a
// tick is running.
//
// Excluded from coverage as a real-host seam; `PrimerLiveSmokeTests` runs all three for real.
import Foundation
import PrimerCore

/// Reads one small regular file without following symlinks and under an explicit byte cap.
enum LocalFileReader {
  static let notRegularFile = "not a regular file"
  private static let chunkSize = 64 * 1024

  static func read(_ path: String, limit: Int) -> FileRead {
    let descriptor = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW)
    guard descriptor >= 0 else {
      return errno == ENOENT ? .missing : .failed(reason(errno))
    }
    defer { close(descriptor) }
    var info = stat()
    guard fstat(descriptor, &info) == 0 else { return .failed(reason(errno)) }
    guard info.st_mode & S_IFMT == S_IFREG else { return .failed(notRegularFile) }
    guard info.st_size <= limit else { return .tooLarge }
    return readAll(descriptor, limit: limit)
  }

  private static func readAll(_ descriptor: Int32, limit: Int) -> FileRead {
    var kept = Data()
    var buffer = [UInt8](repeating: 0, count: chunkSize)
    while true {
      let count = Darwin.read(descriptor, &buffer, buffer.count)
      if count < 0, errno == EINTR { continue }
      guard count >= 0 else { return .failed(reason(errno)) }
      guard count > 0 else { return .data(kept) }
      kept.append(contentsOf: buffer[0..<count])
      if kept.count > limit { return .tooLarge }
    }
  }

  private static func reason(_ code: Int32) -> String {
    String(cString: strerror(code))
  }
}

/// When this Mac last woke or started.
enum AwakeSince {
  /// The later of the last wake and the last start, as the kernel keeps them, or nil when it
  /// gives neither. The wake time is zero until the first sleep since the start.
  static func now() -> Date? {
    let seconds = ["kern.boottime", "kern.waketime"].map(kernelSeconds).max() ?? 0
    return seconds > 0 ? Date(timeIntervalSince1970: TimeInterval(seconds)) : nil
  }

  private static func kernelSeconds(_ name: String) -> Int {
    var value = timeval()
    var size = MemoryLayout<timeval>.size
    guard sysctlbyname(name, &value, &size, nil, 0) == 0 else { return 0 }
    return value.tv_sec
  }
}

/// The lock a primer tick holds in its state directory while it runs (`tick_lock.py`).
enum TickLock {
  private static let fileName = "tick.lock"

  /// Whether a tick is running now; false when that cannot be read.
  ///
  /// Asking takes the lock for an instant when it is free, and a tick starting in that instant
  /// would skip its turn. So this is asked only while the menu says a check is running.
  static func isHeld(inStateDir stateDir: String) -> Bool {
    let path = (stateDir as NSString).appendingPathComponent(fileName)
    let descriptor = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW)
    guard descriptor >= 0 else { return false }
    defer { close(descriptor) }
    return flock(descriptor, LOCK_SH | LOCK_NB) != 0 && errno == EWOULDBLOCK
  }

  /// Hold `tick.lock` exclusively for the duration of `body`, matching `tick_lock.py`.
  ///
  /// Returns `Commands.skippedNote` when another tick holds the lock. Fails closed on
  /// symlinks, non-regular files, directory swaps, or unexpected lock errors.
  static func withExclusiveLock<T>(
    inStateDir stateDir: String,
    _ body: () -> Result<T, LocalRecoveryError>
  ) -> Result<T, LocalRecoveryError> {
    var dirInfo = stat()
    if lstat(stateDir, &dirInfo) != 0 {
      let code = errno
      if code == ENOENT { return body() }
      return .failure("cannot inspect state directory: \(String(cString: strerror(code)))")
    }
    guard (dirInfo.st_mode & S_IFMT) == S_IFDIR else {
      return .failure("state directory is not a real directory")
    }
    let path = (stateDir as NSString).appendingPathComponent(fileName)
    let openResult = openLockDescriptor(at: path)
    let descriptor: Int32
    switch openResult {
    case .failure(let error):
      return .failure(error)
    case .success(let openedFD):
      descriptor = openedFD
    }
    defer { close(descriptor) }
    guard fchmod(descriptor, 0o600) == 0 else {
      let code = errno
      return .failure("cannot lock \(fileName): \(String(cString: strerror(code)))")
    }
    if flock(descriptor, LOCK_EX | LOCK_NB) != 0 {
      let code = errno
      if code == EWOULDBLOCK {
        return .failure(LocalRecoveryError(Commands.skippedNote))
      }
      return .failure("cannot lock \(fileName): \(String(cString: strerror(code)))")
    }
    return body()
  }

  private static func openLockDescriptor(at path: String) -> Result<Int32, LocalRecoveryError> {
    var before = stat()
    let hasExisting = lstat(path, &before) == 0
    if hasExisting {
      guard (before.st_mode & S_IFMT) == S_IFREG else {
        return .failure("cannot lock \(fileName): not a regular file")
      }
    } else if errno != ENOENT {
      let code = errno
      return .failure("cannot inspect \(fileName): \(String(cString: strerror(code)))")
    }
    let baseFlags: Int32 = O_RDWR | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC | O_NOCTTY
    let flags = hasExisting ? baseFlags : (baseFlags | O_CREAT | O_EXCL)
    let descriptor = open(path, flags, 0o600)
    guard descriptor >= 0 else {
      let code = errno
      return .failure("cannot lock \(fileName): \(String(cString: strerror(code)))")
    }
    var opened = stat()
    guard fstat(descriptor, &opened) == 0,
      (opened.st_mode & S_IFMT) == S_IFREG
    else {
      close(descriptor)
      return .failure("cannot lock \(fileName): not a regular file")
    }
    if hasExisting,
      opened.st_dev != before.st_dev || opened.st_ino != before.st_ino
    {
      close(descriptor)
      return .failure("cannot lock \(fileName): replaced between check and open")
    }
    return .success(descriptor)
  }
}
