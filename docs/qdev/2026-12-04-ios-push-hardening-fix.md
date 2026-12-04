# iOS 系统推送遗留隐患一并修复与测试步骤

- 日期：2026-12-04
- 基线 commit：`e64df07`（已通过自有桥 `PushBridge.requestAuth` 原生直调 `UNUserNotificationCenter.requestAuthorization` 解决「设置 → 通知无【浣花视界】入口」核心问题）
- 目标：在重新构建上传 TestFlight 之前，一并修复排查出的 4 项残余缺陷/隐患，并完成 App + API 双端自动化测试与真机终验。

---

## 0. 背景与根因摘要

1. **原现象根因（已定位）**：`notifier.dart` 初始化 `flutter_local_notifications`（22.3.2）时将 iOS `requestAlert/Badge/SoundPermission` 全设 `false`，插件原生 `FlutterLocalNotificationsPlugin.m:554-558` 在全 `false` 时必然返回 `@NO`（`ok == false`）；而 `Notifier.init()` 将 `ok != true` 视为初始化失败并抛 `StateError`，导致 `_batcher = null`，后续 `ensurePermission()` 恒命中早退、从未调用过 `UNUserNotificationCenter.requestAuthorization`，iOS 因此既不弹窗、也不在「设置 → 通知」注册本 App，且静默丢弃所有 APNs 通知。
2. **`e64df07` 状态**：已绕开 `Notifier`，经 `PushBridge.swift` 直接调原生 `requestAuthorization`，并配合 `fcefe91` 的 `willPresent` 补丁可解决远程推送收不到的问题；但以下 4 项隐患尚未收敛，建议在重出 TestFlight 包前一并修完。

---

## 1. 一并修复步骤（4 项改动）

### 步骤 1（高风险）：修复冷启动 APNs device token 竞态丢失 + `requestAuth` 去重

**问题**：`AppDelegate.didFinishLaunching` 立刻调用 `registerForRemoteNotifications()`，但 `PushBridge.swift` 仅缓存了 `pendingTap`、未缓存 token。若 `didRegisterForRemoteNotificationsWithDeviceToken` 早于 `didInitializeImplicitFlutterEngine`（`channel == nil`）或早于 `main.dart` 中 `await themeController.load()` 之后的 `PushBridge.I.attach()`，token 会静默丢失导致本次启动永不上报。同时 `PushBridge.syncSession()` 在每次 `session.notifyListeners()` 时都会重复调 `requestAuth`。

#### 1.1 修改 `material-storage/app/ios/Runner/PushBridge.swift`

- 新增静态缓存 `private static var latestToken: String?`。
- `sendApnsToken(_ token: String)` 先写入 `Self.latestToken = token`，再 `channel?.invokeMethod("apnsToken", arguments: ["token": token])`。
- `setMethodCallHandler` 新增 `case "getApnsToken": result(Self.latestToken)`（只读不清，方便重复拉取/登出重登兜底）。
- `case "requestAuth"` 回调内，若 `granted == true`，回到主线程顺手补调一次 `UIApplication.shared.registerForRemoteNotifications()`（幂等，防止极端情况下首次注册失败后无重试）。

参考改法：

```swift
  /// 冷启动 token 缓存:didRegisterForRemoteNotifications 早于 Dart attach 时保留。
  private static var latestToken: String?
```

```swift
      case "getApnsToken":
        result(Self.latestToken)
      case "requestAuth":
        UNUserNotificationCenter.current().requestAuthorization(
          options: [.alert, .badge, .sound]
        ) { granted, error in
          if let error {
            NSLog("APNs auth request fail: \(error.localizedDescription)")
          }
          DispatchQueue.main.async {
            if granted {
              UIApplication.shared.registerForRemoteNotifications()
            }
            result(granted)
          }
        }
```

```swift
  func sendApnsToken(_ token: String) {
    Self.latestToken = token
    channel?.invokeMethod("apnsToken", arguments: ["token": token])
  }
```

#### 1.2 修改 `material-storage/app/lib/services/push_bridge.dart`

