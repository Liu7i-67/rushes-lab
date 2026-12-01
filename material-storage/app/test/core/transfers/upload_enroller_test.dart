/// UploadEnroller 入伍编排器单测(feat/ios-bg-enqueue A3,§8.2 A-T1/A-T2/A-T3
/// + D2 + A-T14)。夹具:HttpClientAdapter 替身挡网(bg_upload_flow_test 同款)
/// + 记录型 fake 通道(PartPutChannel ∪ EnqueueOnlyCapable);bytes 轨免文件
/// IO,全链纯微任务零轮询。A-T14:判据 `!Platform.isIOS` 是 dart:io,
/// debugDefaultTargetPlatformOverride 管不到——宿主即 Android 同款码路径;
/// 过渡页观感(T4/T5)需真机。
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/assets_upload_api.dart';
import 'package:ms_app/core/api/ms_api.dart';
import 'package:ms_app/core/transfers/part_put_channel.dart';
import 'package:ms_app/core/transfers/upload_enroller.dart';
import 'package:ms_app/features/assets/upload_enroll_flow.dart';

/// 记录型替身:create(序号即 uploadId u1/u2/…,failCreateOn 指定第 N 次
/// 回 409)/ 批量签 / DELETE abort。
class _EnrollAdapter implements HttpClientAdapter {
  final creates = <Map<String, dynamic>>[];
  final batchSigns = <({String uploadId, int start, int count})>[];
  final aborts = <String>[];
  var createCalls = 0;
  int? failCreateOn;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    final path = options.uri.path;
    if (options.method == 'POST' && path == '/api/v1/assets/uploads') {
      final n = ++createCalls;
      if (failCreateOn == n) return _json({'detail': '同名文件'}, 409);
      creates.add((options.data as Map).cast<String, dynamic>());
      return _json({
        'upload_id': 'u$n',
        'bucket': 'ms-bucket',
        'key': 'p/f/$n',
      });
    }
    final batch = RegExp(r'^/api/v1/assets/uploads/([^/]+)/parts$')
        .firstMatch(path);
    if (options.method == 'GET' && batch != null) {
      final start = int.parse(options.uri.queryParameters['start']!);
      final count = int.parse(options.uri.queryParameters['count']!);
      batchSigns.add((uploadId: batch.group(1)!, start: start, count: count));
      return _json({
        'urls': [
          for (var i = 0; i < count; i++)
            {
              'part_number': start + i,
              'url': 'https://minio.test/${start + i}',
            },
        ],
        'expires_in': 21600,
      });
    }
    final abort = RegExp(r'^/api/v1/assets/uploads/[^/]+$').firstMatch(path);
    if (options.method == 'DELETE' && abort != null) {
      aborts.add(path.split('/').last);
      return _json({});
    }
    return _json({'detail': 'unexpected ${options.method} $path'}, 404);
  }

  @override
  void close({bool force = false}) {}
}

/// 记录型 fake 通道:enqueueOnly 先登记再入队即返回;gateNext 非空时挂起
/// 至放行(A-T2 取消窗口:此时 create 已登记、批量签已过,取消晚于会话
/// 登记——登记先行亦是确定性观察锚)。
class _FakeEnrollChannel implements PartPutChannel, EnqueueOnlyCapable {
  @override
  bool get batchCapable => true;

  final enqueued = <PartPutRequest>[];
  final cancelTokens = <CancelToken>[];
  final cleanups = <String>[];
  Completer<void>? gateNext;

  @override
  Future<void> ensureInit() async {}

  @override
  Future<PartHandle> enqueueOnly(PartPutRequest req) async {
    enqueued.add(req);
    final gate = gateNext;
    if (gate != null) {
      gateNext = null;
      await gate.future;
    }
    return PartHandle(
      taskId: 'bg-${req.uploadId}-${req.partNumber}',
      result: Future<PartPutResult>.value(
        PartPutResult('"E${req.partNumber}"'),
      ),
      partNumber: req.partNumber,
      url: req.url,
    );
  }

  @override
  Future<PartPutResult> put(PartPutRequest req) async =>
      (await enqueueOnly(req)).result;

  @override
  Future<PartPutResult> resultOf(PartHandle handle) => handle.result;

  @override
  Future<void> cancelForToken(CancelToken token) async {
    cancelTokens.add(token);
  }

  @override
  Future<void> cleanupUpload(String uploadId) async {
    cleanups.add(uploadId);
  }
}

ResponseBody _json(Object? payload, [int status = 200]) =>
    ResponseBody.fromString(
      jsonEncode(payload),
      status,
      headers: {
        Headers.contentTypeHeader: [Headers.jsonContentType],
      },
    );

