/// PushBridge — iOS APNs 系统推送桥(feat/app-push-notification)。
///
/// 原生侧(ios/Runner/AppDelegate.swift + PushBridge.swift,通道 `ms_app/push`)
/// 转发两类事件,本桥按登录态消费:
/// - `apnsToken` {token}:device token(hex 小写)——**已登录才上报**
///   POST /api/v1/devices/push-token(DevicesApi);未登录挂 pending,登录态
///   出现([syncSession])即补报;上报失败静默留 pending,下次登录态变化重试。
///   登出 → DELETE 已上报 token(best-effort,404 反探测按目标达成容忍);
///   pending token **不清**(留给下次登录上报,防 app 启动早于登录拿 token
///   后被登出链路误清、重启前再无 token 事件导致漏报)。
///   冷启动竞态兜底(2026-12-04 hardening):native 侧同步缓存 latestToken,
///   [attach] 经 `getApnsToken` 拉回——didRegisterForRemoteNotifications 早于
///   channel/Dart 挂载时 apnsToken invoke 被静默丢,不拉取则本次启动永不上报。
/// - `notificationTap` {action,title,body}:点击通知跳 /notifications——经
///   [onNotificationTap] 注入回调(测试断言用),null 走默认实现:已登录才跳
///   (未登录不排队,登录后自然停留;「不做复杂排队」口径),已在通知页不
///   重复压栈,navigator 未就绪(极早期)丢弃。冷启动 tap 的 invoke 早于
///   Dart handler 挂载会被静默丢,native 落 pendingTap、attach() 挂好 handler
///   后经 `popPendingTap` 拉取(拉取即清,单会话至多消费一次)。
///
/// 权限补请(2026-12-04 原生直调):iOS 通知权限统一走自有桥 `requestAuth`
/// (UNUserNotificationCenter.requestAuthorization)——flutter_local_notifications
/// 的 requestPermissions 在真机上未能弹出系统弹窗(插件时序/初始化状态不可控,
/// TestFlight 实证),下沉原生后 notDetermined 必弹、已决幂等。登录态出现与
/// apnsToken 回调双触发点;被拒引导沿用「我的」页系统通知入口跳设置。
/// Android 权限时机保持现状不变(本桥非 Android 生效,天然不触达)。
///
/// 降级哲学(与 AppLog 同款):任何一步失败都只记日志,不影响业务流;
/// 非 iOS(含 web)全部 no-op。
library;

import 'dart:io' show Platform;

import 'package:flutter/foundation.dart' show kIsWeb, visibleForTesting;
import 'package:flutter/services.dart' show MethodCall, MethodChannel;
import 'package:flutter/widgets.dart' show ModalRoute;

import '../core/session.dart' show session;
import 'app_log.dart';

/// 通知中心路由(app.dart onGenerateRoute 既有 case 字面量;项目路由为
/// 命名路由 + 字面量风格,无集中常量,此处独立对齐)。
const kNotificationsRoute = '/notifications';

class PushBridge {
  static final PushBridge I = PushBridge._();

  PushBridge._();

  static const _ch = MethodChannel('ms_app/push');

  /// 测试注入口:注入平台判定(dart:io Platform 管不到桌面宿主,Windows 上
  /// 跑测试须注 true/false);null=真实 Platform.isIOS。仿 IosBgTask。
  @visibleForTesting
  static bool Function()? platformOverride;

  /// 仅 iOS 生效;web 无 dart:io,靠 kIsWeb 先短路。
  static bool get supported =>
      !kIsWeb && (platformOverride?.call() ?? Platform.isIOS);

  var _attached = false;

  /// 权限请求防重闸(2026-12-04 hardening):syncSession 在每次 session
  /// notifyListeners 都触发,apnsToken 回调亦有补请——requestAuth 系统侧
  /// 虽幂等(未决才弹),但每次都走一遍 IPC + 系统调用无意义。成功落盘
  /// 结果(granted=true/false 均为有效结论)置 [_authRequested];失败不置
  /// (允许下次登录态事件重试)。[_authInFlight] 挡在途并发。
  bool _authRequested = false;
  bool _authInFlight = false;

  /// 已拿到未上报的 device token(上报成功转入 [_reportedToken];失败留存,
  /// 登录态变化重试)。
  String? _pendingToken;

