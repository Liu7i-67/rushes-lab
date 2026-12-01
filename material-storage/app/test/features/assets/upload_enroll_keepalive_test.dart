/// P1-1/D3a 最小用例:入伍续命包裹 begin/end 配对——begin 拿 taskId,run
/// settle 后 end 收到同一 id;run 抛错 end 仍发(finally);begin null(非 iOS
/// /降级)不调 end。IosBgTask 经 platformOverride + 方法通道 mock 挡网
/// (宿主 Windows 非 iOS,dart:io Platform 管不到,override 注 true)。
library;

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/features/assets/upload_enroll_flow.dart';
import 'package:ms_app/services/ios_bg_task.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const ch = MethodChannel('ms/ios_bg_task');
  var beginCalls = 0;
  final endTaskIds = <Object?>[];

  setUp(() {
    beginCalls = 0;
    endTaskIds.clear();
    IosBgTask.platformOverride = () => true;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(ch, (call) async {
          if (call.method == 'begin') {
            beginCalls += 1;
            return beginCalls; // taskId 递增:1, 2, …
          }
          if (call.method == 'end') {
            endTaskIds.add((call.arguments as Map)['taskId']);
            return null;
          }
          return null;
        });
  });

  tearDown(() {
    IosBgTask.platformOverride = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(ch, null);
  });

  test('begin/end 配对:run 正常完成,end 收到同一 taskId(D3a 即释)', () async {
    final r = await withEnrollKeepalive(() async => 'ok');
    expect(r, 'ok');
    expect(beginCalls, 1, reason: 'enroll 启动前 begin 一次');
    expect(endTaskIds, [1], reason: 'settle 后 end 同一 taskId');
  });

  test('run 抛错:end 仍配对发出(finally),异常照常上抛', () async {
    await expectLater(
      withEnrollKeepalive<int>(() async => throw StateError('boom')),
      throwsStateError,
    );
    expect(beginCalls, 1);
    expect(endTaskIds, [1], reason: 'finally 保证 end 不漏');
  });

  test('非 iOS(begin 返回 null):不调 end,run 照常执行', () async {
    IosBgTask.platformOverride = () => false; // supported=false,连通道都不打
    final r = await withEnrollKeepalive(() async => 7);
    expect(r, 7);
    expect(beginCalls, 0);
    expect(endTaskIds, isEmpty);
  });
}
