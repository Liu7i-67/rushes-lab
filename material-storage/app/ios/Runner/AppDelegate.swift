import Flutter
import UIKit
import UserNotifications

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    // flutter_local_notifications 22.x iOS 必配(插件 README §「iOS setup —
    // General setup」与 example ios/Runner/AppDelegate.swift 同款):前台展示
    // (willPresentNotification)经 UNUserNotificationCenter delegate 转发到
    // 插件自带 delegate,缺这行前台/刚切后台(尚未完全 background)时通知
    // 不弹(用户反馈 #8「iOS 无系统级提示」根因之一)。FlutterAppDelegate
    // 本身实现 UNUserNotificationCenterDelegate 并转发给
    // addApplicationDelegate 注册的插件。
    UNUserNotificationCenter.current().delegate = self as UNUserNotificationCenterDelegate
    let launched = super.application(application, didFinishLaunchingWithOptions: launchOptions)
    // feat/app-push-notification:立即申请 APNs device token——拿 token 不依赖
    // 用户授权(展示权限归 Notifier/系统,注册归系统,标准做法);token 经
    // PushBridge 转发 Dart,已登录才上报。失败(无 entitlement/无网)走
    // didFailToRegister 只记日志,不影响主流程。
    UIApplication.shared.registerForRemoteNotifications()
    return launched
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    GeneratedPluginRegistrant.register(with: engineBridge.pluginRegistry)
    // ios-bg-enqueue A2/F5:beginBackgroundTask 续命通道(入伍编排切后台续命)。
    IosBgTask.shared.register(with: engineBridge.applicationRegistrar.messenger())
    // feat/app-push-notification:APNs 桥(token 转发/冷启动 tap 拉取协议)。
    PushBridge.shared.register(with: engineBridge.applicationRegistrar.messenger())
  }

  // MARK: - APNs 注册回调(feat/app-push-notification)

  /// token → hex 小写 → PushBridge → Dart(上报 POST /devices/push-token 与否
  /// 由 Dart 按登录态判)。FlutterAppDelegate 已实现该方法并转发插件,override
  /// 后必须回调 super 保住插件链路(flutter_local_notifications 等)。
  override func application(
    _ application: UIApplication,
    didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data
  ) {
    let token = deviceToken.map { String(format: "%02x", $0) }.joined()
    PushBridge.shared.sendApnsToken(token)
    super.application(application, didRegisterForRemoteNotificationsWithDeviceToken: deviceToken)
  }

  /// 注册失败(缺 aps-environment entitlement / 无网 / 模拟器):只记日志;
  /// Dart 侧收不到 token 即无上报,零副作用。
  override func application(
    _ application: UIApplication,
    didFailToRegisterForRemoteNotificationsWithError error: Error
  ) {
    NSLog("APNs register failed: \(error.localizedDescription)")
    super.application(application, didFailToRegisterForRemoteNotificationsWithError: error)
  }

  /// 点击通知(通知中心/锁屏/前台横幅):先转发 PushBridge(Dart 侧跳
  /// /notifications,已登录才跳),再调 super——FlutterAppDelegate 转发给
  /// flutter_local_notifications 自带 delegate(Dart onDidReceiveNotificationResponse
  /// 照常触发),既有本地通知点击链路零变化。
  /// 远程推送分支(2026-12-04 hardening):插件 delegate 对非本地通知直接
  /// return 且不调 completionHandler(见 FlutterLocalNotificationsPlugin.m
  /// didReceive 实现),与 willPresent 同构处理——对 UNPushNotificationTrigger
  /// 直接完成回调并 return,避免系统对未完成的 completionHandler 告警。
  override func userNotificationCenter(
    _ center: UNUserNotificationCenter,
    didReceive response: UNNotificationResponse,
    withCompletionHandler completionHandler: @escaping () -> Void
  ) {
    PushBridge.shared.sendNotificationTap(response)
    if response.notification.request.trigger is UNPushNotificationTrigger {
      completionHandler()
      return
    }
    super.userNotificationCenter(
      center, didReceive: response, withCompletionHandler: completionHandler)
  }

  /// 前台展示(2026-12-04 真机排查实证的缺口):APNs 远程推送在 App **前台**
  /// 时走 willPresent,flutter_local_notifications 的 delegate 只认自己注册的
  /// 本地通知请求,对 remote 返回空 → 前台静默(后台/杀进程展示是系统行为,
  /// 不走这里,不受影响)。对远程推送直接给 banner+list+sound+badge(badge 随
  /// aps.badge 即时更新桌面角标);本地通知(传输完成横幅等)照旧走 super 链路零变化。
  override func userNotificationCenter(
    _ center: UNUserNotificationCenter,
    willPresent notification: UNNotification,
    withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions)
      -> Void
  ) {
    if notification.request.trigger is UNPushNotificationTrigger {
      completionHandler([.banner, .list, .sound, .badge])
      return
    }
    super.userNotificationCenter(
      center, willPresent: notification, withCompletionHandler: completionHandler)
  }
}