  /// 已成功上报的 token(登出 DELETE 用;上报成功后与 pending 同步推进)。
  String? _reportedToken;

  /// 上报去重闸(防 token 事件与登录态事件并发双发)。
  bool _reporting = false;

  /// 通知点击跳转回调(外部注入点;测试注入收集断言)。null = 默认实现
  /// (已登录 → pushNamed [kNotificationsRoute])。
  void Function()? onNotificationTap;

  /// main 挂接一次:注册 handler + 拉取冷启动 pending tap / 缓存 token
  /// (非 iOS no-op)。幂等;必须在 runApp 前调(Dart handler 越早挂越好,
  /// native tap invoke 与 popPendingTap/getApnsToken 拉取都依赖它)。
  void attach() {
    if (!supported || _attached) return;
    _attached = true;
    _ch.setMethodCallHandler(_handle);
    _popPendingTap();
    _pullCachedToken();
  }

  /// 测试复位:单例字段回初值并摘 handler(不污染测试间状态)。
  @visibleForTesting
  void resetForTest() {
    _attached = false;
    _pendingToken = null;
    _reportedToken = null;
    _reporting = false;
    _authRequested = false;
    _authInFlight = false;
    onNotificationTap = null;
    _ch.setMethodCallHandler(null);
  }

  /// Session 门控(main 接线:`session.addListener(pushBridge.syncSession)`,
  /// 仿 unreadPoller.syncGate):登录态出现 → iOS 通知权限补请一次 + 补报
  /// pending token;登出 → DELETE 已上报 token。非 iOS no-op,全部 best-effort。
  void syncSession() {
    if (!supported) return;
    if (session.me != null) {
      // 登录(含 cookie 恢复):iOS 通知权限此前只归传输链路首建任务请求,
      // 推送用户可能从不建任务 → 登录后补请一次(幂等,系统侧「未决才弹」);
      // 2026-12-04 起走自有桥原生直调(见 _ensurePermissionNative 钉子)。
      _ensurePermissionNative().ignore();
      _reportToken();
    } else {
      _deleteReportedToken();
      // 登出/401 清会话:桌面角标一并清零(2026-12-07 角标同步链),防残留
      // 前账号未读角标(登出后 App 内不再轮询对账,只能此处显式清)。
      setBadgeCount(0).ignore();
    }
  }

  /// 同步 iOS 桌面应用图标角标(0 = 清除)。非 iOS 静默 no-op;失败只记日志。
  /// 不做同值缓存跳过:OS 角标可能在休眠期被 APNs 修改或残留历史旧值,
  /// 每次服务端对账 / 已读 / 登出均应强制向系统对齐。
  Future<void> setBadgeCount(int count) async {
    if (!supported) return;
    final n = count < 0 ? 0 : count;
    try {
      await _ch.invokeMethod<void>('setBadgeCount', {'count': n});
    } catch (e) {
      AppLog.error('push_bridge', 'setBadgeCount($n) 失败(忽略)', e);
    }
  }

  Future<dynamic> _handle(MethodCall call) async {
    switch (call.method) {
      case 'apnsToken':
        final token = (call.arguments as Map?)?['token'] as String?;
        if (token != null && token.isNotEmpty) {
          _pendingToken = token;
          _reportToken();
          // 追赶兜底(2026-12-04 TestFlight 实证钉子):cookie 恢复链若与
          // Notifier.init 赛跑失败,syncSession 的权限补请已静默丢失(设置→
          // 通知无入口=系统从未收到请求);token 回调必然晚于启动且已登录
          // 才会走到上报,此处幂等补请一次。
          if (session.me != null) {
            _ensurePermissionNative().ignore();
          }
        }
      case 'notificationTap':
        _handleTap();
    }
    return null;
  }

  /// 冷启动拉取:native pendingTap(attach 后 handler 已挂,拉取即清)。
  /// 通道未就绪(MissingPluginException)等失败只记日志,缓存留在 native
  /// 不再重试(极早期 tap 按「不做复杂排队」丢弃)。
  Future<void> _popPendingTap() async {
    try {
      final pending = await _ch.invokeMethod<dynamic>('popPendingTap');
      if (pending != null) _handleTap();
    } catch (e) {
      AppLog.error('push_bridge', 'popPendingTap 拉取失败(忽略)', e);
    }
  }

