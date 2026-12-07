/// PushBridge(iOS APNs 桥)单测(2026-12-04 hardening,文档 §2.1):
/// - attach 冷启动拉取:getApnsToken 缓存 token——已登录立即上报 + 补权限;
///   未登录留 pending,登录态出现(syncSession)补报;
/// - syncSession 授权防重:连续多次登录态事件 + apnsToken 回调,requestAuth
///   成功后本会话仅 1 次;抛异常不置闸,下次登录态事件可重试;
///   granted=false(明确拒绝)同置闸(有效结论,不重复打扰);
/// - 非 iOS 平台(platformOverride=false):attach/syncSession 全程 no-op,
///   不触碰平台通道;
/// - 登出注销已上报 token(DELETE best-effort)+ 下发 setBadgeCount(0)
///   清桌面角标(防残留前账号未读);
/// - setBadgeCount 桌面角标同步(ios-badge-sync):无同值短路(连续同值也
///   每次下发)/负数 clamp 0/通道异常静默吞/非 iOS 零通道调用。
/// - popPendingTap / notificationTap:冷启动拉取与运行期点击均可触发注入回调。
/// 通道 mock=TestDefaultBinaryMessenger(ios_bg_task_test 同款);平台门控经
/// platformOverride 注入(桌面宿主 dart:io Platform.isIOS 恒 false)。
library;

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/devices_api.dart';
import 'package:ms_app/core/api/ms_api.dart';
import 'package:ms_app/core/session.dart';
import 'package:ms_app/models/models.dart';
import 'package:ms_app/services/push_bridge.dart';

const _ch = MethodChannel('ms_app/push');
const _kToken =
    'a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90';

/// 上报/注销记录桩(零 HTTP;DevicesApi 薄封装子类覆写两方法)。
class _RecordingDevicesApi extends DevicesApi {
  _RecordingDevicesApi() : super(_stub);

  static final _stub = MsApi(baseUrl: 'http://push.test.local');

  final registered = <String>[];
  final deleted = <String>[];

  @override
  Future<void> registerPushToken({
    required String platform,
    required String token,
  }) async {
    registered.add(token);
  }

  @override
  Future<void> deletePushToken({
    required String platform,
    required String token,
  }) async {
    deleted.add(token);
  }
}

class _PushApi extends MsApi {
  _PushApi() : super(baseUrl: 'http://push.test.local');

  late final _devices = _RecordingDevicesApi();

  @override
  _RecordingDevicesApi get devices => _devices;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  final calls = <MethodCall>[]; // Dart→native 全量调用记录(非 iOS 用例断言空)
  String? cachedToken; // getApnsToken 返回值(native 冷启动缓存)
  Object? pendingTap; // popPendingTap 返回值
  var requestAuthCalls = 0;
  var requestAuthThrows = false;
  var granted = true;
  final taps = <int>[]; // onNotificationTap 触发次数收集
  final badgeCalls = <int>[]; // setBadgeCount 入参记录(角标同步用例断言)
  var badgeThrows = false; // setBadgeCount 抛 PlatformException(异常吞掉用例)

