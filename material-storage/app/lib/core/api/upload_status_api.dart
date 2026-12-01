/// upload_status_api.dart — 上传会话级端点客户端(A1b,feat/ios-bg-enqueue):
/// §5.3 status 对账三态(open/completed/gone)解析 + §5.1 单片/批量签名
/// (自 assets_upload_api.dart 挪入腾 A1 行数,§3.2「新增逻辑放 A1b」;
/// AssetsUploadApi 以 _signPart/signPartsBatch/uploadStatus 薄壳委托,
/// 调用方面不变)。静默(noErrorReport)+瞬态重试口径与上传四请求一致
/// (F1);A3 入伍编排 / A5b 回前台对账 / F2 complete 丢失对账共用。
library;

import 'package:dio/dio.dart';

import '../../models/models.dart';
import 'ms_api.dart';
import 'transient_retry.dart';

/// 分片签名 GET(sign → url),失败透传 [MsApi.err] 中文兜底。
/// 重试:retryMayHaveArrived=true——无状态 GET,任何连接类错误重试都安全。
/// [sleep] 注入同 AssetsUploadApi.sleep(单测零等待),缺省真实退避。
Future<String> signPart(
  MsApi api,
  String uploadId,
  int n,
  String bucket,
  String key,
  CancelToken? cancelToken, {
  Future<void> Function(Duration)? sleep,
}) async {
  final sign = await withTransientRetry(
    () => api.http.get(
      '/api/v1/assets/uploads/$uploadId/parts/$n',
      queryParameters: {'bucket': bucket, 'key': key},
      options: Options(extra: const {'noErrorReport': true}),
      cancelToken: cancelToken,
    ),
    retryMayHaveArrived: true,
    sleep: sleep ?? _defaultSleep,
    cancelToken: cancelToken,
  );
  if (sign.statusCode != 200) throw api.err(sign, '分片签名失败');
  return (sign.data as Map<String, dynamic>)['url'] as String;
}

/// 批量签名(§5.1,A1 AssetsUploadApi.signPartsBatch 实现):[start]..
/// [start]+[count]-1 片一次请求。urls 按 part_number 升序排列返回;
/// 非 200 → [MsApi.err]('批量签名失败'),长度≠count → StateError(调用方
/// 防线:入队数量必须与签名数量一致)。无状态 GET,重试口径同 [signPart];
/// 位置参数(A1 委托单行内联,守 A1 ≤500 行硬顶)。
Future<List<String>> signPartsUrls(
  MsApi api,
  String uploadId,
  String bucket,
  String key,
  int start,
  int count, [
  CancelToken? cancelToken,
  Future<void> Function(Duration)? sleep,
]) async {
  final r = await withTransientRetry(
    () => api.http.get(
      '/api/v1/assets/uploads/$uploadId/parts',
      queryParameters: {
        'bucket': bucket,
        'key': key,
        'start': start,
        'count': count,
      },
      options: Options(extra: const {'noErrorReport': true}),
      cancelToken: cancelToken,
    ),
    retryMayHaveArrived: true,
    sleep: sleep ?? _defaultSleep,
    cancelToken: cancelToken,
  );
  if (r.statusCode != 200) throw api.err(r, '批量签名失败');
  final list = (r.data as Map)['urls'] as List? ?? const [];
  final entries = list.cast<Map<String, dynamic>>().toList()
    ..sort(
      (a, b) => (a['part_number'] as num).compareTo(b['part_number'] as num),
    );
  final urls = [for (final e in entries) e['url'] as String];
  if (urls.length != count) {
    throw StateError('批量签名数量不符: ${urls.length} != $count');
  }
  return urls;
}

/// 会话三态(§5.3):open=分片仍在传;completed=已入库(asset 非空);
/// gone=会话不存在且无对应资产(过期 / 被 abort)。
enum UploadState { open, completed, gone }

/// 已上传分片(status parts[] 项;对账回填进度 / 判「齐/不齐」用)。
class UploadPartInfo {
  UploadPartInfo(this.partNumber, this.size, this.etag);

  final int partNumber;
  final int size;
  final String etag;
}

/// status 响应(§5.3):[asset] 仅 completed 非空;[parts] 仅 open 非空;
/// [expectedParts] 服务端按 create 登记的 size 回填 ceil(size/16MB),旧会话
/// 缺失为 null → 客户端退化为按本地已知总片数判「齐/不齐」。
class UploadStatus {
  UploadStatus({
    required this.state,
    this.asset,
    this.parts = const [],
    this.expectedParts,
  });

  final UploadState state;
  final Asset? asset;
  final List<UploadPartInfo> parts;
  final int? expectedParts;
}

/// GET /api/v1/assets/uploads/{upload_id}/status?bucket=&key=(§5.3)。
/// noErrorReport+retryMayHaveArrived=true(无状态 GET,重试安全,F1 同口径);
/// [sleep]/[cancelToken] 透传(A1 单测零等待注入点,同 AssetsUploadApi.sleep)。
Future<UploadStatus> fetchUploadStatus(
  MsApi api, {
  required String uploadId,
  required String bucket,
  required String key,
  CancelToken? cancelToken,
  Future<void> Function(Duration)? sleep,
}) async {
  final r = await withTransientRetry(
    () => api.http.get(
      '/api/v1/assets/uploads/$uploadId/status',
      queryParameters: {'bucket': bucket, 'key': key},
      options: Options(extra: const {'noErrorReport': true}),
      cancelToken: cancelToken,
    ),
    retryMayHaveArrived: true,
    sleep: sleep ?? _defaultSleep,
    cancelToken: cancelToken,
  );
  if (r.statusCode != 200) throw api.err(r, '查询上传状态失败');
  final d = r.data as Map;
  final a = d['asset'];
  return UploadStatus(
    state: UploadState.values.byName(d['state'] as String),
    asset: a == null ? null : Asset.fromJson(a as Map<String, dynamic>),
    parts: [
      for (final p in (d['parts'] as List? ?? const []))
        UploadPartInfo(
          (p['part_number'] as num).toInt(),
          (p['size'] as num).toInt(),
          p['etag'] as String,
        ),
    ],
    expectedParts: (d['expected_parts'] as num?)?.toInt(),
  );
}

Future<void> _defaultSleep(Duration d) => Future<void>.delayed(d);
