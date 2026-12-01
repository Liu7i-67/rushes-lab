/// P0-2 回归钉子(feat/ios-bg-enqueue):loader 轨 EnrollItem(path/bytes 双空,
/// 仅 bytesLoader)走 finishEnrolled 全链——enrolled 轨免源,不得踩
/// enqueueLocalUpload 的「path/bytes 二选一」断言(debug 炸/release File(null)
/// 崩 →「已入队 0 个跳过 N 个」+服务端孤儿 multipart),任务正常入队且
/// totalBytes==透传估算值(队列展示/进度分母口径,真值以分片和为准)。
/// 宿主:真 TransferQueue.I(单例,本文件独占 isolate)+ 注入 mock session.api;
/// EnrollResult 给一个永不完成的句柄 → worker 停在收割等待(零真实网络/零
/// 挂起定时器);toast 2.4s 计时器假时钟 pump 排空。
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/ms_api.dart';
import 'package:ms_app/core/session.dart';
import 'package:ms_app/core/transfers/part_put_channel.dart';
import 'package:ms_app/core/transfers/transfer_queue.dart';
import 'package:ms_app/core/transfers/transfer_task.dart';
import 'package:ms_app/core/transfers/upload_enroller.dart';
import 'package:ms_app/features/assets/upload_enroll_flow.dart';

void main() {
  testWidgets('P0-2: loader 轨 item 走 finishEnrolled 全链不抛,任务入队且 '
      'totalBytes==估算值', (tester) async {
    session.api = MsApi(
      baseUrl: 'http://mock.local',
    ); // 入队链路需非空 api(真队列;worker 不触网,见句柄注)
    final item = EnrollItem(
      filename: 'IMG_0001.livp',
      folderId: 'f1',
      where: '项目A/夹B',
      contentType: 'application/zip',
      totalBytes: 12345, // fileSize 估算口径(pick 侧透传)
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
      reason: '进度分母=透传估算值(P0-2:enrolled 轨免源,无 bytes/path 可推)',
    );
    expect(task.status, TransferStatus.running, reason: 'worker 停在收割等待');
    await tester.pump(const Duration(seconds: 3)); // toast 2.4s 自动销毁计时器
    await tester.pump(const Duration(milliseconds: 200)); // 退场动画排空
  });
}
