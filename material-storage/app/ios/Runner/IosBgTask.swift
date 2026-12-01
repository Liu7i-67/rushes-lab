import Flutter
import UIKit

/// IosBgTask — beginBackgroundTask 续命桥(MethodChannel `ms/ios_bg_task`,A2/F5)。
/// 入伍编排切后台时 Dart 侧 begin 申请续命,完成/到期 end;系统到期经
/// expirationHandler 回调并 invokeMethod('onExpire') 通知 Dart 收尾。
/// handler 与 expirationHandler 均在主线程回调,满足 begin/end 主线程要求。
final class IosBgTask {
  static let shared = IosBgTask()
  private var channel: FlutterMethodChannel?
  /// Dart taskId(rawValue)→ 原生句柄;end/到期即移除(等价置 .invalid)。
  private var tasks: [Int: UIBackgroundTaskIdentifier] = [:]

  private init() {}

  /// AppDelegate.didInitializeImplicitFlutterEngine 内注册(applicationRegistrar.messenger())。
  func register(with messenger: FlutterBinaryMessenger) {
    let ch = FlutterMethodChannel(name: "ms/ios_bg_task", binaryMessenger: messenger)
    channel = ch
    ch.setMethodCallHandler { [weak self] call, result in
      guard let self else { return result(FlutterMethodNotImplemented) }
      switch call.method {
      case "begin":
        self.begin(result)
      case "end":
        let id = (call.arguments as? [String: Any])?["taskId"] as? Int
        self.end(id)
        result(nil)
      default:
        result(FlutterMethodNotImplemented)
      }
    }
  }

  /// 申请续命;句柄 rawValue 作 Dart taskId;系统拒绝(罕见)回 nil→Dart null。
  private func begin(_ result: @escaping FlutterResult) {
    var task = UIBackgroundTaskIdentifier.invalid
    task = UIApplication.shared.beginBackgroundTask(withName: "ms_ios_bg_task") { [weak self] in
      self?.expire(task)
    }
    guard task != .invalid else { return result(nil) }
    tasks[task.rawValue] = task
    result(task.rawValue)
  }

  /// 结束续命;未知 taskId(已到期释放)忽略防重复 end 崩溃。
  private func end(_ taskId: Int?) {
    guard let task = taskId.flatMap({ tasks.removeValue(forKey: $0) }),
          task != .invalid else { return }
    UIApplication.shared.endBackgroundTask(task)
  }

  /// 系统到期:先释放任务,再通知 Dart(Dart 侧 onExpire → end(taskId) 幂等)。
  private func expire(_ task: UIBackgroundTaskIdentifier) {
    guard task != .invalid else { return }
    tasks.removeValue(forKey: task.rawValue)
    UIApplication.shared.endBackgroundTask(task)
    channel?.invokeMethod("onExpire", arguments: ["taskId": task.rawValue])
  }
}
