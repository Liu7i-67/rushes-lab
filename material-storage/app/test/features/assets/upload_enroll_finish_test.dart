/// P0-2 回归钉子(feat/ios-bg-enqueue):loader 轨 EnrollItem(path/bytes 双空,
/// 仅 bytesLoader)走 finishEnrolled 全链——enrolled 轨免源,不得踩
/// enqueueLocalUpload 的「path/bytes 二选一」断言(debug 炸/release File(null)
/// 崩 →「已入队 0 个跳过 N 个」+服务端孤儿 multipart),任务正常入队且
/// totalBytes==入伍真值(P2-10:EnrollResult.totalBytesReal 透传,队列展示/
/// 进度分母口径)。
/// P2-5:全失败(enrolled 空+failures 非空)→ 0 入队 + skips 汇总 toast,
/// 不再静默丢弃;用户取消(failures 空)维持零提示。
/// P2-6:enrolled worker 队列 token → 入伍 token 取消桥接——取消已入伍任务
/// 时入伍 token 联动取消(原生在途分片真被停),abort 照发。
/// 宿主:真 TransferQueue.I(单例,本文件独占 isolate)+ 注入 mock session.api;
/// EnrollResult 给一个永不完成的句柄 → worker 停在收割等待(零真实网络/零
/// 挂起定时器);toast 2.4s 计时器假时钟 pump 排空。
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/ms_api.dart';
import 'package:ms_app/core/session.dart';
import 'package:ms_app/core/transfers/part_put_channel.dart';
import 'package:ms_app/core/transfers/transfer_queue.dart';
import 'package:ms_app/core/transfers/transfer_task.dart';
import 'package:ms_app/core/transfers/upload_enroller.dart';
import 'package:ms_app/features/assets/upload_enroll_flow.dart';
import 'package:ms_app/features/assets/upload_sheet.dart'
    show enqueueLocalUpload;

/// abort 路径挡网适配器:DELETE 200 即回(无重试/零退避定时器),记录
/// abort 目标会话;其余 404。
class _QueueApiAdapter implements HttpClientAdapter {
  final deletes = <String>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    if (options.method == 'DELETE' &&
        options.uri.path.startsWith('/api/v1/assets/uploads/')) {
      deletes.add(options.uri.path.split('/').last);
    }
    return ResponseBody.fromString(
      '{"detail":"mock"}',
      200,
      headers: {
        Headers.contentTypeHeader: [Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

void main() {
  testWidgets('P0-2: loader 轨 item 走 finishEnrolled 全链不抛,任务入队且 '
      'totalBytes==透传真值(P2-10)', (tester) async {
    session.api = MsApi(
      baseUrl: 'http://mock.local',
    ); // 入队链路需非空 api(真队列;worker 不触网,见句柄注)
    final item = EnrollItem(
      filename: 'IMG_0001.livp',
      folderId: 'f1',
      where: '项目A/夹B',
      contentType: 'application/zip',
      totalBytes: 12345, // fileSize 估算口径(pick 侧透传,仅展示)
      bytesLoader: () async =>
          throw StateError('finishEnrolled 不得触达 loader(免源入队)'),
    );
    late BuildContext ctx;
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) {
            ctx = context;
            return const Scaffold(body: SizedBox.shrink());
          },
        ),
      ),
    );
    final before = TransferQueue.I.tasks.length;
    final pairs = <(EnrollItem, EnrollResult)>[
      (
        item,
        // 永不完成的句柄:worker 停在收割等待,不发起 complete 网络请求
        EnrollResult(
          uploadId: 'u1',
          bucket: 'ms-bucket',
          key: 'p/f/k1',
          totalParts: 2,
          cancelToken: CancelToken(),
          totalBytesReal: 12345, // P2-10:enroll 时已知真值
          handles: [
            PartHandle(
              taskId: 'bg-u1-1',
              result: Completer<PartPutResult>().future,
              partNumber: 1,
              url: '',
            ),
          ],
        ),
      ),
    ];
    await finishEnrolled(ctx, pairs, [item], const [], '项目A/夹B');
    await tester.pump(); // toast 挂载
    final tasks = TransferQueue.I.tasks;
    expect(tasks.length, before + 1, reason: 'loader 轨正常入队(不踩二选一断言)');
    final task = tasks.first; // 新任务插顶,单入队即本条
    expect(task.filename, 'IMG_0001.livp');
    expect(
      task.totalBytes,
      12345,
      reason: '进度分母=totalBytesReal 真值透传(P2-10,不再是估算)',
    );
    expect(task.status, TransferStatus.running, reason: 'worker 停在收割等待');
    await tester.pump(const Duration(seconds: 3)); // toast 2.4s 自动销毁计时器
    await tester.pump(const Duration(milliseconds: 200)); // 退场动画排空
  });