  /// 冷启动拉取:native 缓存的 latestToken(2026-12-04 hardening——
  /// didRegisterForRemoteNotifications 早于 Dart attach/channel 挂载时,
  /// apnsToken invoke 被静默丢,本次启动永不上报;native 先行缓存,此处
  /// 只读拉回)。非空转 pending 走既有链路:已登录立即补权限+上报,未登录
  /// 留存待 syncSession 补报。getApnsToken 只读不清,重复拉取安全。
  Future<void> _pullCachedToken() async {
    try {
      final token = await _ch.invokeMethod<String>('getApnsToken');
      if (token == null || token.isEmpty) return;
      _pendingToken = token;
      if (session.me != null) {
        _ensurePermissionNative().ignore();
      }
      _reportToken();
    } catch (e) {
      AppLog.error('push_bridge', 'getApnsToken 拉取失败(忽略)', e);
    }
  }

  /// tap 入口:注入回调优先,否则默认跳转。
  void _handleTap() {
    final cb = onNotificationTap;
    if (cb != null) {
      cb();
    } else {
      _navigateToNotifications();
    }
  }

  /// 默认跳转:已登录才跳(未登录不排队);已在本页不重复压栈;navigator
  /// 未就绪(极早期冷启动 tap)丢弃——「不做复杂排队」口径。
  void _navigateToNotifications() {
    if (session.me == null) return;
    final nav = session.navigatorKey.currentState;
    if (nav == null) return;
    if (ModalRoute.of(nav.context)?.settings.name == kNotificationsRoute) {
      return;
    }
    nav.pushNamed(kNotificationsRoute);
  }

  /// iOS 通知权限原生直调(自有桥 `requestAuth`):flutter_local_notifications
  /// 的 requestPermissions 在真机上未能弹出系统弹窗(插件时序/初始化状态不可
  /// 控,TestFlight 实证设置→通知无入口=系统从未收到请求),下沉到自有桥的
  /// UNUserNotificationCenter.requestAuthorization——与插件解耦,notDetermined
  /// 必弹;已 determined 幂等返回当前状态不重复弹。结果落 AppLog(「发了没
  /// 收到」要能区分权限层:未授予时系统直接丢弃 alert 推送)。失败只记日志。
  /// 会话级防重(2026-12-04 hardening,见 _authRequested 注):成功落盘结论
  /// (granted=true/false 均算)后本会话不再重复请求;失败不置闸,下次登录
  /// 态事件可重试。
  Future<void> _ensurePermissionNative() async {
    if (_authRequested || _authInFlight) return;
    _authInFlight = true;
    try {
      final granted = await _ch.invokeMethod<bool>('requestAuth');
      AppLog.info('push_bridge', '通知授权结果 granted=$granted');
      _authRequested = true;
    } catch (e) {
      AppLog.error('push_bridge', '通知授权请求失败', e);
    } finally {
      _authInFlight = false;
    }
  }

  /// 上报 pending token(仅已登录;失败留 pending 等下次登录态变化)。
  Future<void> _reportToken() async {
    final token = _pendingToken;
    final api = session.api;
    if (token == null || api == null || session.me == null || _reporting) {
      return;
    }
    _reporting = true;
    try {
      await api.devices.registerPushToken(platform: 'ios', token: token);
      // 上报期间无更新的 token 才清 pending(有更新则新值仍在,下次重试)
      if (_pendingToken == token) _pendingToken = null;
      _reportedToken = token;
      AppLog.info('push_bridge', 'APNs token 已上报(${token.length} 字符)');
    } catch (e) {
      AppLog.error('push_bridge', 'APNs token 上报失败(留 pending,登录态变化重试)', e);
    } finally {
      _reporting = false;
    }
  }

  /// 登出注销已上报 token(best-effort):api 未就绪/未上报过直接跳过;
  /// 失败只记日志(下次登出事件重试;pending token 有意不清,见类注释)。
  Future<void> _deleteReportedToken() async {
    final token = _reportedToken;
    if (token == null) return;
    final api = session.api;
    if (api == null) return;
    try {
      await api.devices.deletePushToken(platform: 'ios', token: token);
      _reportedToken = null;
    } catch (e) {
      AppLog.error('push_bridge', 'APNs token 注销失败(best-effort,下次登出重试)', e);
    }
  }
}
