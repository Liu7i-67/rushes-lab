/// IosBgTask(iOS beginBackgroundTask 续命桥)单测(feat/ios-bg-enqueue A2,
/// §8.2 A-T13):mock `ms/ios_bg_task` 通道 —— begin 返回原生 taskId=7、
/// end(7) 通道收到 taskId=7、install 后原生到期回调(onExpire)触发并联动
/// end(7)(D3a:过期立即 end,不在传输阶段持有)。
///
/// 平台门控:实现以 `!kIsWeb && Platform.isIOS`(dart:io)判定 supported,
/// `debugDefaultTargetPlatformOverride` 管不到 dart:io,桌面宿主跑用例经
/// `platformOverride` 注入口注入 iOS(实现侧 @visibleForTesting 可测性缺口
/// 已补,PM 验收对齐;真机桥接另按 §11 T2 验收)。
library;

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/services/ios_bg_task.dart';

const _ch = MethodChannel('ms/ios_bg_task');

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final endArgs = <Object?>[]; // 'end' 调用 arguments(taskId map)
  var beginCalls = 0;

  setUp(() {
    // dart:io 门控在桌面宿主恒 false:注 true 打到通道逻辑(仅测内存)
    IosBgTask.platformOverride = () => true;
    beginCalls = 0;
    endArgs.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(_ch, (call) async {
          switch (call.method) {
            case 'begin':
              beginCalls++;
              return 7;
            case 'end':
              endArgs.add(call.arguments);
              return null;
          }
          return null;
        });
  });

  tearDown(() {
    IosBgTask.platformOverride = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(_ch, null);
    IosBgTask.onExpire = null;
  });

  test('A-T13: begin 返回原生 taskId=7,fake 通道收到 begin', () async {
    final id = await IosBgTask.begin();
    expect(id, 7);
    expect(beginCalls, 1);
  });

  test('A-T13: end(7) → 通道收到 end(taskId=7)', () async {
    await IosBgTask.end(7);
    expect((endArgs.single as Map)['taskId'], 7);
  });

  test('A-T13: install 后原生到期回调触发 onExpire 并联动 end(7)(D3a)', () async {
    var expired = -1;
    IosBgTask.install();
    IosBgTask.onExpire = (taskId) {
      expired = taskId;
      IosBgTask.end(taskId); // 过期立即 end(调用方接线口径)
    };
    // 模拟原生 → Dart 的 onExpire 调用(通道默认 StandardMethodCodec 编码)
    await TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .handlePlatformMessage(
          'ms/ios_bg_task',
          const StandardMethodCodec().encodeMethodCall(
            const MethodCall('onExpire', {'taskId': 7}),
          ),
          (_) {},
        );
    expect(expired, 7, reason: 'expirationHandler 回调透传 taskId');
    expect((endArgs.single as Map)['taskId'], 7, reason: '过期即 end(D3a)');
  });
}
