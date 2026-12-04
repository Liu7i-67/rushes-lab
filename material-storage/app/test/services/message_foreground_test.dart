/// MessageForeground + 单槽仲裁单测(feat/app-push-notification 安卓过渡):
/// - 登录占槽:启动一次(257/文案锚),幂等不重复;登出停一次防反复;
/// - 不争抢:传输已占槽(start 抛 ServiceAlreadyStartedException)→ 槽主记
///   transfer、不再尝试;登出 transfer 占槽不抢停;
/// - 自愈探针:槽主 message 但服务已死 → 落回空闲重启(仅登录态事件触发);
/// - 仲裁(经 TransferForeground.test 注入同一槽):消息占槽 + 入队 → 零
///   start、update 切文案;计数防抖;全终态 → resume 切回、零 stop;
///   resume 失败槽主不动下轮重试;槽空闲兜底 start;登出态走原路径;
/// - 平台分支:iOS(isAndroid=false)完全不触委托;
/// - 轮询 gate 锚:slotAlive = loggedIn ∧ owner≠none。
/// 全程注入式委托,零平台通道(runningProbeOverride 注入存活探针)。
library;

import 'package:flutter_foreground_task/flutter_foreground_task.dart'
    show ServiceAlreadyStartedException;
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/services/message_foreground.dart';
import 'package:ms_app/services/transfer_foreground.dart';

/// 记录式消息委托:start/resume/stop 调用计数全收;[startThrows] 注入启动
/// 异常(占用类 ServiceAlreadyStartedException / 其他失败可切换)。
class RecordingMessageDelegate implements MessageForegroundDelegate {
  Object? startThrows;
  String? failOn;
  var starts = 0;
  var resumes = 0;
  var stops = 0;

  @override
  Future<void> start() async {
    final throwsWhat = startThrows;
    if (throwsWhat != null) throw throwsWhat;
    starts++;
  }

  @override
  Future<void> resume() async {
    if (failOn == 'resume') throw StateError('resume failed');
    resumes++;
  }

  @override
  Future<void> stop() async {
    if (failOn == 'stop') throw StateError('stop failed');
    stops++;
  }
}

/// 记录式传输委托(同 transfer_foreground_test 口径,收调用序列)。
class RecordingTransferDelegate implements ForegroundDelegate {
  final starts = <int>[];
  final updates = <int>[];
  var stops = 0;

  @override
  Future<void> start(int activeCount) async => starts.add(activeCount);

  @override
  Future<void> update(int activeCount) async => updates.add(activeCount);

  @override
  Future<void> stop() async => stops++;
}