- `attach()` 中在 `_popPendingTap()` 旁增加 `_pullCachedToken()`，调用 `_ch.invokeMethod<String>('getApnsToken')`；若非空则写入 `_pendingToken` 并触发 `_reportToken()`（若已登录同时走 `_ensurePermissionNative()`）。
- 给 `_ensurePermissionNative()` 增加会话级防重闸（如 `bool _authRequested = false;` / `bool _authInFlight = false;`）：
  - 若 `_authRequested || _authInFlight` 直接返回；
  - 调用成功落盘结果后置 `_authRequested = true`（失败不置 true，允许下次登录态事件重试）。
- 提供 `@visibleForTesting void resetForTest()` 便于单测复位状态（不污染测试间单例）。

---

### 步骤 2（中风险）：修复 `Notifier.I.init()` 在 iOS 恒失败 + 防止 iOS 前台重复横幅

**问题**：`Notifier.I.init()` 目前在 iOS 上仍恒抛 `StateError`，导致 `_batcher == null`，iOS 的传输完成本地通知（`taskFinished`）彻底失效。但修好 `_batcher` 后，iOS 前台 `UnreadPoller` 30 秒轮询也会调 `Notifier.I.sendUploadAlert`，与 APNs 远程推送（`AppDelegate.willPresent`）重叠造成**双份横幅**。

#### 2.1 修改 `material-storage/app/lib/services/notifier.dart`

- 引入 `dart:io show Platform;` 与 `kIsWeb`（文件顶部）。
- 修改 `init()` 第 242–243 行：iOS 在 `request*Permission` 全 `false` 时，插件返回 `false` 是正常行为，不视为初始化失败：

```dart
      final ok = await _plugin.initialize(settings: settings);
      // iOS 在 requestAlert/Badge/SoundPermission 全 false 时,
      // flutter_local_notifications 原生 requestPermissionsImpl 恒返回 false(@NO),
      // 不代表插件未就绪(见 FlutterLocalNotificationsPlugin.m:554-558)
      final isIosDeferredAuth = !kIsWeb && Platform.isIOS && ok == false;
      if (ok != true && !isIosDeferredAuth) {
        throw StateError('本地通知初始化未就绪');
      }
```

- （可选清理）`openNotificationSettings()` 第 490–500 行：iOS 分支可直接走 `await PhotoManager.openSetting();`（或 `IOSFlutterLocalNotificationsPlugin.openAppNotificationSettings()`），避免每次先尝试 Android `package:` scheme 留一条无意义失败日志。

#### 2.2 修改 `material-storage/app/lib/core/polling_controller.dart`

- 在 `UnreadPoller._scanUploadAlerts()`（约第 212–228 行）中，当 `uploadAlertSink == null`（即生产路径，不影响单测注入）且 `!kIsWeb && Platform.isIOS` 时，跳过本地 `Notifier.I.sendUploadAlert`（仅更新 `_seenAlertIds` 即可；iOS 的 `upload_alert` 前后台均已由 APNs + `AppDelegate.willPresent` 承担，避免前台重复弹两次）：

```dart
        final injectedSink = uploadAlertSink;
        if (injectedSink != null) {
          await injectedSink(n.title, n.body ?? '');
        } else if (kIsWeb || !Platform.isIOS) {
          await Notifier.I.sendUploadAlert(n.title, n.body ?? '');
        }
```

> 注意：需在 `polling_controller.dart` 顶部补 `import 'package:flutter/foundation.dart' show kIsWeb;`（检查是否已有）。

---

### 步骤 3（中风险）：补齐 `AppDelegate.swift` 远程推送点击的 `completionHandler`

**问题**：`AppDelegate.swift:64-72` 的 `userNotificationCenter(_:didReceive:withCompletionHandler:)` 在转发 `PushBridge.shared.sendNotificationTap(response)` 后无条件走 `super`，而 `FlutterLocalNotificationsPlugin.m:1116-1119` 对非本地通知直接 `return` 且不调 `completionHandler()`。

#### 修改 `material-storage/app/ios/Runner/AppDelegate.swift`