  /// attach 的 popPendingTap/getApnsToken 与 syncSession 的上报/权限链全是
  /// fire-and-forget:推两轮事件循环排空微任务。
  Future<void> flush() async {
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);
  }

  /// 模拟原生 → Dart 通道消息(apnsToken / notificationTap)。
  Future<void> nativeCall(String method, [Object? args]) async {
    await TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .handlePlatformMessage(
          'ms_app/push',
          const StandardMethodCodec().encodeMethodCall(
            MethodCall(method, args),
          ),
          (_) {},
        );
    await flush();
  }

  setUp(() {
    // 桌面宿主跑不出 dart:io iOS:默认注 true(非 iOS 用例内单独注 false)
    PushBridge.platformOverride = () => true;
    calls.clear();
    cachedToken = null;
    pendingTap = null;
    requestAuthCalls = 0;
    requestAuthThrows = false;
    granted = true;
    taps.clear();
    badgeCalls.clear();
    badgeThrows = false;
    PushBridge.I.resetForTest();
    PushBridge.I.onNotificationTap = () => taps.add(taps.length);
    session
      ..api = null
      ..me = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(_ch, (call) async {
          calls.add(call);
          switch (call.method) {
            case 'popPendingTap':
              return pendingTap;
            case 'getApnsToken':
              return cachedToken;
            case 'requestAuth':
              requestAuthCalls++;
              if (requestAuthThrows) throw PlatformException(code: 'push-test');
              return granted;
            case 'setBadgeCount':
              if (badgeThrows) throw PlatformException(code: 'push-test');
              badgeCalls.add((call.arguments as Map)['count'] as int);
              return null;
          }
          return null;
        });
  });

  tearDown(() {
    PushBridge.platformOverride = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(_ch, null);
    PushBridge.I.resetForTest();
    session
      ..api = null
      ..me = null;
  });

  group('attach 冷启动拉取 getApnsToken(hardening:token 竞态兜底)', () {
    test('native 有缓存 token + 已登录:立即上报并补权限;后续登录态事件防重', () async {
      final api = _PushApi();
      session
        ..api = api
        ..me = Me(id: 'u0', name: '甲');
      cachedToken = _kToken;

      PushBridge.I.attach();
      await flush();

      expect(api.devices.registered, [_kToken], reason: '已登录即上报缓存 token');
      expect(requestAuthCalls, 1, reason: '拉到 token 且已登录 → 幂等补权限');

      // 登录态事件(refreshMe 等)再触发:授权已置闸、pending 已清,均不重复
      PushBridge.I.syncSession();
      await flush();
      expect(requestAuthCalls, 1, reason: '授权成功落盘后本会话防重');
      expect(api.devices.registered, [_kToken], reason: '上报成功不重复上报');
    });

    test('native 有缓存 token + 未登录:留 pending,登录态出现补报', () async {
      final api = _PushApi();
      session.api = api; // 未登录
      cachedToken = _kToken;

      PushBridge.I.attach();
      await flush();

      expect(api.devices.registered, isEmpty, reason: '未登录不上报');
      expect(requestAuthCalls, 0, reason: '未登录不请求权限');

      // 登录(syncSession 由 Session notify 驱动,测试直接调)
      session.me = Me(id: 'u0', name: '甲');
      PushBridge.I.syncSession();
      await flush();

      expect(api.devices.registered, [_kToken], reason: '登录后补报 pending');
      expect(requestAuthCalls, 1, reason: '登录补请权限一次');
    });

    test('native 无缓存 token(getApnsToken 空):无动作不炸', () async {
      final api = _PushApi();
      session
        ..api = api
        ..me = Me(id: 'u0', name: '甲');

      PushBridge.I.attach();
      await flush();

      expect(api.devices.registered, isEmpty);
      expect(requestAuthCalls, 0);
    });
  });

  group('syncSession 授权防重(hardening:requestAuth 会话级闸)', () {
    test('连续 syncSession + apnsToken 回调:requestAuth 成功后本会话仅 1 次', () async {
      final api = _PushApi();
      session
        ..api = api
        ..me = Me(id: 'u0', name: '甲');

      PushBridge.I.attach();
      await flush();
      PushBridge.I.syncSession(); // 登录
      await flush();
      PushBridge.I.syncSession(); // refreshMe 再 notify
      await flush();
      expect(requestAuthCalls, 1, reason: '多次登录态事件只请求一次');

      await nativeCall('apnsToken', {'token': _kToken});
      expect(api.devices.registered, [_kToken], reason: 'token 回调照常上报');
      expect(requestAuthCalls, 1, reason: '回调路径的幂等补请被防重闸挡住');
    });

    test('requestAuth 抛异常:不置闸,下次登录态事件重试;成功后置闸', () async {
      final api = _PushApi();
      session
        ..api = api
        ..me = Me(id: 'u0', name: '甲');
      requestAuthThrows = true;

      PushBridge.I.attach();
      await flush();
      PushBridge.I.syncSession();
      await flush();
      expect(requestAuthCalls, 1, reason: '第一次请求(通道异常,被吞不炸)');

      requestAuthThrows = false;
      PushBridge.I.syncSession();
      await flush();
      expect(requestAuthCalls, 2, reason: '失败不置闸,下次登录态事件可重试');

      PushBridge.I.syncSession();
      await flush();
      expect(requestAuthCalls, 2, reason: '成功落盘后置闸');
    });

    test('granted=false(明确拒绝)也是有效结论:同置防重闸', () async {
      final api = _PushApi();
      session
        ..api = api
        ..me = Me(id: 'u0', name: '甲');
      granted = false;

      PushBridge.I.attach();
      await flush();
      PushBridge.I.syncSession();
      await flush();
      expect(requestAuthCalls, 1);
      PushBridge.I.syncSession();
      await flush();
      expect(requestAuthCalls, 1, reason: '拒绝是有效结论,不重复打扰(引导走设置页)');
    });
  });

  test('非 iOS:attach/syncSession 全程 no-op,不触碰平台通道', () async {
    final api = _PushApi();
    session
      ..api = api
      ..me = Me(id: 'u0', name: '甲');
    PushBridge.platformOverride = () => false;
    cachedToken = _kToken;

    PushBridge.I.attach();
    await flush();
    PushBridge.I.syncSession();
    await flush();
    await nativeCall('apnsToken', {'token': _kToken}); // 无人接:静默丢弃

    expect(calls, isEmpty, reason: 'supported=false 不触通道');
    expect(api.devices.registered, isEmpty);
    expect(requestAuthCalls, 0);
  });

  test('登出:已上报 token 经 DELETE 注销(best-effort)', () async {
    final api = _PushApi();
    session
      ..api = api
      ..me = Me(id: 'u0', name: '甲');
    PushBridge.I.attach();
    await flush();
    await nativeCall('apnsToken', {'token': _kToken});
    expect(api.devices.registered, [_kToken]);

    session.me = null; // 登出
    PushBridge.I.syncSession();
    await flush();

    expect(api.devices.deleted, [_kToken], reason: '登出注销已上报 token');
    expect(api.devices.registered, [_kToken], reason: 'pending 有意不清(防漏报)');
    expect(badgeCalls, [0], reason: '登出清会话即清桌面角标,防残留前账号未读');
  });

  group('setBadgeCount(桌面角标同步)', () {
    test('正常下发与负数兜底:连续同值不短路,-5 clamp 0', () async {
      await PushBridge.I.setBadgeCount(3);
      await PushBridge.I.setBadgeCount(0);
      await PushBridge.I.setBadgeCount(0);
      await PushBridge.I.setBadgeCount(-5);

      expect(badgeCalls, [
        3,
        0,
        0,
        0,
      ], reason: '不做同值短路(OS 角标可能被 APNs/历史残留改写,每次都强制对齐);负数归零');
      expect(calls.length, 4, reason: '每次调用都真实下发通道');
    });

    test('通道异常静默吞:PlatformException 不外抛(best-effort 不影响业务流)', () async {
      badgeThrows = true;

      await PushBridge.I.setBadgeCount(2); // 不抛即通过

      expect(calls.single.method, 'setBadgeCount', reason: '通道确已调用,异常被桥吞掉');
      expect(badgeCalls, isEmpty, reason: '失败路径无成功下发记录,且不向上传播');
    });

    test('非 iOS 静默 no-op:platformOverride=false 零通道调用', () async {
      PushBridge.platformOverride = () => false;

      await PushBridge.I.setBadgeCount(5);

      expect(calls, isEmpty, reason: 'supported=false 不触通道');
      expect(badgeCalls, isEmpty);
    });
  });

  group('通知点击(tap)', () {
    test('冷启动:popPendingTap 拉回缓存 tap → 注入回调触发', () async {
      pendingTap = {'action': 'default', 'title': 't', 'body': 'b'};
      PushBridge.I.attach();
      await flush();
      expect(taps, isNotEmpty, reason: '冷启动缓存 tap 经拉取触发回调');
    });

    test('运行期:notificationTap 消息 → 注入回调触发', () async {
      PushBridge.I.attach();
      await flush();
      expect(taps, isEmpty);
      await nativeCall('notificationTap', {
        'action': 'default',
        'title': 't',
        'body': 'b',
      });
      expect(taps.length, 1, reason: '运行期点击直触发(不经缓存)');
    });
  });
}