void main() {
  tearDownAll(() {
    MessageForeground.runningProbeOverride = null;
  });

  group('登录占槽/登出停(消息服务生命周期)', () {
    test('登录 → 启动一次置槽主 message;重复 sync(true) 幂等不重复启', () async {
      final d = RecordingMessageDelegate();
      final msg = MessageForeground.test(delegate: d);

      await msg.sync(true);
      expect(d.starts, 1, reason: '登录 → 消息服务占槽常驻');
      expect(msg.owner, SlotOwner.message);
      expect(msg.slotAlive, isTrue, reason: '登录且槽活着(轮询 gate 依据)');

      MessageForeground.runningProbeOverride = () => true;
      await msg.sync(true);
      expect(d.starts, 1, reason: '已在跑(探针 true)不重复启');
    });

    test('文案/服务 id 锚:257、标题用 App 名、正文「消息提醒运行中」', () {
      expect(kMessageForegroundServiceId, 257);
      expect(kMessageForegroundServiceId, isNot(kTransferForegroundServiceId));
      expect(kMessageForegroundNotificationTitle, '浣花视界');
      expect(kMessageForegroundNotificationText, '消息提醒运行中');
      expect(
        kMessageForegroundIconMetaData,
        'ms_transfer_fg_notification_icon',
        reason: '复用 manifest 单一 meta-data → ic_notification(独立常量避循环 import)',
      );
    });

    test('登出且槽主 message → stop 一次;再 sync(false) 不重复 stop', () async {
      final d = RecordingMessageDelegate();
      final msg = MessageForeground.test(delegate: d);
      await msg.sync(true);

      await msg.sync(false);
      expect(d.stops, 1, reason: '登出停常驻');
      expect(msg.owner, SlotOwner.none);
      expect(msg.slotAlive, isFalse);

      await msg.sync(false);
      expect(d.stops, 1, reason: '停止意图已表达,防反复 stop(同传输口径)');
    });

    test('传输已占槽(占用类启动失败)→ 不争抢记槽主 transfer,不再尝试', () async {
      final d = RecordingMessageDelegate()
        ..startThrows = ServiceAlreadyStartedException();
      final msg = MessageForeground.test(delegate: d);

      await msg.sync(true);
      expect(d.starts, 0, reason: '启动被占用类失败吞掉');
      expect(msg.owner, SlotOwner.transfer, reason: '不争抢:槽主记传输,等结束接管');
      expect(msg.slotAlive, isTrue, reason: '登录态下传输占槽也算槽活着');

      await msg.sync(true);
      expect(d.starts, 0, reason: '槽主 transfer 期间不反复尝试(不争抢)');
    });

    test('普通启动失败 → 不置槽主,下次登录态变化重试', () async {
      final d = RecordingMessageDelegate()..startThrows = StateError('x');
      final msg = MessageForeground.test(delegate: d);

      await msg.sync(true);
      expect(msg.owner, SlotOwner.none);
      expect(msg.slotAlive, isFalse);

      d.startThrows = null;
      await msg.sync(true);
      expect(d.starts, 1, reason: '下次事件重试成功');
      expect(msg.owner, SlotOwner.message);
    });

    test('登出且槽主 transfer → 不抢停(等传输结束因 loggedIn=false 走原路径)', () async {
      final d = RecordingMessageDelegate();
      final msg = MessageForeground.test(delegate: d);
      msg.yieldToTransfer(); // 模拟传输会话接管中

      await msg.sync(false);
      expect(d.stops, 0, reason: '槽主是 transfer 不抢停');
      expect(msg.owner, SlotOwner.transfer, reason: '槽主不动,由传输原路径收尾');
    });

    test('自愈探针:槽主 message 但服务已死 → 落回空闲重启(登录态事件触发)', () async {
      final d = RecordingMessageDelegate();
      final msg = MessageForeground.test(delegate: d);
      await msg.sync(true);
      expect(d.starts, 1);

      MessageForeground.runningProbeOverride = () => false; // 服务已被系统杀
      await msg.sync(true);
      expect(d.starts, 2, reason: '探针见死 → 落回空闲重启(dataSync 限时兜底)');
      expect(msg.owner, SlotOwner.message);
    });

    test('iOS(isAndroid=false):任何 sync 都不触委托(非 Android 全跳过)', () async {
      final d = RecordingMessageDelegate();
      final msg = MessageForeground.test(isAndroid: false, delegate: d);

      await msg.sync(true);
      await msg.sync(false);
      expect(d.starts, 0);
      expect(d.stops, 0);
      expect(
        msg.slotAlive,
        isFalse,
        reason: 'gate 侧另有 Platform.isAndroid 短路,此处记账不越界',
      );
    });
  });

  group('单槽仲裁(经 TransferForeground.test 注入同一槽)', () {
    test('消息占槽 + 传输会话:零 start 零 stop,update 切文案/防抖/resume 切回', () async {
      final msgD = RecordingMessageDelegate();
      final msg = MessageForeground.test(delegate: msgD);
      final tD = RecordingTransferDelegate();
      final tfg = TransferForeground.test(delegate: tD, messageSlot: msg);
      await msg.sync(true); // 消息占槽

      await tfg.sync(3);
      expect(tD.starts, isEmpty, reason: '槽被消息占用:入队不 startService');
      expect(tD.updates, [3], reason: '改 updateService 切「正在传输 3 个任务」');
      expect(msg.owner, SlotOwner.transfer);

      await tfg.sync(5);
      expect(tD.updates, [3, 5], reason: '计数变化刷文案');
      await tfg.sync(5);
      expect(tD.updates, hasLength(2), reason: '计数不变不刷(防通知抖动)');

      await tfg.sync(0);
      expect(tD.stops, 0, reason: '全终态不 stopService(服务实例继续承载消息)');
      expect(msgD.resumes, 1, reason: '文案切回「消息提醒运行中」');
      expect(msg.owner, SlotOwner.message);

      await tfg.sync(0);
      expect(msgD.resumes, 1, reason: '槽主已是 message,再报 0 无事');
    });

    test('resume 失败:槽主保持 transfer,下个变化点重试成功', () async {
      final msgD = RecordingMessageDelegate();
      final msg = MessageForeground.test(delegate: msgD);
      final tfg = TransferForeground.test(
        delegate: RecordingTransferDelegate(),
        messageSlot: msg,
      );
      await msg.sync(true);
      await tfg.sync(2); // 接管 → owner transfer
      expect(msg.owner, SlotOwner.transfer);

      msgD.failOn = 'resume';
      await tfg.sync(0);
      expect(msg.owner, SlotOwner.transfer, reason: '切回失败不改槽主');
      expect(msgD.resumes, 0);

      msgD.failOn = null;
      await tfg.sync(0);
      expect(msgD.resumes, 1);
      expect(msg.owner, SlotOwner.message);
    });

    test('槽空闲兜底:登录态槽空闲(消息启动失败残留)→ 照原路径 start', () async {
      final msgD = RecordingMessageDelegate()..startThrows = StateError('x');
      final msg = MessageForeground.test(delegate: msgD);
      final tD = RecordingTransferDelegate();
      final tfg = TransferForeground.test(delegate: tD, messageSlot: msg);
      await msg.sync(true); // 启动失败,槽空闲
      expect(msg.owner, SlotOwner.none);

      await tfg.sync(2);
      expect(tD.starts, [2], reason: '槽空闲兜底走 start(256)');
      expect(tD.updates, isEmpty);
      expect(msg.owner, SlotOwner.transfer);
    });

    test('登出态走原路径:启停照旧(与既有 transfer_foreground_test 同口径)', () async {
      final msgD = RecordingMessageDelegate();
      final msg = MessageForeground.test(
        delegate: msgD,
      ); // 未 sync(true):loggedIn=false
      final tD = RecordingTransferDelegate();
      final tfg = TransferForeground.test(delegate: tD, messageSlot: msg);

      await tfg.sync(2);
      expect(tD.starts, [2], reason: '登出态:入队 → 原路径 start(256)');
      await tfg.sync(0);
      expect(tD.stops, 1, reason: '登出态:全终态 → 原路径 stop(不留常驻)');
      expect(msgD.starts, 0, reason: '消息服务全程不参与');
      expect(msg.owner, SlotOwner.none, reason: '原路径槽主记账:stop 后槽空');
      expect(msg.slotAlive, isFalse);
    });

    test('登出后传输收尾:transfer 占槽不抢停 → loggedIn=false 原路径 stop', () async {
      final msgD = RecordingMessageDelegate();
      final msg = MessageForeground.test(delegate: msgD);
      final tD = RecordingTransferDelegate();
      final tfg = TransferForeground.test(delegate: tD, messageSlot: msg);
      await msg.sync(true);
      await tfg.sync(1); // 传输接管
      expect(msg.owner, SlotOwner.transfer);

      await msg.sync(false); // 传输进行中登出:不抢停
      expect(tD.stops, 0);
      expect(msg.slotAlive, isFalse, reason: 'loggedIn=false → 轮询 gate 立即失效');

      await tfg.sync(0); // 传输结束:loggedIn=false → 原路径 stop
      expect(tD.stops, 1, reason: '登出态原路径收尾,服务不留常驻');
      expect(msgD.stops, 0, reason: '消息服务从未启动,无需停');
      expect(msg.owner, SlotOwner.none);
    });
  });

  group('轮询 gate 锚(slotAlive 语义)', () {
    test('slotAlive = loggedIn ∧ owner≠none', () async {
      final d = RecordingMessageDelegate();
      final msg = MessageForeground.test(delegate: d);

      expect(msg.slotAlive, isFalse, reason: '未登录未占槽');
      await msg.sync(true);
      expect(msg.slotAlive, isTrue);
      await msg.sync(false);
      expect(msg.slotAlive, isFalse);
    });
  });
}