与 `willPresent` 保持同构：对远程推送（`UNPushNotificationTrigger`）直接完成回调并 `return`，本地通知照旧走 `super`：

```swift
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
```

---

### 步骤 4（低风险 / 后端加固）：APNs 请求显式携带 `apns-push-type: alert`

**问题**：`push_apns.py:105` 构造 `NotificationRequest` 时未传 `push_type`，`aioapns` 4.0 默认不发 `apns-push-type` HTTP/2 header。Apple iOS 13+ 规范要求按内容传 `alert`，缺省可能被延迟或丢弃。

#### 修改 `material-storage/api/app/services/push_apns.py`

在 `_build_request()` 中懒 import `PushType` 并传入 `push_type=PushType.ALERT`：

```python
    from aioapns import NotificationRequest, PushType  # 懒 import,钉子见 _get_apns_client

    return NotificationRequest(
        device_token=token,
        message=message,
        push_type=PushType.ALERT,
    )
```

---

## 2. 补充单元测试

### 2.1 App 侧新增与补充用例

1. **新建 `material-storage/app/test/services/push_bridge_test.dart`**（使用 `TestDefaultBinaryMessengerBinding` mock `MethodChannel('ms_app/push')` + `PushBridge.platformOverride = () => true`）：
   - `attach()` 冷启动拉取 `getApnsToken`：native 返回缓存 token 时，登录态下自动上报 `POST /api/v1/devices/push-token`；未登录时保留 pending，登录后补报。
   - `syncSession()` 授权防重：连续触发多次 `syncSession()`（登录、refreshMe）+ `apnsToken` 回调，原生 `requestAuth` 在成功后本会话仅调用 1 次；若 `requestAuth` 抛异常，下次登录态事件可重试。
   - 非 iOS 平台（`platformOverride = () => false`）：`attach()` / `syncSession()` 全程 no-op，不触碰平台通道。
   - `popPendingTap` / `notificationTap`：注入 `onNotificationTap` 验证冷启动拉取和运行期点击均可触发。
2. **检查既有测试零回归**：
   - `material-storage/app/test/services/notifier_test.dart`
   - `material-storage/app/test/services/notifier_permission_test.dart`
   - `material-storage/app/test/features/notifications_upload_alert_test.dart`
   - `material-storage/app/test/core/polling_controller_test.dart`

### 2.2 API 侧补充用例

- 修改 `material-storage/api/tests/test_push_apns.py`：
  - 在 payload 校验用例中新增断言：`assert req.push_type == PushType.ALERT`（验证每次发出的 `NotificationRequest` 均显式带 `apns-push-type: alert`）。

---

## 3. 执行全部检查与测试命令

> Windows PowerShell 环境下用 `;` 分隔命令（勿用 `&&`）。

### 3.1 App 端（Flutter）

```powershell
Set-Location e:\qbb\github_not_me\rushes-lab\material-storage\app

# 1. 静态分析（要求 0 issues）
flutter analyze

# 2. 格式检查
dart format --output=none --set-exit-if-changed lib/services/push_bridge.dart lib/services/notifier.dart lib/core/polling_controller.dart test/services/push_bridge_test.dart

# 3. 定向跑通知 & 推送相关单测
flutter test test/services/push_bridge_test.dart test/services/notifier_test.dart test/services/notifier_permission_test.dart test/features/notifications_upload_alert_test.dart test/core/polling_controller_test.dart test/services/message_foreground_test.dart

# 4. 跑全量 App 测试（确认全绿无回归）
flutter test
```

### 3.2 API 端（FastAPI / Python）

```powershell
Set-Location e:\qbb\github_not_me\rushes-lab\material-storage\api

# 1. Lint & 严格类型检查
uv run ruff check app/services/push_apns.py tests/test_push_apns.py
uv run mypy app/services/push_apns.py

# 2. 跑推送 / 设备 / 订阅通知单测（本地无 Docker 即可跑）
uv run pytest tests/test_push_apns.py tests/test_devices_router.py tests/test_subscription_notify.py -v
```

