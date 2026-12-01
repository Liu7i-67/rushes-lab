/// AssetsUploadApi complete 幂等/丢失对账 + 四请求静默单测(feat/ios-bg-enqueue
/// A1,§8.2 A-T9/A-T10/A-T11):complete 响应丢失不再直接判死——F2 先查
/// §5.3 status 三态分派(completed→视为成功;open+attempt<3→重发;gone/
/// attempt 超限/status 自身失败→UploadAmbiguousException 兜底);四请求
/// (create/sign/complete/abort)+status 全带 noErrorReport,拦截器不触
/// 全局报错(G1/F1)。夹具:HttpClientAdapter 替身挡网(bg_upload_flow_test
/// 同款,无真实 socket),分片 PUT 由 fake 通道拦下,退避 sleep 注入零等待。
library;

import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/assets_upload_api.dart';
import 'package:ms_app/core/api/ms_api.dart';
import 'package:ms_app/core/transfers/part_put_channel.dart';
import 'package:ms_app/models/models.dart' show Asset;

class _IdemAdapter implements HttpClientAdapter {
  final calls = <({String method, String path, Object? noReport})>[];
  var createCalls = 0;
  var signCalls = 0;
  var completeCalls = 0;
  var statusCalls = 0;
  var abortCalls = 0;

  /// 非空时每次 complete/status 尝试都抛此类型异常(响应丢失/查询失败注入)。
  /// 必须在 fetch 内携带真实 [options] 构造 DioException:拦截器 onError 读
  /// 的是异常自带 requestOptions(extra/noErrorReport 在其上),裸造
  /// RequestOptions 会让 noErrorReport 判空失效(生产 dio 自带真实 options)。
  DioExceptionType? completeErrType;
  DioExceptionType? statusErrType;
  var signStatus = 200;

  /// status 响应三态注入(completed 带 asset;gone 无 asset)。
  var statusState = 'completed';

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    final path = options.uri.path;
    calls.add((
      method: options.method,
      path: path,
      noReport: options.extra['noErrorReport'],
    ));
    if (options.method == 'POST' && path == '/api/v1/assets/uploads') {
      createCalls++;
      return _json({'upload_id': 'u1', 'bucket': 'ms-bucket', 'key': 'p/obj'});
    }
    if (options.method == 'GET' &&
        RegExp(r'^/api/v1/assets/uploads/u1/parts/\d+$').hasMatch(path)) {
      signCalls++;
      if (signStatus != 200) return _json({'detail': '后端打嗝'}, signStatus);
      return _json({'url': 'https://minio.test/part-1', 'expires_in': 7200});
    }
    if (options.method == 'POST' &&
        path == '/api/v1/assets/uploads/u1/complete') {
      completeCalls++;
      final t = completeErrType;
      if (t != null) throw DioException(requestOptions: options, type: t);
      return _json(_asset);
    }
    if (options.method == 'GET' && path == '/api/v1/assets/uploads/u1/status') {
      statusCalls++;
      final t = statusErrType;
      if (t != null) throw DioException(requestOptions: options, type: t);
      return statusState == 'gone'
          ? _json({'state': 'gone'})
          : _json({'state': statusState, 'asset': _asset});
    }
    if (options.method == 'DELETE' && path == '/api/v1/assets/uploads/u1') {
      abortCalls++;
      return _json({});
    }
    return _json({'detail': 'unexpected ${options.method} $path'}, 404);
  }

  @override
  void close({bool force = false}) {}
}

const Map<String, dynamic> _asset = {
  'id': 'asset-1',
  'folder_id': 'f1',
  'filename': 'obj.bin',
  'size_bytes': 6,
  'content_type': 'application/octet-stream',
  'created_at': '2026-12-01T10:00:00Z',
};

/// 最小 fake 通道(batchCapable=false 走顺序路径,单分片)。
class _FakeChannel implements PartPutChannel {
  final cleanups = <String>[];

  @override
  bool get batchCapable => false;

  @override
  Future<void> ensureInit() async {}

  @override
  Future<PartPutResult> put(PartPutRequest req) async =>
      PartPutResult('"E${req.partNumber}"');

  @override
  Future<void> cancelForToken(CancelToken token) async {}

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
  late Directory tmpDir;
  late File tmpFile;
  late _IdemAdapter adapter;
  late MsApi msApi;
  late AssetsUploadApi upload;
  late _FakeChannel ch;
  final netErrors = <DioException>[]; // 全局报错页传输层钩子
  final apiErrors = <ApiException>[]; // 全局报错页 5xx 钩子

