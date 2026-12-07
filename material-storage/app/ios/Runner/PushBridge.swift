import Flutter
import UIKit
import UserNotifications

/// PushBridge — APNs 系统推送桥(MethodChannel `ms_app/push`,feat/app-push-notification)。
///
/// 职责(纯转发,无业务):
/// - `apnsToken` {token}:AppDelegate didRegisterForRemoteNotifications 回调的
///   device token(hex 小写)转发 Dart(是否上报由 Dart 按登录态决定);
/// - `notificationTap` {action,title,body}:点击通知转发 Dart(Dart 跳
///   /notifications);**冷启动竞态兜底**:invokeMethod 是 fire-and-forget,
///   Dart handler 未挂载时静默丢——tap 同时落 [pendingTap] 静态缓存,Dart 侧
///   挂好 handler 后经 `popPendingTap` 拉取(拉取即清,单会话至多消费一次;
///   进程重启缓存天然清零)。
/// handler 与通知回调均在主线程,channel 引用随单例缓存(仿 IosBgTask)。
final class PushBridge {
  static let shared = PushBridge()
  private var channel: FlutterMethodChannel?

  /// 冷启动点击缓存:tap invoke 早于 Dart handler 挂载时保留,待 popPendingTap 拉取。
  private static var pendingTap: [String: Any]?

  /// 冷启动 token 缓存:didRegisterForRemoteNotifications 早于 Dart attach
  /// (channel == nil / Dart handler 未挂)时 token invoke 被静默丢——缓存后
  /// Dart attach 经 getApnsToken 拉取(只读不清,重复拉取安全)。
  private static var latestToken: String?

  private init() {}

  /// AppDelegate.didInitializeImplicitFlutterEngine 内注册(applicationRegistrar.messenger())。
  func register(with messenger: FlutterBinaryMessenger) {
    let ch = FlutterMethodChannel(name: "ms_app/push", binaryMessenger: messenger)
    channel = ch
    ch.setMethodCallHandler { [weak self] call, result in
      guard let self else { return result(FlutterMethodNotImplemented) }
      switch call.method {
      case "popPendingTap":
        let pending = Self.pendingTap
        Self.pendingTap = nil
        result(pending)
      case "getApnsToken":
        // 冷启动兜底读口:latestToken 只读不清(重复拉取安全;登出重登后
        // Dart 亦可再拉一次兜底)。nil=系统尚未回调 token,拉空即无操作。
        result(Self.latestToken)
      case "requestAuth":
        // iOS 通知权限原生直调(2026-12-04 TestFlight 实证钉子):flutter_local_
        // notifications 的 requestPermissions 在真机上未能弹出系统弹窗(插件
        // 时序/初始化状态不可控),下沉自有桥 requestAuthorization——与插件
        // 解耦,notDetermined 必弹;已 determined 幂等返回当前状态不重复弹。
        UNUserNotificationCenter.current().requestAuthorization(
          options: [.alert, .badge, .sound]
        ) { granted, error in
          if let error {
            NSLog("APNs auth request fail: \(error.localizedDescription)")
          }
          // FlutterResult 必须回主线程;granted=false(拒绝/失败)也回传落日志
          DispatchQueue.main.async {
            if granted {
              // 授权成功顺手补注册(幂等):防极端情况下首次
              // registerForRemoteNotifications 失败(didFailToRegister 只记
              // 日志无重试)后,授权事件即天然的再注册触发点。
              UIApplication.shared.registerForRemoteNotifications()
            }
            result(granted)
          }
        }
      case "setBadgeCount":
        let raw = (call.arguments as? [String: Any])?["count"] as? Int ?? 0
        let count = max(0, raw)
        if #available(iOS 16.0, *) {
          UNUserNotificationCenter.current().setBadgeCount(count) { error in
            if let error {
              NSLog("APNs setBadgeCount(\(count)) fail: \(error.localizedDescription)")
            }
            // FlutterResult 必须在主线程回调;失败只记日志不抛错(best-effort)
            DispatchQueue.main.async { result(nil) }
          }
        } else {
          DispatchQueue.main.async {
            UIApplication.shared.applicationIconBadgeNumber = count
            result(nil)
          }
        }
      default:
        result(FlutterMethodNotImplemented)
      }
    }
  }

  /// device token 转发 Dart(已登录才上报 POST /devices/push-token,Dart 侧判)。
  /// 先落 latestToken 再 invoke:invoke 早于 Dart attach 被静默丢时,缓存仍可
  /// 经 getApnsToken 拉回。
  func sendApnsToken(_ token: String) {
    Self.latestToken = token
    channel?.invokeMethod("apnsToken", arguments: ["token": token])
  }

  /// 点击通知转发:payload 只取 alert 文案(全 String,StandardMessageCodec
  /// 编解码安全;userInfo 含 AnyHashable 键,直接透传不可靠)。先落 pending
  /// 再 invoke——invoke 已达则 Dart 直处理(pending 留存无害,attach 只 pop 一次),
  /// invoke 被丢则 Dart attach 后 popPendingTap 拉回。
  func sendNotificationTap(_ response: UNNotificationResponse) {
    let content = response.notification.request.content
    let payload: [String: Any] = [
      "action": response.actionIdentifier,
      "title": content.title,
      "body": content.body,
    ]
    Self.pendingTap = payload
    channel?.invokeMethod("notificationTap", arguments: payload)
  }
}