  testWidgets('P2-5: 全失败(enrolled 空+failures 非空)→ 0 入队 + skips 汇总 '
      'toast,不再静默丢弃;「查看」明细含 reasonOf 映射文案', (tester) async {
    session.api = MsApi(baseUrl: 'http://mock.local');
    final a = EnrollItem(
      filename: 'a.jpg',
      folderId: 'f1',
      where: '项目A/夹B',
      contentType: 'image/jpeg',
      totalBytes: 10,
    );
    final b = EnrollItem(
      filename: 'b.mov',
      folderId: 'f1',
      where: '项目A/夹B',
      contentType: 'video/quicktime',
      totalBytes: 20,
    );
    late BuildContext ctx;
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) {
            ctx = context;
            return const Scaffold(body: SizedBox.shrink());
          },
        ),
      ),
    );
    await finishEnrolled(
      ctx,
      const [],
      [a, b],
      const [],
      '项目A/夹B',
      outcome: EnrollBatchOutcome(
        enrolled: const [],
        failures: [
          (a, ApiException(409, '同名文件')),
          (b, StateError('iCloud 未下载')),
        ],
      ),
    );
    await tester.pump(); // toast 挂载
    expect(find.textContaining('已入队 0 个,跳过 2 个'), findsOneWidget);
    await tester.tap(find.text('查看'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(find.text('跳过的文件 · 夹B'), findsOneWidget);
    expect(find.text('a.jpg'), findsOneWidget);
    expect(
      find.text('同名文件'),
      findsOneWidget,
      reason: 'ApiException 透传 message',
    );
    expect(find.text('b.mov'), findsOneWidget);
    expect(
      find.text('无法读取该文件,已跳过'),
      findsOneWidget,
      reason: '非 ApiException 落 UploadSkip.reasonOf 兜底文案',
    );
    await tester.tap(find.text('知道了'));
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump(const Duration(seconds: 3)); // toast 计时器排空
    await tester.pump(const Duration(milliseconds: 200));
  });

  testWidgets('P2-5: 用户取消(enrolled 空+failures 空)维持现状:零 toast 零入队', (
    tester,
  ) async {
    session.api = MsApi(baseUrl: 'http://mock.local');
    final item = EnrollItem(
      filename: 'c.jpg',
      folderId: 'f1',
      where: '项目A/夹B',
      contentType: 'image/jpeg',
      totalBytes: 5,
    );
    late BuildContext ctx;
    await tester.pumpWidget(
      MaterialApp(
        home: Builder(
          builder: (context) {
            ctx = context;
            return const Scaffold(body: SizedBox.shrink());
          },
        ),
      ),
    );
    final before = TransferQueue.I.tasks.length;
    await finishEnrolled(ctx, const [], [item], const [], '项目A/夹B');
    await tester.pump();
    expect(TransferQueue.I.tasks.length, before, reason: '取消零入队');
    expect(find.textContaining('跳过'), findsNothing, reason: '取消已由 flow 提示,不重复');
    await tester.pump(const Duration(seconds: 3));
    await tester.pump(const Duration(milliseconds: 200));
  });

  testWidgets('P2-6: enrolled worker 队列取消桥接入伍 token:取消已入伍任务 → '
      '入伍 token 联动取消(原生分片真被停)+ abort 照发', (tester) async {
    final adapter = _QueueApiAdapter();
    session.api = MsApi(baseUrl: 'http://mock.local');
    session.api!.http.httpClientAdapter = adapter;
    final enrollToken = CancelToken();
    final handleGate = Completer<PartPutResult>();
    // 模拟 bg 通道取消联动:入伍 token 取消 → 在途分片以取消型异常收敛
    unawaited(
      enrollToken.whenCancel.then((_) {
        handleGate.completeError(
          DioException(
            requestOptions: RequestOptions(),
            type: DioExceptionType.cancel,
          ),
        );
      }),
    );
    await tester.pumpWidget(
      const MaterialApp(home: Scaffold(body: SizedBox.shrink())),
    );
    final id = await enqueueLocalUpload(
      folderId: 'f1',
      where: '项目A/夹B',
      filename: 'a.jpg',
      totalBytes: 99,
      enrolled: EnrollResult(
        uploadId: 'u1',
        bucket: 'ms-bucket',
        key: 'p/f/k1',
        totalParts: 1,
        cancelToken: enrollToken,
        totalBytesReal: 99,
        handles: [
          PartHandle(
            taskId: 'bg-u1-1',
            result: handleGate.future,
            partNumber: 1,
            url: '',
          ),
        ],
      ),
    );
    await tester.pump(); // worker 启动,停在收割等待
    final task = TransferQueue.I.byId(id)!;
    expect(task.status, TransferStatus.running);
    expect(enrollToken.isCancelled, isFalse, reason: '前置:入伍 token 未取消');
    await TransferQueue.I.cancel(id);
    await tester.pump();
    expect(task.status, TransferStatus.canceled);
    expect(
      enrollToken.isCancelled,
      isTrue,
      reason: 'P2-6 桥接:队列 token 取消 → 入伍 token 联动取消(原生分片名下真停)',
    );
    // 假时钟推进排空 worker 收尾链(abort 经挡网适配器即回,微任务+泵收敛;
    // 此处禁用真延时轮询——testWidgets 的 FakeAsync 里 Future.delayed 只随
    // pump(duration) 推进,真延时等待会死锁到用例超时)
    for (var i = 0; i < 30 && adapter.deletes.isEmpty; i++) {
      await tester.pump(const Duration(milliseconds: 10));
    }
    expect(
      adapter.deletes,
      ['u1'],
      reason:
          '取消清理:abort 照发(幂等无害);同 catch 内 cancelForToken('
          'enrolled.cancelToken) 走同一清理段',
    );
    await tester.pump(const Duration(seconds: 3)); // 持久化去抖等计时器排空
    await tester.pump(const Duration(milliseconds: 200));
  });
}