> 遵循仓库约束（`CLAUDE.md`）：本地不拉起 docker 集成栈；若需容器级全量回归，部署到 hh2 dev 后在容器内执行 `docker exec ms-api-dev pytest tests/test_push_apns.py tests/test_devices_router.py tests/test_subscription_notify.py -v`。

---

## 4. 部署、重打 TestFlight 与真机终验

### 4.1 后端部署（仅当含步骤 4 或尚未把 `fcefe91` 的 info 日志同步到 prod）

1. 将 `material-storage/api/app/services/push_apns.py` 增量同步到 dev / prod（零迁移、零 `.env` 变更、零新依赖）。
2. `docker compose restart ms-api ms-worker`（非 force-recreate，容器 IP 不变）。
3. 核验容器内新代码已生效（grep `PushType.ALERT` 与 `apns fanout` 日志），且 `APNS_USE_SANDBOX=false`（prod）/ `true`（dev）。

### 4.2 iOS TestFlight 重新构建与上传（macOS）

参考 [app-testflight-release-runbook.md](../../rushes-spec/material-storage/app-testflight-release-runbook.md)：

```bash
cd material-storage/app
git pull
flutter pub get

# 1. 递增 pubspec.yaml 的 build number（+26 -> +27 等）
# 2. 构建 Release IPA（带上构建时间戳便于真机核对装到的是最新包）
flutter build ipa --release \
  --dart-define=APP_BUILD_TIME="$(git log -1 --format='%cd' --date=format:'%Y-%m-%d %H:%M')"

# 3. 签名自查：确认 embedded.mobileprovision 含 aps-environment=production
TMP=$(mktemp -d)
unzip -q build/ios/ipa/ms_app.ipa -d "$TMP"
codesign -d --entitlements :- "$TMP/Payload/Runner.app" 2>/dev/null | grep -A1 aps-environment
rm -rf "$TMP"

# 4. 上传 TestFlight
xcrun altool --upload-app \
  -f build/ios/ipa/ms_app.ipa -t ios \
  --apiKey <KEY_ID> \
  --apiIssuer <ISSUER_ID>
```

### 4.3 iOS 真机终验清单（6 项全过才算闭环）

在 TestFlight 处理状态变为 `VALID` 并分配内测组后，卸载旧包重新安装新包：

1. **首次授权与设置入口**：打开 App 并登录 → 立即弹出 iOS 系统弹窗「"浣花视界"想给您发送通知」→ 点「允许」→ 打开系统「设置 → 通知」确认出现 **「浣花视界」** 且「允许通知」已开启。
2. **日志核验**：在 App「我的 → 推送日志」确认出现：
   - `push_bridge: 通知授权结果 granted=true`
   - `push_bridge: APNs token 已上报(64 字符)`
   - `notifier: 系统通知就绪(channel=ms_transfers)`（不再报 `系统通知初始化失败`）
3. **前台推送（防重复）**：保持 App 在前台，用另一端向已订阅项目（勾选「App 提醒」、且距上次上传 > 60 秒）上传一个素材 → 顶部弹出系统横幅 + 提示音，且等待 30 秒以上**不会重复弹第二次**。
4. **后台 & 锁屏推送**：按 Home 切到后台 / 锁屏后，再触发一次上传（间隔 > 60 秒）→ 收到系统通知横幅与提示音。
5. **杀进程推送 & 点击跳转**：上滑彻底杀掉 App 进程后，触发一次上传 → 收到系统通知；点击通知冷启动 App → 正常打开并跳转 `/notifications` 通知中心，且控制台无 `completionHandler` 告警。
6. **传输完成本地通知回归**：发起一次上传或下载并在结束前切后台 → 收到本地「上传完成 / 下载完成」系统通知横幅。

---

## 5. 收尾记账

- 确认 `git config user.email` 为 `kevinfitzroy715@gmail.com`（仓库级身份要求）。
- 提交代码后，按 `AGENTS.md` 约定在 `scripts/changelog.md` 当日节下追加一行记录（简述修复项、测试结果、commit hash）。