void main() {
  /// 等 fake 录到目标状态(有界真轮询,retry_test 口径):链路含 dio 拦截
  /// 链与零时长 yield,纯微任务排空不保证到位。
  Future<void> waitUntil(bool Function() cond) async {
    for (var i = 0; i < 500 && !cond(); i++) {
      await Future<void>.delayed(const Duration(milliseconds: 2));
    }
    if (!cond()) fail('条件等待超时');
  }

  EnrollItem item(String name, {int totalBytes = 1, List<int>? bytes}) =>
      EnrollItem(
        filename: name,
        folderId: 'f1',
        where: '项目A/夹B',
        contentType: 'application/octet-stream',
        totalBytes: totalBytes,
        bytes: bytes,
      );

  (UploadEnroller, _EnrollAdapter, _FakeEnrollChannel) makeEnroller() {
    final adapter = _EnrollAdapter();
    final msApi = MsApi(baseUrl: 'http://mock.local');
    msApi.http.httpClientAdapter = adapter;
    final ch = _FakeEnrollChannel();
    return (
      UploadEnroller(
        uploadApi: AssetsUploadApi(msApi),
        api: msApi,
        channel: ch,
      ),
      adapter,
      ch,
    );
  }

  test('A-T1: 入伍 3 文件各 2 片:create×3/批量签×3(count=2)/enqueue×6/'
      '进度 1/3→2/3→3/3', () async {
    final (enroller, adapter, ch) = makeEnroller();
    const ps = MsApi.partSize; // 编排器固定用全局 16MB 片径
    final progress = <(int, int, String)>[];
    final outcome = await enroller.enroll([
      for (final n in ['a.jpg', 'b.jpg', 'c.jpg'])
        item(n, totalBytes: ps + 1, bytes: Uint8List(ps + 1)),
    ], onProgress: (d, t, c) => progress.add((d, t, c)));
    expect(adapter.batchSigns.map((s) => (s.uploadId, s.start, s.count)), [
      ('u1', 1, 2),
      ('u2', 1, 2),
      ('u3', 1, 2),
    ], reason: '每文件一次批量签 start=1 count=2(§5.1)');
    expect(ch.enqueued, hasLength(6), reason: '全片 enqueueOnly,不等传输');
    expect(outcome.enrolled, hasLength(3));
    expect(outcome.enrolled.first.uploadId, 'u1');
    expect(outcome.enrolled.first.handles, hasLength(2), reason: '句柄供对账收割');
    expect(progress.map((p) => p.$1), [1, 2, 3], reason: 'D9:文件数 1/3→3/3');
  });

  test('A-T2: 入伍中途取消:已 create 会话全部 abort,不再继续 create', () async {
    final (enroller, adapter, ch) = makeEnroller();
    final token = CancelToken();
    final gate = Completer<void>();
    ch.gateNext = gate; // 文件 1 首片入队挂起:取消窗口(create 已登记)
    final fut = enroller.enroll(
      List.generate(5, (i) => item('f$i.jpg', bytes: [i])),
      cancelToken: token,
    );
    await waitUntil(() => ch.enqueued.isNotEmpty); // 链路确定性停在 gate
    token.cancel('用户取消');
    gate.complete();
    await expectLater(fut, throwsA(isA<DioException>()), reason: '取消收场');
    expect(adapter.createCalls, 1, reason: '未 create 的文件跳过(D4)');
    expect(adapter.aborts, ['u1'], reason: '已 create 的会话全部 abort');
    expect(ch.cancelTokens, [token], reason: '已入队原生分片联动取消');
    expect(ch.cleanups, ['u1'], reason: '会话临时分片目录清理');
    expect(ch.enqueued, hasLength(1), reason: '文件 1 入队,文件 2+ 不入');
  });

  test('A-T3: 单文件 create 失败:记入 failures 继续下一个,进度不停滞', () async {
    final (enroller, adapter, ch) = makeEnroller();
    adapter.failCreateOn = 2; // 第 2 个文件 create 409
    final progress = <(int, int, String)>[];
    final outcome = await enroller.enroll([
      item('a.jpg', bytes: [1]),
      item('b.jpg', bytes: [2]),
      item('c.jpg', bytes: [3]),
    ], onProgress: (d, t, c) => progress.add((d, t, c)));
    expect(outcome.enrolled.map((r) => r.uploadId), ['u1', 'u3']);
    expect(outcome.failures, hasLength(1), reason: 'P1-1:失败汇总(skipped)');
    expect(outcome.failures.single.$1.filename, 'b.jpg');
    expect((outcome.failures.single.$2 as ApiException).status, 409);
    expect(progress.map((p) => p.$1), [
      1,
      2,
      3,
    ], reason: '失败文件也计入 done,进度不停滞(D9)');
  });

  test('D2 isSmallBatch(≤3 文件且 ≤4 片):3 片=true;凑满 4=true;5 片/4 文件=false', () {
    const ps = 10;
    EnrollItem bytes(int n) => item('f', totalBytes: n);
    bool small(List<EnrollItem> it) => UploadEnroller.isSmallBatch(it, ps);
    expect(small([bytes(ps), bytes(ps), bytes(ps)]), isTrue);
    expect(
      small([bytes(0), bytes(ps), bytes(ps + 1)]),
      isTrue,
      reason: '0 字节也算 1 片:1+1+2=4',
    );
    expect(
      small([bytes(ps + 1), bytes(ps + 1), bytes(ps - 1)]),
      isFalse,
      reason: '2+2+1=5 片 > 4',
    );
    expect(
      small([bytes(1), bytes(1), bytes(1), bytes(1)]),
      isFalse,
      reason: '文件数 > 3',
    );
  });

  testWidgets('A-T14: 非 iOS(宿主=Android 同分支)不走过渡页:大批量 '
      'runEnrollIfIOS 短路 null', (tester) async {
    await tester.pumpWidget(const MaterialApp(home: SizedBox.shrink()));
    final big = List.generate(4, (_) => item('f.jpg', totalBytes: 1 << 25));
    final r = await runEnrollIfIOS(
      tester.element(find.byType(MaterialApp)),
      folderId: 'f1',
      where: '项目A/夹B',
      items: big,
    );
    expect(r, isNull, reason: '!Platform.isIOS → null:调用方按旧流程入队');
  });

  test('P1-3: bytesLoader 惰性物化:单文件物化一次,size_bytes 与切片按实际长度', () async {
    final (enroller, adapter, ch) = makeEnroller();
    var loads = 0;
    final actual = Uint8List.fromList([9, 8, 7]); // 实际 3 字节(估算 totalBytes=1)
    final outcome = await enroller.enroll([
      EnrollItem(
        filename: 'lazy.livp',
        folderId: 'f1',
        where: '项目A/夹B',
        contentType: 'application/zip',
        totalBytes: 1, // 展示估算,非精确契约(pick 侧取 fileSize 估)
        bytesLoader: () async {
          loads++;
          return actual;
        },
      ),
    ]);
    expect(loads, 1, reason: '单文件物化一次,用完即释(同时至多驻留一个)');
    expect(
      adapter.creates.single['size_bytes'],
      3,
      reason: '物化先于 create:size_bytes=实际长度(全链一致)',
    );
    expect(ch.enqueued.single.chunk, [9, 8, 7], reason: '切片按实际字节');
    expect(outcome.enrolled.single.totalParts, 1);
  });

  test('P1-3: loader 物化抛错(iCloud 未下载)→ 单文件 failures 不中断整批,'
      '且发生在 create 前:无会话、无 abort', () async {
    final (enroller, adapter, ch) = makeEnroller();
    final progress = <(int, int, String)>[];
    final outcome = await enroller.enroll([
      EnrollItem(
        filename: 'lazy.livp',
        folderId: 'f1',
        where: '项目A/夹B',
        contentType: 'application/zip',
        totalBytes: 10,
        bytesLoader: () async => throw StateError('iCloud 未下载'),
      ),
      item('ok.jpg', bytes: [1]),
    ], onProgress: (d, t, c) => progress.add((d, t, c)));
    expect(outcome.enrolled.map((r) => r.uploadId), [
      'u1',
    ], reason: 'loader 项未 create,ok 项为 u1');
    expect(outcome.failures, hasLength(1));
    expect(outcome.failures.single.$1.filename, 'lazy.livp');
    expect(adapter.creates, hasLength(1));
    expect(adapter.aborts, isEmpty, reason: '物化失败早于 create,无会话可 abort');
    expect(progress.map((p) => p.$1), [1, 2], reason: '失败文件也计入 done(D9)');
  });

  test('P1-3: bytes 与 bytesLoader 互斥(构造断言)', () {
    expect(
      () => EnrollItem(
        filename: 'x.livp',
        folderId: 'f1',
        where: '项目A/夹B',
        contentType: 'application/zip',
        totalBytes: 1,
        bytes: [1],
        bytesLoader: () async => Uint8List(0),
      ),
      throwsA(isA<AssertionError>()),
    );
  });

  test('P2-6/P2-10: EnrollResult 透传入伍 cancelToken 与 totalBytesReal '
      '(loader 轨=物化真值非估算)', () async {
    final (enroller, adapter, ch) = makeEnroller();
    final token = CancelToken();
    const ps = MsApi.partSize;
    final outcome = await enroller.enroll([
      item('a.jpg', totalBytes: ps + 1, bytes: Uint8List(ps + 1)),
      EnrollItem(
        filename: 'lazy.livp',
        folderId: 'f1',
        where: '项目A/夹B',
        contentType: 'application/zip',
        totalBytes: 100, // 估算声明(仅展示口径)
        bytesLoader: () async => Uint8List.fromList([1, 2, 3, 4, 5, 6, 7]),
      ),
    ], cancelToken: token);
    expect(
      outcome.enrolled.first.cancelToken,
      same(token),
      reason: 'P2-6:入伍期 token 传出(队列侧取消桥接锚点)',
    );
    expect(
      outcome.enrolled.first.totalBytesReal,
      ps + 1,
      reason: 'P2-10:bytes 轨=bytes.length 真值',
    );
    expect(
      outcome.enrolled.last.totalBytesReal,
      7,
      reason: 'P2-10:loader 轨=物化后长度,非 item.totalBytes(100) 估算',
    );
  });
}
