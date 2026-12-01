/// AssetsUploadApi 瞬态重试接入单测(iOS 后台上传回前台 connectionTimeout
/// 误判失败回归,2026-11-30;自 assets_upload_api_test 拆出,单文件 ≤500 行):
/// 失败注入走 dio 拦截器(连接未建立语义:请求根本不发出),重试次数只能在
/// 客户端数;HttpServer 侧计数=真正到达服务端的次数;退避 sleep 注入零等待。
/// 覆盖——
/// - create 首次 connectionTimeout → 重试成功,会话建立回调恰一次;
/// - sign 首次 connectionTimeout → 重试,分片照常完成;
/// - complete 首次 connectionTimeout → 重试 → 200 任务成功(bug 直接回归);
/// - complete connectionError 首发失败 → 重试成功(2026-12-01 §6 F2 语义变更:
///   后端 complete 幂等化,连接类改 retryMayHaveArrived=true);
/// - complete 穷尽失败 → 先查 §5.3 status 三态对账:completed 视为成功取
///   asset;status 查询自身失败 → UploadAmbiguousException 兜底(§4.1
///   不回退,降级为最后防线);
/// - create 409 同名 → 单次透传 ApiException,不重试。
/// 分片 PUT 由 fake 通道拦下,不触真实网络与平台通道。
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/assets_upload_api.dart';
import 'package:ms_app/core/api/ms_api.dart';
import 'package:ms_app/core/transfers/part_put_channel.dart';

/// 记录型 fake 通道(assets_upload_api_test 同款夹具,两文件各自持有;
/// 本文件只走 batch 窗口路径,batch 恒 true)。
class _FakeChannel implements PartPutChannel {
  @override
  bool get batchCapable => true;

  final puts = <PartPutRequest>[]; // 入队序(partNumber)
  final chunkLens = <int, int>{};
  final chunks = <int, List<int>>{};
  final etagOf = <int, String>{};
  final failOn = <int, Object>{};
  final gates = <int, Completer<void>>{};

  @override
  Future<void> ensureInit() async {}

  @override
  Future<PartPutResult> put(PartPutRequest req) async {
    puts.add(req);
    chunkLens[req.partNumber] = req.chunk.length;
    chunks[req.partNumber] = List<int>.from(req.chunk);
    final gate = gates[req.partNumber];
    if (gate != null) await gate.future;
    final err = failOn[req.partNumber];
    if (err != null) throw err;
    return PartPutResult(etagOf[req.partNumber] ?? '"E${req.partNumber}"');
  }

  final cancelTokenCalls = <CancelToken>[]; // P2-2:失败取消同窗兄弟分片记录
  final cleanups = <String>[]; // P2-3:catch 收尾清临时目录记录

  @override
  Future<void> cancelForToken(CancelToken token) async {
    cancelTokenCalls.add(token);
  }

  @override
  Future<void> cleanupUpload(String uploadId) async {
    cleanups.add(uploadId);
  }

  void releaseAll() {
    for (final g in gates.values) {
      if (!g.isCompleted) g.complete();
    }
  }
}

