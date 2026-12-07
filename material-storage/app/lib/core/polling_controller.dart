/// PollingController — 前台轮询单机(B7 §8.7 定稿):**仅前台 + 已登录才轮**,
/// 进后台/登出/401 即停,恢复前台立即刷一次再续周期;防重叠(上一轮未完成
/// 不发下一轮,完成后才排下一拍)。全局唯一实例挂 App 生命周期
/// (WidgetsBindingObserver)+ Session 门控,防多页面各起计时器。
///
/// 可测化:计时走 [Timer](widget 测试 FakeAsync 下 tester.pump 即假时钟推进);
/// tick/gate 皆抽象方法,测试注入假实现即可,无需真实网络。
library;

import 'dart:async';
import 'dart:io' show Platform;

import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter/widgets.dart';

import 'api/ms_api.dart';
import '../models/notification.dart' show NotificationItem;
import '../services/message_foreground.dart' show MessageForeground;
import '../services/notifier.dart' show Notifier;
import '../services/push_bridge.dart' show PushBridge;
import 'session.dart';

abstract class PollingController extends ChangeNotifier
    with WidgetsBindingObserver {
  PollingController({this.interval = const Duration(seconds: 30)});

  /// 轮询周期(§8.7:30s,web refetchInterval 同款)。
  final Duration interval;

  Timer? _timer;
  bool _active = false; // 循环在跑(前台周期中)
  bool _busy = false; // 上一轮 tick 未完成(防重叠)

  /// 是否在轮询(测试/调试观测)。
  bool get polling => _active;

  /// 是否允许轮询(子类给门控:已登录且 API 就绪)。
  bool canPoll();

  /// 一轮拉取(子类实现;抛异常=本轮失败,不终止循环)。
  Future<void> performTick();

  /// 挂 App 生命周期观察(进程内一次;main.dart 调)。
  void attach() => WidgetsBinding.instance.addObserver(this);

  /// 门控变化入口(Session notify 驱动:登录/登出/401 清会话):
  /// 满足门控且未跑 → 立即刷一次再续周期;不满足 → 停。
  void syncGate() {
    if (canPoll()) {
      if (!_active) refreshNow();
    } else {
      stop();
    }
  }

  /// 立即刷一次再续周期(恢复前台/启动;与 web refetchOnWindowFocus 同哲学)。
  void refreshNow() {
    _timer?.cancel();
    _timer = null;
    _active = true;
    _runTick();
  }

  /// 停轮询(进后台/登出/401):取消待拍;in-flight 一轮让它自然落地,
  /// 完成回调见 _active=false 不再续拍。
  void stop() {
    _active = false;
    _timer?.cancel();
    _timer = null;
  }

  Future<void> _runTick() async {
    if (_busy || !_active) return;
    _busy = true;
    try {
      await performTick();
    } catch (_) {
      // 单轮失败不终止循环(弱网抖动下一拍自愈);401 由 Session 清会话
      // 经 syncGate 停轮,这里不重复处置。
    } finally {
      _busy = false;
      if (_active) {
        _timer?.cancel();
        _timer = Timer(interval, () {
          _timer = null;
          _runTick();
        });
      }
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      // 恢复前台:立即刷一次再续周期(即便从未停过也重拍,保证新鲜)
      if (canPoll()) refreshNow();
    } else if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.hidden ||
        state == AppLifecycleState.detached) {
      // 进后台即停;例外(feat/app-push-notification 安卓过渡):常驻消息
      // 服务占槽(登录且槽活着)时主 isolate 随前台服务保活,后台保持本
      // 30s 轮询弹本地横幅;iOS 靠 APNs 行为一字不变(恒停);登出态/槽
      // 不在照旧停(syncGate 登出停轮逻辑不受影响)。
      if (!(Platform.isAndroid && MessageForeground.I.slotAlive)) {
        stop();
      }
    }
    // inactive(iOS 下拉通知/过渡态)不停:仍是前台语义
  }
}

