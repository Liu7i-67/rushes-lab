/// TransferQueue 回前台对账终态守卫单测(feat/ios-bg-enqueue A5/A-T12):
/// resume 对账把 running 上传置 done(服务端已 completed,不再补 complete)
/// 之后,worker 的迟到异常必须被 isTerminal 守卫拦下,不翻回 failed。
/// 夹具:真实 TransferQueue(自建实例,无 store)+ 真实 UploadReconciler,
/// status 查询由 HttpClientAdapter 替身应答(无真实 socket);生命周期经
/// 合法迁移链驱动(upload_permission_test 同款,AppLifecycleListener debug
/// 断言要求 resumed→inactive→hidden→paused→hidden→inactive→resumed),
/// 对账去抖注入 Duration.zero(D8 注入口),全链 pump 假时钟推进。
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/assets_upload_api.dart';
import 'package:ms_app/core/api/ms_api.dart';
import 'package:ms_app/core/transfers/transfer_queue.dart';
import 'package:ms_app/core/transfers/transfer_task.dart';
import 'package:ms_app/core/transfers/upload_reconcile.dart';

/// §5.3 status 替身:u-1 恒 completed(回前台时后端已入库)。
class _StatusAdapter implements HttpClientAdapter {
  var statusCalls = 0;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    final path = options.uri.path;
    if (options.method == 'GET' && path.endsWith('/status')) {
      statusCalls++;
      return ResponseBody.fromString(
        jsonEncode({
          'state': 'completed',
          'asset': {
            'id': 'asset-1',
            'folder_id': 'f1',
            'filename': 'v.mp4',
            'size_bytes': 100,
            'created_at': '2026-12-01T10:00:00Z',
          },
        }),
        200,
        headers: {
          Headers.contentTypeHeader: [Headers.jsonContentType],
        },
      );
    }
    return ResponseBody.fromString(
      jsonEncode({'detail': 'unexpected $path'}),
      404,
    );
  }

  @override
  void close({bool force = false}) {}
}

/// 沿合法迁移链走到 resumed(保证观察者收到一次 resumed 分发:初始态无论
/// resumed/null,尾巴必有一次 didChangeAppLifecycleState(resumed))。
void cycleToResumed(WidgetsBinding b) {
  if (b.lifecycleState == null ||
      b.lifecycleState == AppLifecycleState.resumed) {
    b.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
  }
  if (b.lifecycleState == AppLifecycleState.inactive) {
    b.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
  }
  b.handleAppLifecycleStateChanged(AppLifecycleState.paused);
  b.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
  b.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
  b.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
}

void main() {
  testWidgets('A-T12: resume 对账置 done 后 worker 迟到抛错,isTerminal 守卫'
      '不翻回 failed', (tester) async {
    final fixedNow = DateTime(2026, 12, 1, 10, 0);
    final adapter = _StatusAdapter();
    final msApi = MsApi(baseUrl: 'http://mock.local');
    msApi.http.httpClientAdapter = adapter;
    final q = TransferQueue(now: () => fixedNow);

    // worker:报进度后挂起;对账置 done 后才放行并抛迟到异常
    final gate = Completer<void>();
    final r = TransferRequest(
      kind: TransferKind.upload,
      filename: 'v.mp4',
      where: '项目A/夹B',
      totalBytes: 100,
      folderId: 'f1',
      onSessionCreated: (_) {},
      worker: (p, token) async {
        p(30);
        await gate.future;
        throw StateError('挂起期间注册的迟到异常');
      },
    );
    final id = q.enqueue(r);
    // F5 桥接:模拟 worker 内 create 成功,会话三元组写回 running 任务
    r.onSessionCreated!(
      const TransferUploadSession(
        uploadId: 'u-1',
        bucket: 'ms-bucket',
        key: 'k',
      ),
    );
    expect(q.byId(id)!.status, TransferStatus.running);
    expect(q.byId(id)!.uploadId, 'u-1');

    final doneFolders = <String>[]; // F3:对账 done 失效素材宫格
    q.setReconciler(
      UploadReconciler(
        uploadApi: AssetsUploadApi(msApi),
        folderIdOf: (t) => 'f1',
        debounce: Duration.zero,
      ),
    );
    q.onReconciledDone = doneFolders.add;
    await tester.pumpWidget(const MaterialApp(home: SizedBox.shrink()));
    q.attachLifecycle();
    cycleToResumed(tester.binding);

    // D8 去抖 Duration.zero:泵正时长推进假时钟触发去抖 Timer(无时长 pump
    // 不走钟,Timer 不 fire),再泵一拍放行对账异步链(status await →
    // MarkDone → apply → settle)
    await tester.pump(const Duration(milliseconds: 10));
    await tester.pump(const Duration(milliseconds: 10));
    expect(q.byId(id)!.status, TransferStatus.done, reason: 'G4:回前台静默补完');
    expect(q.byId(id)!.doneBytes, 100, reason: '对账 done 回满字节(迷你条口径)');
    expect(q.byId(id)!.error, isNull);
    expect(doneFolders, ['f1']);
    expect(adapter.statusCalls, 1);

    // worker 迟到异常落地 → isTerminal 守卫:done 不翻回 failed
    gate.complete();
    await tester.pump(const Duration(milliseconds: 10));
    await tester.pump(const Duration(milliseconds: 10));
    expect(q.byId(id)!.status, TransferStatus.done, reason: 'A-T12 守卫钉子');
    expect(q.byId(id)!.error, isNull);
  });
}
