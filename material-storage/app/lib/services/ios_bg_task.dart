/// IosBgTask — iOS `beginBackgroundTask` 续命桥(ios-bg-enqueue A2 / §6 F5)。
///
/// 用途:入伍编排(upload enroller)进行中切后台时申请系统续命(~30s 预算),
/// 让「建会话→批量签→分片全量入队」继续跑完;入队完毕或系统到期立即 end
/// (D3a:不在传输阶段持有——分片传输由系统 background URLSession 接管)。
/// 非 iOS 平台全部降级 no-op:begin 返回 null,调用方按「无续命」继续。
library;

import 'dart:io' show Platform;

import 'package:flutter/foundation.dart' show kIsWeb, visibleForTesting;
import 'package:flutter/services.dart' show MethodCall, MethodChannel;

import 'app_log.dart';

/// iOS beginBackgroundTask 续命桥(MethodChannel `ms/ios_bg_task`)。
class IosBgTask {
  IosBgTask._();

  static const _ch = MethodChannel('ms/ios_bg_task');

  /// 测试注入口:注入平台判定(dart:io Platform 管不到桌面宿主,Windows 上
  /// 跑 A-T13 须注 true);null=真实 Platform.isIOS。
  @visibleForTesting
  static bool Function()? platformOverride;

  /// 仅 iOS 生效;web 无 dart:io,靠 kIsWeb 先短路。
  static bool get supported =>
      !kIsWeb && (platformOverride?.call() ?? Platform.isIOS);

  /// 申请续命;返回原生 taskId(非 iOS / 失败返回 null,调用方按「无续命」继续)。
  static Future<int?> begin() async {
    if (!supported) return null;
    try {
      return await _ch.invokeMethod<int>('begin');
    } catch (e) {
      AppLog.error('ios_bg_task', 'begin 失败,降级为无续命', e);
      return null;
    }
  }

  /// 结束续命(入伍完成/系统到期;未知 taskId 原生侧忽略,幂等)。
  static Future<void> end(int taskId) async {
    if (!supported) return;
    try {
      await _ch.invokeMethod<void>('end', {'taskId': taskId});
    } catch (e) {
      AppLog.error('ios_bg_task', 'end 失败(taskId=$taskId),忽略', e);
    }
  }

  /// 过期回调:原生 expirationHandler 触发时经 invokeMethod 'onExpire' {taskId} 回调。
  static void Function(int taskId)? onExpire;

  /// main 调用一次:挂 handler 接收 'onExpire'(非 iOS no-op)。
  static void install() {
    if (!supported) return;
    _ch.setMethodCallHandler((MethodCall call) async {
      if (call.method != 'onExpire') return null;
      final taskId = (call.arguments as Map?)?['taskId'];
      final cb = onExpire;
      if (taskId is int && cb != null) cb(taskId);
      return null;
    });
  }
}