/// UnreadPoller — 通知未读数轮询(§8.7):30s `GET /notifications?limit=1`
/// 取 unread_count(web useNotificationsUnread 同款),驱动我的 tab badge
/// 与我的页「通知」入口红点(全局未读,无逐项目口径)。
///
/// F15 增强(project-subscription-notify):未读数较上次**上涨**时追加一次
/// `GET /notifications?limit=10`,筛「未读 + kind=upload_alert + id 未记录过
/// 且晚于水位」逐条经 [Notifier.I.sendUploadAlert] 弹本地横幅(**前台语义,
/// 不受传输通知「后台才发」口径影响**)。防轰炸两道闸(既有 badge 计数/
/// 徽标行为零变化,未上涨的拍不追加任何请求):
/// ① 冷启动首拍(起轮/登出重登/回前台第一拍)只吸收 top-1 建基线不弹
///    ——登录带积压/后台积压不整批轰炸(后台不弹=方案 D1 已知边界);
/// ② 时间水位 = 已观察到的最新通知 created_at(未上涨拍顺手吸收 top-1);
///    扫描只弹晚于水位的条目,水位前(会话开启前)的历史未读永不补弹。
/// 登出/进后台停轮即复位三态。60s/项目去重由服务端承担,客户端按 id 防重。
class UnreadPoller extends PollingController {
  /// [sessionOverride] 仅供测试注入隔离实例;生产恒绑全局 [session]。
  UnreadPoller({
    Session? sessionOverride,
    this.api,
    this.uploadAlertSink,
    this.badgeSync,
  }) : _session = sessionOverride ?? session;

  final Session _session;

  /// 测试注入的 API(优先);生产为 null → 读 session.api(探活后才就绪)。
  final MsApi? api;

  /// 上传提醒横幅出口注入点(测试收集断言用,零平台通道);
  /// null = [Notifier.I.sendUploadAlert](真实插件通道)。
  final Future<void> Function(String title, String body)? uploadAlertSink;

  /// 桌面角标同步注入口(测试收集断言用,零平台通道);
  /// null = [PushBridge.I.setBadgeCount](仅 iOS 生效,其他平台 no-op)。
  final Future<void> Function(int count)? badgeSync;

  int _unreadCount = 0;

  /// 已弹/已记录的 upload_alert 通知 id(进程内;stop() 清)。
  final Set<String> _seenAlertIds = <String>{};

  /// 已观察到的最新通知 created_at(水位;null=尚无观察)。
  String? _alertWatermark;

  /// 冷启动首拍标记(stop() 复位 → 重登/回前台重新吸收基线)。
  bool _coldTick = true;

  /// 当前全局未读数;写入即广播(badge/红点 AnimatedBuilder 重建)。
  int get unreadCount => _unreadCount;
  set unreadCount(int v) {
    if (v == _unreadCount) return;
    _unreadCount = v;
    notifyListeners();
  }

  /// 服务端对账 / 已读操作统一写口:更新应用内未读数(变化时通知 UI)并无条件
  /// 同步 iOS 桌面角标(不因 0==0 短路,兜底历史残留或休眠期 APNs 漂移)。
  /// 注意:stop() 进后台只复位内存 unreadCount,严禁调本方法(防后台误清角标)。
  void syncUnreadCount(int v) {
    final n = v < 0 ? 0 : v;
    unreadCount = n;
    _syncBadge(n);
  }

  void _syncBadge(int count) {
    final sink = badgeSync;
    if (sink != null) {
      sink(count).ignore();
    } else {
      PushBridge.I.setBadgeCount(count).ignore();
    }
  }

  @override
  bool canPoll() => _session.me != null && effectiveApi != null;

  /// API 解析:注入优先,否则会话 API(未探活/未登录为 null)。
  MsApi? get effectiveApi => api ?? _session.api;

  @override
  void stop() {
    super.stop();
    // P2-5:登出/401 停轮即清零复位 —— 防重登后、首轮 tick 落地前
    // 短暂显示上一账号的计数(进后台停轮同样复位,回前台 refreshNow 立即重拉)。
    unreadCount = 0;
    // F15:横幅扫描态一并复位 —— 重登/回前台重新冷启动基线(历史不补弹)。
    _seenAlertIds.clear();
    _alertWatermark = null;
    _coldTick = true;
  }

