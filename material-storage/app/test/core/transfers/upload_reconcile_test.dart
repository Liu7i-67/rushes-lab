/// UploadReconciler 回前台上传对账单测(feat/ios-bg-enqueue A5b,§8.2
/// A-T5/A-T6/A-T7/A-T8 + D13)。夹具:HttpClientAdapter 替身挡 §5.3 status
/// 查询与 complete POST(bg_upload_flow_test 同款,无真实 socket),对账器
/// 真实装配(UploadReconciler + AssetsUploadApi + TransferTask 直构)。
/// 断言口径:处置动作(ReconcileAction sealed 族)逐字段钉死 + complete
/// 是否补发/补发 body(folder_id/parts 映射)。
///
/// 类型缝注记(并行包):A-T6 依赖 AssetsUploadApi.completeEnrolled(A1,
/// 未落地时该用例运行红属预期);UploadStatus/UploadState 由 A1b 解析,
/// 本文件只供 §5.3 原始 JSON。
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/assets_upload_api.dart';
import 'package:ms_app/core/api/ms_api.dart';
import 'package:ms_app/core/transfers/transfer_task.dart';
import 'package:ms_app/core/transfers/upload_reconcile.dart';

/// §5.3 status 响应替身:按 uploadId 提供原始 JSON(三态+parts+asset);
/// 记录 status 查询序与 complete POST body。
class _StatusAdapter implements HttpClientAdapter {
  final statusOf = <String, Object>{}; // uploadId → §5.3 JSON
  final statusCalls = <String>[]; // 查询序(对账范围断言用)
  final completes = <Map<String, dynamic>>[]; // complete POST body

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    final path = options.uri.path;
    final st = RegExp(r'^/api/v1/assets/uploads/([^/]+)/status$')
        .firstMatch(path);
    if (options.method == 'GET' && st != null) {
      final id = st.group(1)!;
      statusCalls.add(id);
      final v = statusOf[id];
      if (v == null) return _json({'detail': '上传会话不存在'}, 404);
      return _json(v);
    }
    if (options.method == 'POST' && path.endsWith('/complete')) {
      completes.add((options.data as Map).cast<String, dynamic>());
      return _json(_asset('asset-1', 'v.mp4'));
    }
    return _json({'detail': 'unexpected ${options.method} $path'}, 404);
  }

  @override
  void close({bool force = false}) {}
}

Map<String, dynamic> _asset(String id, String filename) => {
  'id': id,
  'folder_id': 'f1',
  'filename': filename,
  'size_bytes': 300,
  'content_type': 'video/mp4',
  'created_at': '2026-12-01T10:00:00Z',
};

Map<String, Object> part(int n, String etag) => {
  'part_number': n,
  'size': 100,
  'etag': etag,
};

ResponseBody _json(Object? payload, [int status = 200]) =>
    ResponseBody.fromString(
      jsonEncode(payload),
      status,
      headers: {
        Headers.contentTypeHeader: [Headers.jsonContentType],
      },
    );

