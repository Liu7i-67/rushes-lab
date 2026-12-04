/// MessageForeground — 安卓常驻消息服务(feat/app-push-notification 过渡方案)
/// + **单槽仲裁共享状态**(本文件为槽位归属的承载点,transfer_foreground.sync
/// 为仲裁执行方)。
///
/// 背景:传输前台服务(mobile-ux-polish-2 R4d)选型 flutter_foreground_task
/// ^11.0.3,该版本为**单服务设计**——`startService` 在有服务运行时抛
/// ServiceAlreadyStartedException、通知渠道与 stopWithTask 均为 `init()` 全局
/// 静态(渠道=ms_transfer_fg「传输进行中」LOW,stopWithTask=true 滑掉即停,
/// 均维持现状不动)。消息服务与传输服务共享唯一服务槽,按登录态仲裁:
/// - **登录后消息服务占槽常驻**:`startService(serviceId: 257)`,通知
///   「浣花视界 / 消息提醒运行中」(仅提进程优先级,轮询仍在主 isolate);
///   传输已占槽则不争抢,只记登录态等传输结束接管;
/// - **传输会话让位/回收**(仲裁分支见 transfer_foreground.sync):入队不
///   startService、改 `updateService` 文案「正在传输 N 个任务」(槽主记
///   transfer),全终态文案切回消息(槽主记回 message,**不 stopService**——
///   服务实例零启停,仅通知文案切换);
/// - **登出**:槽主是 message 才 stop;槽主是 transfer 不抢停(等传输结束因
///   loggedIn=false 走传输原有路径停,与既有行为完全一致)。
///
/// 已知边界(方案定稿,不技术强解):滑掉 App(stopWithTask=true 现状)服务
/// 与主 isolate 同亡,收不到后台消息;Android 14+ dataSync 前台服务 6h/24h
/// 系统限时,超时被杀后由下次登录态事件的存活探针兜底重启(非定时轰炸);
/// 通知渠道沿用全局配置「传输进行中」(单槽约束下无法独立渠道,取舍见
/// changelog)。失败全部 try/catch 静默(ServiceRequestFailure 已封装不外抛),
/// 对齐项目 best-effort「失败仅 log」惯例,不重试轰炸。
library;

import 'dart:io' show Platform;

import 'package:flutter/foundation.dart' show visibleForTesting;
import 'package:flutter_foreground_task/flutter_foreground_task.dart';

import 'app_log.dart';

/// 消息服务通知 serviceId(与传输 257/256 并不并存——单槽下同一时刻只有
/// 一个服务实例;256=登出态传输启动,257=登录态消息启动,通知 id 跟随启动方)。
@visibleForTesting
const kMessageForegroundServiceId = 257;

/// 服务通知标题/正文(低调口径:标题用 App 名,正文一句常驻说明)。
@visibleForTesting
const kMessageForegroundNotificationTitle = '浣花视界';
@visibleForTesting
const kMessageForegroundNotificationText = '消息提醒运行中';

/// 服务通知小图标 meta-data 名(与 transfer_foreground.kForegroundIconMetaData
/// 同值——复用 manifest 单一 meta-data → @drawable/ic_notification;各自独立
/// 常量避免 message↔transfer 循环 import,同 notifier.kNotifierAndroidAppPackage
/// 先例)。
const kMessageForegroundIconMetaData = 'ms_transfer_fg_notification_icon';

/// 槽位归属:空闲(none)/消息服务占槽(message)/传输会话接管(transfer)。
enum SlotOwner { none, message, transfer }

/// 消息服务启停委托(测试注入记录;生产=FlutterForegroundTask 平台通道)。
abstract class MessageForegroundDelegate {
  /// 启动消息服务(serviceId=257,「浣花视界 / 消息提醒运行中」)。
  Future<void> start();

  /// 传输会话结束让槽:服务已在跑,仅刷标题+正文回消息文案(标题一并归一)。
  Future<void> resume();

  /// 停止服务(登出且槽主是 message)。
  Future<void> stop();
}

/// 真实委托:fft 静态 API,ServiceRequestFailure 统一转抛由
/// [MessageForeground]/transfer_foreground 仲裁侧记日志。**不带 callback**
/// (TaskHandler 空壳无业务,单槽下不另设 handler 防覆盖传输侧注册;服务仅
/// 提进程优先级,轮询仍在主 isolate);dataSync 类型与 manifest 声明一致。
class FlutterMessageForegroundDelegate implements MessageForegroundDelegate {
  const FlutterMessageForegroundDelegate();

  @override
  Future<void> start() async {
    final result = await FlutterForegroundTask.startService(
      serviceId: kMessageForegroundServiceId,
      serviceTypes: const [ForegroundServiceTypes.dataSync],
      notificationTitle: kMessageForegroundNotificationTitle,
      notificationText: kMessageForegroundNotificationText,
      notificationIcon: const NotificationIcon(
        metaDataName: kMessageForegroundIconMetaData,
      ),
    );
    if (result is ServiceRequestFailure) throw result.error;
  }

  @override
  Future<void> resume() async {
    final result = await FlutterForegroundTask.updateService(
      notificationTitle: kMessageForegroundNotificationTitle,
      notificationText: kMessageForegroundNotificationText,
    );
    if (result is ServiceRequestFailure) throw result.error;
  }

  @override
  Future<void> stop() async {
    final result = await FlutterForegroundTask.stopService();
    if (result is ServiceRequestFailure) throw result.error;
  }
}