  @override
  Future<void> performTick() async {
    final api = effectiveApi;
    if (api == null) return;
    // silent:未读数轮询失败由下一拍自愈,不触发全局报错页(30s 连环失败
    // 会让 3s 冷却窗形同虚设,D6 初衷失效)。
    final list = await api.notifications.list(limit: 1, silent: true);
    // 在途拍竞态守卫:HTTP 在途期间若已被 stop(登出/401/切后台),晚到的旧拍
    // 整拍丢弃 —— 防旧账号未读数重新写回内存并下发桌面角标(登出后角标残留
    // 旧账号未读数直到下次登录);stop() 已复位内存,跳过整拍不损 UI。
    if (!_active) return;
    final prev = _unreadCount;
    syncUnreadCount(list.unreadCount); // UI badge 行为零变化;桌面角标无条件对账
    final cold = _coldTick;
    _coldTick = false;
    if (list.unreadCount <= prev) {
      _absorb(list.items); // 未上涨:顺手吸收 top-1 建水位,历史 id 不滞留
      return;
    }
    if (cold) {
      // 冷启动首拍即上涨(登录带积压/后台积压):只立基线不扫描不弹
      _absorb(list.items);
      return;
    }
    await _scanUploadAlerts(api); // 上涨 → 扫描弹横幅
  }

  /// 吸收 top-1 观察:记 id(永不弹)+ 推进水位(最新 created_at)。
  void _absorb(Iterable<NotificationItem> items) {
    for (final n in items) {
      _seenAlertIds.add(n.id);
      final t = n.createdAt;
      if (t.isNotEmpty &&
          (_alertWatermark == null || _isAfter(t, _alertWatermark!))) {
        _alertWatermark = t;
      }
    }
  }

  /// 未读上涨 → 拉最近 10 条筛「未读 upload_alert + 未记录过 + 晚于水位」
  /// 逐条弹横幅。扫描失败静默:badge 已更新,横幅错过本轮,下一拍上涨自愈。
  /// iOS 生产路径([uploadAlertSink] 为 null 且非注入)跳过本地横幅:
  /// upload_alert 前后台均由 APNs 远程推送承担(AppDelegate.willPresent 前台
  /// 补 banner),再发本地通知 = 前台双份横幅(2026-12-04 hardening);id
  /// 照常记录防重。Android/web 维持本地横幅现状;测试注入出口不受影响。
  Future<void> _scanUploadAlerts(MsApi api) async {
    try {
      final page = await api.notifications.list(limit: 10, silent: true);
      for (final n in page.items) {
        if (n.kind != 'upload_alert' || !n.isUnread) continue;
        if (!_seenAlertIds.add(n.id)) continue; // 已弹/已记过
        final wm = _alertWatermark;
        if (wm != null && !_isAfter(n.createdAt, wm)) {
          continue; // 水位前(会话开启前)的历史未读不补弹
        }
        final injectedSink = uploadAlertSink;
        if (injectedSink != null) {
          await injectedSink(n.title, n.body ?? '');
        } else if (kIsWeb || !Platform.isIOS) {
          await Notifier.I.sendUploadAlert(n.title, n.body ?? '');
        }
      }
    } catch (_) {
      // 静默自愈(与未读数轮询同哲学):不进全局报错页
    }
  }

  /// created_at 先后比较(ISO 同构串直接字典序即时间序;解析失败回落字典序)。
  static bool _isAfter(String a, String b) {
    final ta = DateTime.tryParse(a);
    final tb = DateTime.tryParse(b);
    if (ta != null && tb != null) return ta.isAfter(tb);
    return a.compareTo(b) > 0;
  }
}

/// 全局单例(§8.7 单一 PollingController;main.dart attach + Session 门控接线,
/// 默认绑全局 [session])。
final UnreadPoller unreadPoller = UnreadPoller();
