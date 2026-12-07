# iOS 桌面角标与通知中心真实未读数全链路同步（方案 A）需求文档

- 日期：2026-12-07
- 需求来源：用户提供的定稿方案 `c:\Users\Administrator\.gemini\antigravity\brain\394a3edf-60ec-481e-820e-2013f53d57b9\ios_badge_sync_plan.md`（下称「源方案」，本文档为其 qdev 化转录，代码修改以源方案 §2/§3 逐字为准）
- 基线：liuqi @ b2506e2，分支 `feat/ios-badge-sync`，worktree `E:\qbb\github_not_me\rushes-lab-feat-ios-badge-sync`
- PM 现状核对（2026-12-07 亲读全部涉改文件）：源方案行号与代码假设全部成立

## 1. 背景与目标

iOS 桌面应用图标角标卡在 `1`：进入 App、阅读所有通知、点击「全部已读」均无法消除。两个独立根因叠加：

1. **全链路缺失角标清除/同步机制**：iOS 桌面角标由系统独立持久化，必须显式调原生 API（iOS 16+ `setBadgeCount` / iOS 15 `applicationIconBadgeNumber`）更新或清零；当前原生层/Dart 层均无任何调用。
2. **本地通知硬编码 `badgeNumber: 1` + APNs 未传真实未读数**：`kTransferDarwinDetails` 写死角标 `1`（f9247ab 修复 Notifier iOS init 后必触发一次）；后端 `push_apns.py` 的 aps payload 无 `badge`（缺省时 iOS 维持当前角标不变）。

目标（方案 A）：桌面角标 = 通知中心真实未读数，全链路同步；历史残留角标打开 App 即自愈。

## 2. 功能点明细（逐条可验收）

1. 后端 APNs 推送 payload 携带 `aps.badge = 当前未读数`（查库口径与 `GET /notifications` 的 unread_count 严格一致）；显式传 `badge` 时直接用；查询失败降级不传 badge、不阻断推送（best-effort）；用户无 iOS token 时不产生多余查库。
2. iOS 原生新增 `ms_app/push` 通道方法 `setBadgeCount`（iOS 16+ `UNUserNotificationCenter.setBadgeCount`；iOS 15 回退 `applicationIconBadgeNumber`；负数 clamp 0；失败只记日志）。
3. AppDelegate `willPresent` 远程推送分支补 `.badge`（前台收推送角标立即更新）。
4. Dart `PushBridge.setBadgeCount(int)`：非 iOS no-op、负数归零、异常吞掉记日志、**不做同值短路**。
5. `PushBridge.syncSession()` 登出/401 分支下发 `setBadgeCount(0)`。
6. `UnreadPoller.syncUnreadCount(int)` 单点收口：更新内存态 + **无条件**同步桌面角标（`0 == 0` 不短路）；`stop()` 仍只复位内存态、**严禁**触碰桌面角标（防切后台误清）。
7. NotificationsPage 4 处未读写口（`_reload`/`_loadMore`/`_markAll`/`_markRead`）全部改走 `syncUnreadCount`。
8. 本地传输完成通知 `kTransferDarwinDetails` 移除 `badgeNumber: 1`、`presentBadge: false`（横幅/列表/提示音行为不变，不再污染角标）。
9. 单元测试按 §6 补齐并通过；`flutter analyze` 0 issues；后端 ruff/mypy/pytest 全绿。

## 3. 组件拆分方案