  setUp(() async {
    tmpDir = await Directory.systemTemp.createTemp('idem_api');
    tmpFile = File('${tmpDir.path}/obj.bin');
    await tmpFile.writeAsBytes([1, 2, 3, 4, 5, 6], flush: true);
    adapter = _IdemAdapter();
    netErrors.clear();
    apiErrors.clear();
    msApi = MsApi(
      baseUrl: 'http://mock.local',
      onApiError: apiErrors.add,
      onNetworkError: netErrors.add,
    );
    msApi.http.httpClientAdapter = adapter;
    upload = AssetsUploadApi(msApi);
    upload.sleep = (_) async {}; // 退避注入零等待(complete/status 重试共用)
    ch = _FakeChannel();
  });

  tearDown(() async {
    await tmpDir.delete(recursive: true);
  });

  Future<Asset> runUpload() => upload.uploadFile(
    folderId: 'f1',
    filename: 'obj.bin',
    path: tmpFile.path,
    partSize: 6, // 6 字节 → 单片
    channel: ch,
  );

  test('A-T9: complete 响应丢失→status completed:视为成功返回 asset,不抛 '
      'Ambiguous', () async {
    adapter.completeErrType = DioExceptionType.connectionError;
    final asset = await runUpload();
    expect(asset.id, 'asset-1', reason: '取自 status.asset(服务端已入库)');
    expect(adapter.completeCalls, 3, reason: '幂等化后连接类穷尽重试(默认 3 次)');
    expect(adapter.statusCalls, 1, reason: '丢失即对账一次');
    expect(adapter.abortCalls, 0, reason: '成功路径不 abort');
    expect(ch.cleanups, isEmpty);
  });

  test('A-T10: complete 响应丢失→status 查询也失败:抛 Ambiguous(兜底不变)', () async {
    adapter.completeErrType = DioExceptionType.connectionError;
    adapter.statusErrType = DioExceptionType.connectionTimeout;
    await expectLater(runUpload(), throwsA(isA<UploadAmbiguousException>()));
    expect(adapter.completeCalls, 3);
    expect(adapter.statusCalls, 3, reason: 'status 查询同口径瞬态重试至穷尽');
    expect(adapter.abortCalls, 1, reason: '失败收尾尽力 abort');
    expect(ch.cleanups, ['u1'], reason: '临时分片目录清理');
  });

  test('P2-8: complete 丢失→status gone:抛 ApiException(409,会话已失效) '
      '非 Ambiguous(gone=确定未入库,文案直显可手动重试)', () async {
    adapter.completeErrType = DioExceptionType.connectionError;
    adapter.statusState = 'gone';
    await expectLater(
      runUpload(),
      throwsA(
        isA<ApiException>()
            .having((e) => e.status, 'status', 409)
            .having((e) => e.message, 'message', '上传会话已失效,请重新上传'),
      ),
    );
    expect(adapter.statusCalls, 1, reason: '丢失即对账一次,gone 即判普通失败');
    expect(
      adapter.abortCalls,
      1,
      reason: '调用方 catch 照常 abort(对 gone 会话幂等 204,无害)',
    );
    expect(ch.cleanups, ['u1'], reason: '临时分片目录清理');
  });

  test('A-T11: 上传四请求+status 全带 noErrorReport:拦截器不触全局报错', () async {
    adapter.completeErrType = DioExceptionType.connectionError;
    await runUpload();
    expect(netErrors, isEmpty, reason: 'G1:传输层异常不再弹全局报错页');
    expect(apiErrors, isEmpty);
    final missing = adapter.calls
        .where((c) => c.noReport != true)
        .map((c) => '${c.method} ${c.path}')
        .toList();
    expect(missing, isEmpty, reason: '全部请求带 noErrorReport:F1');
  });

  test('A-T11: sign 5xx → 尽力 abort,静默上报不上抛全局报错页', () async {
    adapter.signStatus = 500;
    await expectLater(
      runUpload(),
      throwsA(
        isA<ApiException>()
            .having((e) => e.status, 'status', 500)
            .having((e) => e.message, 'message', '后端打嗝'),
      ),
    );
    expect(adapter.abortCalls, 1, reason: '失败收尾尽力 abort(四请求之一)');
    expect(adapter.completeCalls, 0);
    final missing = adapter.calls
        .where((c) => c.noReport != true)
        .map((c) => '${c.method} ${c.path}')
        .toList();
    expect(missing, isEmpty, reason: 'abort(DELETE) 同样带 noErrorReport:F1');
    expect(apiErrors, isEmpty, reason: '5xx+noErrorReport 不入全局报错页(D1)');
    expect(netErrors, isEmpty);
  });
}