/// 常驻消息服务管理单例 + 槽位共享状态:main 经 session 监听挂 [sync],
/// transfer_foreground 仲裁读写 [owner];轮询 gate 消费 [slotAlive]。
/// (flutter_foreground_task 全局 init 由 TransferForeground.init 承担,本类
/// 不重复 init——initCommunicationPort/全局渠道与 stopWithTask 均须单次配置。)
class MessageForeground {
  static final MessageForeground I = MessageForeground._();

  /// 测试注入口:注入服务存活探针(单测环境无平台通道,真实探针异常即按
  /// 「仍在跑」保守处理);null=真实 FlutterForegroundTask.isRunningService。
  @visibleForTesting
  static bool Function()? runningProbeOverride;

  bool _isAndroid = false;
  MessageForegroundDelegate? _delegate;

  MessageForeground._() : _isAndroid = Platform.isAndroid {
    _delegate = const FlutterMessageForegroundDelegate();
  }

  /// 测试构造:注入平台分支与启停委托(独立实例,不触全局 [I] 状态;
  /// 构造体赋值形式与 TransferForeground.test 同款)。
  @visibleForTesting
  MessageForeground.test({
    bool isAndroid = true,
    MessageForegroundDelegate? delegate,
  }) {
    _isAndroid = isAndroid;
    _delegate = delegate;
  }

  SlotOwner _owner = SlotOwner.none;
  bool _loggedIn = false;

  /// 槽位归属(transfer_foreground 仲裁读;变更走本类方法保口径单一)。
  SlotOwner get owner => _owner;

  /// 最近一次 [sync] 记住的登录态(登出态传输原路径的判据)。
  bool get loggedIn => _loggedIn;

  /// 槽活着(轮询 gate 用):登录态且槽被占(消息常驻或传输接管中)。
  /// 非登录恒 false;iOS 由调用方 Platform.isAndroid 先短路。
  bool get slotAlive => _loggedIn && _owner != SlotOwner.none;

  /// 登录态门控(main 经 session 监听接入):
  /// - 登录:槽主是 transfer → 不争抢(loggedIn 已记,等传输结束接管);槽主
  ///   是 message → 存活探针(服务被系统杀则落回空闲重启;仅登录态变化事件
  ///   触发,非定时轰炸;探针失败按仍在跑保守处理);槽空闲 → 启动;
  /// - 登出:槽主是 message → stop(意图已表达,成败均置 none 防反复 stop,
  ///   同传输停止口径);槽主是 transfer → **不抢停**(等传输结束走原路径)。
  /// 仅 Android 生效;非 Android 只记登录态(slotAlive 仍恒 false,轮询 gate
  /// 不受影响)。任何失败只记日志不外抛。
  Future<void> sync(bool loggedIn) async {
    _loggedIn = loggedIn;
    if (!_isAndroid) return;
    final delegate = _delegate;
    if (delegate == null) return;
    if (!loggedIn) {
      if (_owner == SlotOwner.message) {
        try {
          await delegate.stop();
          AppLog.info('message_fg', '消息服务已停止(登出)');
        } catch (e) {
          AppLog.error('message_fg', '消息服务停止失败(停止意图已表达)', e);
        }
        _owner = SlotOwner.none;
      }
      return;
    }
    if (_owner == SlotOwner.transfer) return; // 传输占槽:不争抢
    if (_owner == SlotOwner.message) {
      var running = true;
      final probe = runningProbeOverride;
      try {
        running = probe != null
            ? probe()
            : await FlutterForegroundTask.isRunningService;
      } catch (_) {
        /* 探针失败按仍在跑保守处理 */
      }
      if (running) return;
      _owner = SlotOwner.none; // 服务已被系统杀(dataSync 限时等)→ 落回空闲重启
    }
    try {
      await delegate.start();
      _owner = SlotOwner.message;
      AppLog.info(
        'message_fg',
        '消息服务已启动(登录常驻,serviceId=$kMessageForegroundServiceId)',
      );
    } on ServiceAlreadyStartedException {
      // 传输已占槽(登录与传输启停竞态窗口):不争抢,槽主记 transfer
      _owner = SlotOwner.transfer;
      AppLog.info('message_fg', '槽被传输占用,消息服务待接管(loggedIn 已记)');
    } catch (e) {
      AppLog.error('message_fg', '消息服务启动失败(下次登录态变化重试)', e);
    }
  }

  /// 传输会话让槽记账(transfer_foreground 仲裁接管成功后调:槽主→transfer)。
  void yieldToTransfer() => _owner = SlotOwner.transfer;

  /// 传输会话结束让槽(transfer_foreground 仲裁全终态分支调):文案切回消息
  /// (标题一并归一),成功才把槽主记回 message——失败上抛由调用方记日志,
  /// 槽主保持 transfer 下个变化点重试(同传输「文案刷新失败不改运行态」口径)。
  Future<void> resumeAsMessage() async {
    final delegate = _delegate;
    if (delegate == null) throw StateError('消息服务委托未就绪');
    await delegate.resume();
    _owner = SlotOwner.message;
  }

  /// 登出态传输原路径的槽主记账(transfer_foreground 原 start 成功 / stop
  /// 表达停止意图后调;仅写状态无控制流,登出态行为零变化)。
  void noteTransferOwned(bool held) =>
      _owner = held ? SlotOwner.transfer : SlotOwner.none;
}