| 工作包 | 文件 | 职责边界 | 预估改动 |
|---|---|---|---|
| WP1 后端 | `material-storage/api/app/services/push_apns.py`、`material-storage/api/tests/test_push_apns.py` | `_build_request` 增 `badge` 可选参、新增 `_count_unread`、`send_to_user` 解析与日志；测试升级 StubDB + 3 条新用例 + 1 条断言改写 | +45 / +70 行 |
| WP2 iOS 原生 | `material-storage/app/ios/Runner/PushBridge.swift`、`material-storage/app/ios/Runner/AppDelegate.swift` | switch 增 `setBadgeCount` case；willPresent 远程分支补 `.badge` | +20 / +1 行 |
| WP3 App Dart | `material-storage/app/lib/services/push_bridge.dart`、`material-storage/app/lib/services/notifier.dart`、`material-storage/app/lib/core/polling_controller.dart`、`material-storage/app/lib/features/notifications/notifications_page.dart` | `setBadgeCount` 公开方法 + syncSession 登出清零；kTransferDarwinDetails 摘 badge；UnreadPoller 增 `syncUnreadCount`/`badgeSync` 注入口、performTick 改写；页面 4 处写口替换 | +45 / -10 行 |
| WP4 App 测试 | `material-storage/app/test/services/notifier_test.dart`、`test/services/push_bridge_test.dart`、`test/core/polling_controller_test.dart`、`test/features/notifications_page_test.dart` | J3 断言改写；push_bridge 增 group 4 用例 + 登出用例追加断言；polling 3 条防坑用例；通知页 1 组 2→1→0 序列用例 | +150 行 |

组件间依赖：WP3 内部 polling_controller → push_bridge 单向 import（既有方向）；WP4 只依赖需求文档契约，与 WP3 并行。全部在源方案 §2/§3 给出逐字代码，无自由发挥空间。

可复用资产：`PushBridge` 通道与 `platformOverride` 测试注入（既有）、`UnreadPoller` 构造注入口模式（`uploadAlertSink` 同款）、测试桩 `StubDB`/`StubClient`/`_GateApi`/`installFakeApi`（既有）。

## 4. 数据库修改方案

不涉及（零迁移、零 .env、零新依赖；`Notification.user_id` 已有索引）。

## 5. 接口定义

- 新增 MethodChannel 方法：`ms_app/push` / `setBadgeCount`，入参 `{'count': int}`，返回 null。
- `push_apns.send_to_user(..., badge: int | None = None)` 新增可选关键字参数；`aps.badge` 取值 `max(0, badge)`；未传且能查库时 = 未读数；查询失败/无 token 时不写该键。
- 其余既有接口零变化。

## 6. 测试功能点

后端（test_push_apns.py）：
1. `test_payload_structure_with_link` 改断言 `aps.badge == 3`（StubDB 提供 unread_count）。
2. 显式 `badge=0` 直用不二次查库（execute_calls == 1）；负数 clamp 0。
3. 无 iOS token 短路：sent==0 且 execute_calls==1。
4. 查未读失败降级：推送照发、payload 无 badge。

App（4 个测试文件）：
5. J3 静态字段：badgeNumber isNull、presentBadge isFalse，其余不变。
6. push_bridge `setBadgeCount` group：`[3,0,0,-5→0]` 序列（无同值短路）；PlatformException 静默；非 iOS 零通道调用；登出用例追加 `badgeCalls == [0]`。
7. polling_controller 3 条：首拍 `0==0` 不短路（synced==[0]）；`paused` 触发 stop() 后 synced 仍 [3] 不下发 0、回前台拉到 2 → [3,2]；`syncUnreadCount(-1)` 归零。
8. notifications_page 1 组：2 未读进页 → 点 1 条 → 全部已读，badgeSync 序列 2→1→0。

既有回归：`flutter test` 全量绿（此前基线 1743）；`pytest tests/test_push_apns.py tests/test_devices_router.py tests/test_notifications_service.py` 绿。

## 7. 模糊点与决策记录

- 源方案即定稿（qplan 产物），无新增模糊点。已知设计边界（源方案 §1.2 条 4，不纳入本批）：Web/PC/Android 端标已读不发明静默 APNs，iOS 打开 App 或下一条推送时对齐；`setBadgeCount(0)` 不清已送达通知列表。
- 红线评估：改动面 6 源文件 + 5 测试文件，零迁移零新依赖，成本与收益成比例，可行。

## 8. 检查命令（Windows，本地单测；不拉起 docker 集成栈）

后端：`uv run ruff check app/services/push_apns.py tests/test_push_apns.py`；`uv run mypy app/services/push_apns.py`；`uv run pytest tests/test_push_apns.py tests/test_devices_router.py tests/test_notifications_service.py -v`
App：`flutter analyze`；`dart format --output=none --set-exit-if-changed <8 文件>`；定向 6 个测试文件；最后全量 `flutter test`。