void main() {
  final fixedNow = DateTime(2026, 12, 1, 10, 0);

  TransferTask task(
    String id, {
    String? uploadId,
    TransferKind kind = TransferKind.upload,
    TransferStatus status = TransferStatus.running,
  }) => TransferTask(
    id: id,
    kind: kind,
    filename: '$id.mp4',
    where: '项目A/夹B',
    totalBytes: 300,
    startedAt: fixedNow,
    status: status,
    uploadId: uploadId,
    uploadBucket: uploadId == null ? null : 'ms-bucket',
    uploadKey: uploadId == null ? null : 'p/f/$id',
  );

  (UploadReconciler, _StatusAdapter) makeReconciler() {
    final adapter = _StatusAdapter();
    final msApi = MsApi(baseUrl: 'http://mock.local');
    msApi.http.httpClientAdapter = adapter;
    return (
      UploadReconciler(
        uploadApi: AssetsUploadApi(msApi),
        folderIdOf: (t) => 'f1',
        debounce: Duration.zero,
      ),
      adapter,
    );
  }

  test('A-T5: 对账 completed → MarkDone,不再补 complete', () async {
    final (r, adapter) = makeReconciler();
    adapter.statusOf['u-done'] = {
      'state': 'completed',
      'asset': _asset('asset-1', 'v.mp4'),
    };
    final t = task('t1', uploadId: 'u-done');
    final actions = await r.reconcile([t]);
    expect(actions, hasLength(1));
    final a = actions.single as MarkDone;
    expect(a.taskId, 't1');
    expect(a.asset?.id, 'asset-1', reason: '回执=服务端既有入库资产');
    expect(adapter.completes, isEmpty, reason: '已入库,不再发 complete(省往返)');
    expect(adapter.statusCalls, ['u-done']);
  });

  test('A-T6: 对账 open+parts 齐 → RetryComplete,幂等重发 complete 一次', () async {
    final (r, adapter) = makeReconciler();
    adapter.statusOf['u-open'] = {
      'state': 'open',
      'parts': [part(1, '"e1"'), part(2, '"e2"')],
      'expected_parts': 2,
    };
    final t = task('t2', uploadId: 'u-open');
    final actions = await r.reconcile([t]);
    expect(actions, hasLength(1));
    final a = actions.single as RetryComplete;
    expect(a.taskId, 't2');
    expect(a.asset.id, 'asset-1');
    expect(adapter.completes, hasLength(1), reason: '恰好重发一次(幂等)');
    final body = adapter.completes.single;
    expect(body['upload_id'], 'u-open');
    expect(body['folder_id'], 'f1', reason: '§5.2 complete 必带 folder_id');
    expect(body['bucket'], 'ms-bucket');
    expect(body['parts'], [
      {'PartNumber': 1, 'ETag': '"e1"'},
      {'PartNumber': 2, 'ETag': '"e2"'},
    ], reason: 'status.parts 映射 complete 契约');
  });

  test('A-T7: 对账 open+parts 不齐 → KeepRunning,不补 complete', () async {
    final (r, adapter) = makeReconciler();
    adapter.statusOf['u-part'] = {
      'state': 'open',
      'parts': [part(1, '"e1"')],
      'expected_parts': 3,
    };
    final t = task('t3', uploadId: 'u-part');
    final actions = await r.reconcile([t]);
    expect(actions, hasLength(1));
    final a = actions.single as KeepRunning;
    expect(a.taskId, 't3');
    expect(a.doneParts, 1, reason: 'D9:进度按服务端已收分片回填');
    expect(a.totalParts, 3);
    expect(adapter.completes, isEmpty, reason: '不齐不补 complete');
  });

  test('A-T8: 对账 gone → MarkFailed「上传会话已失效」', () async {
    final (r, adapter) = makeReconciler();
    adapter.statusOf['u-gone'] = {'state': 'gone'};
    final t = task('t4', uploadId: 'u-gone');
    final actions = await r.reconcile([t]);
    expect(actions, hasLength(1));
    final a = actions.single as MarkFailed;
    expect(a.taskId, 't4');
    expect(a.message, contains('上传会话已失效'));
    expect(adapter.completes, isEmpty);
  });

  test('D13: 无 uploadId(仍在 create)跳过;下载任务/终态任务不进对账范围', () async {
    final (r, adapter) = makeReconciler();
    adapter.statusOf['u-x'] = {
      'state': 'open',
      'parts': [part(1, '"e1"')],
      'expected_parts': 1,
    };
    final actions = await r.reconcile([
      task('t-none'), // running 上传但无 uploadId → 跳过(让其自然重试)
      task('t-dl', uploadId: 'u-dl', kind: TransferKind.download), // 下载不对账
      task('t-done', uploadId: 'u-done', status: TransferStatus.done), // 终态不对账
      task('t-run', uploadId: 'u-x'), // 唯一候选
    ]);
    expect(actions, hasLength(1), reason: '只有 u-x 产出处置');
    expect(actions.single.taskId, 't-run');
    expect(adapter.statusCalls, ['u-x'], reason: '跳过的任务不发起 status 查询');
  });
}