void main() {
  // ── 瞬态重试接入(iOS 挂起回前台 connectionTimeout 误判失败回归)─────────
  group('瞬态重试接入(create/sign/complete/abort)', () {
    late HttpServer server;
    late String base;
    late MsApi api;
    late AssetsUploadApi upload;
    late File tmpFile;
    InterceptorsWrapper? injector;

    var createCalls = 0; // 服务端实际收到的 create 次数
    var createStatus = 200;
    var completeCalls = 0;
    var abortCalls = 0;
    var statusCalls = 0; // §5.3 status 对账查询次数(F2)
    var statusMode = 'completed'; // 'completed' | 'error'(status 查询失败注入)
    final signs = <int>[]; // 服务端实际收到的 sign 片序
    final completeBodies = <Map<String, dynamic>>[];

    /// 客户端侧尝试计数(按步骤归类,含未发出的失败尝试)。
    final attempts = <String, int>{};

    /// 步骤 → 前 N 次尝试在发出前抛指定类型。
    final failFirst = <String, int>{};
    final failTypes = <String, DioExceptionType>{};

    setUpAll(() async {
      server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      base = 'http://127.0.0.1:${server.port}';
      server.listen((req) async {
        final path = req.uri.path;
        try {
          if (path == '/api/v1/assets/uploads' && req.method == 'POST') {
            createCalls++;
            await utf8.decoder.bind(req).join();
            if (createStatus != 200) {
              _json(req, {'detail': '该文件夹已存在同名文件'}, status: createStatus);
              return;
            }
            _json(req, {'upload_id': 'u1', 'key': 'p/f/obj', 'bucket': 'b'});
            return;
          }
          final sign = RegExp(r'^/api/v1/assets/uploads/u1/parts/(\d+)$')
              .firstMatch(path);
          if (sign != null && req.method == 'GET') {
            await utf8.decoder.bind(req).join();
            signs.add(int.parse(sign.group(1)!));
            _json(req, {
              'url': '$base/part/${sign.group(1)}',
              'expires_in': 7200,
            });
            return;
          }
          if (path == '/api/v1/assets/uploads/u1/complete') {
            completeCalls++;
            final body = jsonDecode(
              await utf8.decoder.bind(req).join(),
            ) as Map<String, dynamic>;
            completeBodies.add(body);
            _json(req, {
              'id': 'a1',
              'folder_id': 'f',
              'filename': 'obj.bin',
              'size_bytes': 1,
              'content_type': 'application/octet-stream',
              'created_at': '2026-11-30T10:00:00Z',
            });
            return;
          }
          // 2026-12-01 §6 F2 语义变更:complete 丢失后的 §5.3 三态对账查询
          if (path == '/api/v1/assets/uploads/u1/status' &&
              req.method == 'GET') {
            statusCalls++;
            if (statusMode == 'error') {
              _json(req, {'detail': '对账服务打嗝'}, status: 500);
              return;
            }
            _json(req, {
              'state': 'completed',
              'asset': {
                'id': 'a1',
                'folder_id': 'f',
                'filename': 'obj.bin',
                'size_bytes': 6,
                'content_type': 'application/octet-stream',
                'created_at': '2026-11-30T10:00:00Z',
              },
            });
            return;
          }
          if (path == '/api/v1/assets/uploads/u1' && req.method == 'DELETE') {
            abortCalls++;
            req.response.statusCode = 204;
            await req.response.close();
            return;
          }
          _json(req, {'detail': 'no route'}, status: 404);
        } catch (_) {
          try {
            req.response.statusCode = 500;
            await req.response.close();
          } catch (_) {}
        }
      });
      api = MsApi(baseUrl: base);
      upload = AssetsUploadApi(api);
    });

    tearDownAll(() async {
      await server.close();
    });

    setUp(() async {
      createCalls = 0;
      createStatus = 200;
      completeCalls = 0;
      abortCalls = 0;
      statusCalls = 0;
      statusMode = 'completed';
      signs.clear();
      completeBodies.clear();
      attempts.clear();
      failFirst.clear();
      failTypes.clear();
      upload.sleep = (_) async {}; // 退避注入零真实等待
      tmpFile = File(
        '${Directory.systemTemp.path}/retry_api_${DateTime.now().microsecondsSinceEpoch}.bin',
      );
      await tmpFile.writeAsBytes(
        List.generate(6, (i) => (i * 7) % 256),
        flush: true,
      );
      final ig = InterceptorsWrapper(
        onRequest: (o, h) {
          final kind = _kindOf(o);
          attempts[kind] = (attempts[kind] ?? 0) + 1;
          final n = failFirst[kind] ?? 0;
          if (attempts[kind]! <= n) {
            throw DioException(
              requestOptions: o,
              type: failTypes[kind] ?? DioExceptionType.connectionTimeout,
            );
          }
          h.next(o);
        },
      );
      injector = ig;
      api.http.interceptors.add(ig);
    });

    tearDown(() async {
      final ig = injector;
      if (ig != null) api.http.interceptors.remove(ig);
      injector = null;
      if (await tmpFile.exists()) await tmpFile.delete();
    });

    test('create 首次 connectionTimeout → 重试成功,会话建立回调恰一次', () async {
      failFirst['create'] = 1;
      failTypes['create'] = DioExceptionType.connectionTimeout;
      final sessions = <(String, String, String)>[];
      final asset = await upload.uploadFile(
        folderId: 'f',
        filename: 'obj.bin',
        path: tmpFile.path,
        partSize: 3, // 6 字节 → 2 片
        onSessionCreated: (id, b, k) => sessions.add((id, b, k)),
        channel: _FakeChannel(),
      );
      expect(attempts['create'], 2, reason: '首试失败 + 一次重试');
      expect(createCalls, 1, reason: '首试连接未建立,服务端只见一次');
      expect(sessions, [
        ('u1', 'b', 'p/f/obj'),
      ], reason: 'onSessionCreated 恰一次(重试成功后)');
      expect(asset.filename, 'obj.bin');
      expect(abortCalls, 0, reason: '任务成功不 abort');
    });

    test('sign 首次 connectionTimeout → 重试,分片照常完成', () async {
      failFirst['sign'] = 1;
      failTypes['sign'] = DioExceptionType.connectionTimeout;
      final ch = _FakeChannel();
      final asset = await upload.uploadFile(
        folderId: 'f',
        filename: 'obj.bin',
        path: tmpFile.path,
        partSize: 3, // 2 片:片1 首试失败→重试,片2 一次成功
        channel: ch,
      );
      expect(attempts['sign'], 3, reason: '片1 两次 + 片2 一次');
      expect(signs, [1, 2], reason: '重试后两片都签到,分片照常');
      expect(ch.puts.map((p) => p.partNumber).toList(), [1, 2]);
      expect(completeCalls, 1);
      expect(asset.filename, 'obj.bin');
    });

    test('complete 首次 connectionTimeout → 重试 → 200 任务成功(bug 直接回归)', () async {
      failFirst['complete'] = 1;
      failTypes['complete'] = DioExceptionType.connectionTimeout;
      final ch = _FakeChannel();
      final asset = await upload.uploadFile(
        folderId: 'f',
        filename: 'obj.bin',
        path: tmpFile.path,
        partSize: 3,
        channel: ch,
      );
      expect(attempts['complete'], 2, reason: 'complete 被调 2 次');
      expect(completeCalls, 1, reason: '首试连接未建立,服务端只见一次');
      expect(completeBodies, hasLength(1), reason: '不重复提交,单次 200');
      expect(asset.filename, 'obj.bin', reason: '最终 done,不再误判失败');
      expect(abortCalls, 0, reason: '成功路径不 abort');
      expect(ch.cleanups, isEmpty);
    });

    // 2026-12-01 §6 F2 语义变更:后端 complete 幂等化(§5.2),连接类改
    // retryMayHaveArrived=true——首发 connectionError → 重试成功。
    test('complete connectionError 首发失败 → 重试成功,不再判 Ambiguous', () async {
      failFirst['complete'] = 1;
      failTypes['complete'] = DioExceptionType.connectionError;
      final ch = _FakeChannel();
      final asset = await upload.uploadFile(
        folderId: 'f',
        filename: 'obj.bin',
        path: tmpFile.path,
        partSize: 3,
        channel: ch,
      );
      expect(attempts['complete'], 2, reason: '首试失败 + 一次重试(新口径)');
      expect(completeCalls, 1, reason: '首试连接未建立,服务端只见一次');
      expect(completeBodies, hasLength(1));
      expect(asset.filename, 'obj.bin');
      expect(statusCalls, 0, reason: '重试即成功,不触发对账查询');
      expect(abortCalls, 0);
      expect(ch.cleanups, isEmpty);
    });

    // 2026-12-01 §6 F2 语义变更:complete 全部尝试穷尽失败(响应丢失)→
    // 先查 §5.3 status 三态分派:completed → 视为成功取 asset,不再上抛
    // Ambiguous(A-T9)。
    test('complete 丢失→status completed:视为成功返回 asset', () async {
      failFirst['complete'] = 99; // 全部尝试都在客户端拦下(连接类)
      failTypes['complete'] = DioExceptionType.connectionError;
      final ch = _FakeChannel();
      final asset = await upload.uploadFile(
        folderId: 'f',
        filename: 'obj.bin',
        path: tmpFile.path,
        partSize: 3,
        channel: ch,
      );
      expect(attempts['complete'], 3, reason: '连接类穷尽重试(默认 3 次)');
      expect(completeCalls, 0, reason: '每次尝试均未达服务端');
      expect(statusCalls, 1, reason: '穷尽后对账一次');
      expect(asset.id, 'a1', reason: '取自 status.asset(服务端已入库)');
      expect(abortCalls, 0, reason: '成功路径不 abort');
      expect(ch.cleanups, isEmpty);
    });

    // 2026-12-01 §6 F2 语义变更:complete 丢失且 status 查询自身也失败 →
    // UploadAmbiguousException 兜底不变(§4.1 降级为最后防线,A-T10)。
    test('complete 丢失→status 查询也失败:抛 UploadAmbiguousException 兜底', () async {
      failFirst['complete'] = 99;
      failTypes['complete'] = DioExceptionType.connectionError;
      statusMode = 'error';
      final ch = _FakeChannel();
      final f = upload.uploadFile(
        folderId: 'f',
        filename: 'obj.bin',
        path: tmpFile.path,
        partSize: 3,
        channel: ch,
      );
      await expectLater(
        f,
        throwsA(isA<UploadAmbiguousException>()),
        reason: '兜底不变:对账不可得时仍判「可能已上传」',
      );
      expect(attempts['complete'], 3);
      expect(statusCalls, 1, reason: '5xx 是响应非异常,status 查询不重试');
      expect(abortCalls, 1, reason: '失败收尾尽力 abort');
      expect(ch.cleanups, ['u1']);
    });

    test('create 409 同名 → 单次透传 ApiException,不重试', () async {
      createStatus = 409;
      final f = upload.uploadFile(
        folderId: 'f',
        filename: 'obj.bin',
        path: tmpFile.path,
        partSize: 3,
        channel: _FakeChannel(),
      );
      await expectLater(
        f,
        throwsA(
          isA<ApiException>()
              .having((e) => e.status, 'status', 409)
              .having((e) => e.message, 'message', '该文件夹已存在同名文件'),
        ),
      );
      expect(attempts['create'], 1, reason: '状态码分支不重试,单次透传');
      expect(createCalls, 1);
      expect(abortCalls, 0, reason: 'create 失败在 try 之外,无半成品可 abort');
    });
  });
}

/// 拦截器侧请求归类(按步骤注入失败与计数):create/sign/complete/abort。
String _kindOf(RequestOptions o) {
  final p = o.uri.path;
  if (p.endsWith('/complete')) return 'complete';
  if (o.method == 'POST' && p == '/api/v1/assets/uploads') return 'create';
  if (o.method == 'GET' && p.contains('/parts/')) return 'sign';
  return o.method; // DELETE = abort
}

void _json(HttpRequest req, Object? data, {int status = 200}) {
  req.response.statusCode = status;
  req.response.headers.contentType = ContentType.json;
  req.response.write(jsonEncode(data));
  req.response.close().ignore();
}
