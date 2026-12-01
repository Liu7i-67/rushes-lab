/// AssetsApi — /api/v1/assets 族薄封装:列表 / 盲搜 / 下载 / 删除。
/// 上传三步编排(B3)拆至 assets_upload_api.dart(300 行硬顶拆分),
/// 本类同名委托透传,调用方面不变(uploadFile/uploadBytes/partRanges)。
library;

import 'dart:io';

import 'package:dio/dio.dart';

import '../../models/models.dart';
import 'assets_upload_api.dart';
import 'ms_api.dart';
import 'upload_status_api.dart';

export 'assets_upload_api.dart'
    show UploadAmbiguousException, completeResponseLost;

class AssetsApi {
  AssetsApi(this._api);

  final MsApi _api;

  late final _upload = AssetsUploadApi(_api);

  // ── 上传三步编排(B3)→ assets_upload_api.dart 同名委托(API 面不变)──

  /// livp 小包直传;签名/清理/complete 丢失语义见 [AssetsUploadApi.uploadBytes]。
  /// onSessionCreated(feat/ios-bg-upload 包 D 会话持久化桥):create 成功后
  /// 回调一次(uploadId/bucket/key 三元组)。
  Future<Asset> uploadBytes({
    required String folderId,
    required String filename,
    required List<int> bytes,
    String contentType = 'application/zip',
    CancelToken? cancelToken,
    void Function(int done, int total)? onPartsDone,
    void Function(String uploadId, String bucket, String key)? onSessionCreated,
  }) => _upload.uploadBytes(
    folderId: folderId,
    filename: filename,
    bytes: bytes,
    contentType: contentType,
    cancelToken: cancelToken,
    onPartsDone: onPartsDone,
    onSessionCreated: onSessionCreated,
  );

  /// 流式分片上传;[AssetsUploadApi.uploadFile]。
  Future<Asset> uploadFile({
    required String folderId,
    required String filename,
    required String path,
    String contentType = 'application/octet-stream',
    CancelToken? cancelToken,
    int partSize = MsApi.partSize,
    void Function(int done, int total)? onProgress,
    void Function(String uploadId, String bucket, String key)? onSessionCreated,
  }) => _upload.uploadFile(
    folderId: folderId,
    filename: filename,
    path: path,
    contentType: contentType,
    cancelToken: cancelToken,
    partSize: partSize,
    onProgress: onProgress,
    onSessionCreated: onSessionCreated,
  );

  /// 尽力 abort 悬挂 multipart(feat/ios-bg-upload 包 D 恢复中断接线:
  /// main.dart `setInterruptedAbort` → `api.assets.abortUpload`)。
  /// 语义见 [AssetsUploadApi.abortUpload]。
  Future<void> abortUpload(String uploadId, String bucket, String key) =>
      _upload.abortUpload(uploadId, bucket, key);

  /// 批量签名(feat/ios-bg-enqueue F1b,§5.1;A3 入伍编排走此入口):
  /// [start]..[start]+[count]-1 片一次签名,urls 按 part_number 升序。
  /// 语义见 [AssetsUploadApi.signPartsBatch]。
  Future<List<String>> signPartsBatch({
    required String uploadId,
    required String bucket,
    required String key,
    required int start,
    required int count,
    CancelToken? cancelToken,
  }) => _upload.signPartsBatch(
    uploadId: uploadId,
    bucket: bucket,
    key: key,
    start: start,
    count: count,
    cancelToken: cancelToken,
  );

  /// 会话状态查询(feat/ios-bg-enqueue §5.3 对账;A5b 回前台对账走此入口)。
  /// 三态语义见 [AssetsUploadApi.uploadStatus] / upload_status_api.dart。
  Future<UploadStatus> uploadStatus({
    required String uploadId,
    required String bucket,
    required String key,
  }) => _upload.uploadStatus(uploadId: uploadId, bucket: bucket, key: key);

  /// 完成已入伍会话(feat/ios-bg-enqueue F2;A3 入伍编排/A5 对账走此入口)。
  /// 幂等/响应丢失对账语义见 [AssetsUploadApi.completeEnrolled]。
  Future<Asset> completeEnrolled({
    required String folderId,
    required String uploadId,
    required String bucket,
    required String key,
    required List<Map<String, dynamic>> parts,
    CancelToken? cancelToken,
  }) => _upload.completeEnrolled(
    folderId: folderId,
    uploadId: uploadId,
    bucket: bucket,
    key: key,
    parts: parts,
    cancelToken: cancelToken,
  );

  /// 分片区间表(纯函数)→ [AssetsUploadApi.partRanges]。
  static List<(int, int, int)> partRanges(int size, int partSize) =>
      AssetsUploadApi.partRanges(size, partSize);

  /// 跨 folder 盲搜(B7 §8.8;GET /assets/search?q=;契约 assets.py 实码:
  /// q 必填 1~200 字,命中文件名/user_labels/notes;后端按 can_view 过滤,
  /// limit 缺省 50=web 同款截断口径)。空 q(去空白后)客户端直接回空,
  /// 不打注定 400 的请求。cancelToken:防抖换词时取消过期请求(§8.8)。
  Future<List<SearchResult>> search(
    String q, {
    int limit = 50,
    CancelToken? cancelToken,
  }) async {
    final query = q.trim();
    if (query.isEmpty) return const [];
    final r = await _api.http.get(
      '/api/v1/assets/search',
      queryParameters: {'q': query, 'limit': limit},
      cancelToken: cancelToken,
    );
    if (r.statusCode != 200) throw _api.err(r, '搜索失败');
    return ((r.data as List? ?? const []))
        .map((e) => SearchResult.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<AssetPage> list(
    String folderId, {
    int limit = 30,
    int offset = 0,
  }) async {
    final r = await _api.http.get(
      '/api/v1/assets',
      queryParameters: {
        'folder_id': folderId,
        'limit': limit,
        'offset': offset,
      },
    );
    if (r.statusCode != 200) throw _api.err(r, '文件列表加载失败');
    return AssetPage.fromJson(r.data as Map<String, dynamic>);
  }

  /// 缩略图 presigned URL(B2 宫格;thumb-variant 批加 size 维度 §3.2/§3.7):
  /// [size]='small' 时带 `?size=small`(后端优先签 small 对象,缺失回落 large,
  /// 响应新增 `variant` 字段标实际规格);'large'/其余值保持现行为不带参数
  /// (后端默认 large)。tags.thumbnail_key 不存在时端点 404 → ApiException(404),
  /// 调用方降级类型色块。响应手工 JSON 解析只取 url/expires_in,容忍未知字段
  /// (variant 等)不新增必填解析。后台缩略图请求一律打 noErrorReport(风暴修复
  /// D2):5xx/传输异常不进全局报错页,仅格内降级。
  Future<({String url, int expiresIn})> thumbnailUrl(
    String assetId, {
    required String size,
  }) async {
    final r = await _api.http.get(
      '/api/v1/assets/$assetId/thumbnail-url',
      queryParameters: size == 'small' ? const {'size': 'small'} : null,
      options: Options(extra: const {'noErrorReport': true}),
    );
    if (r.statusCode != 200) throw _api.err(r, '缩略图加载失败');
    final d = r.data as Map<String, dynamic>;
    return (
      url: d['url'] as String,
      expiresIn: (d['expires_in'] ?? 1800) as int,
    );
  }

  /// 批量缩略图 presigned URL(W3 #13-#16,宫格整页预热;thumb-variant 批加
  /// size 维度 §3.2/§3.7):[size]='small' 时 body 追加 `"size": "small"`;
  /// 不传/'large' 保持现行为(不带 size 字段,后端默认 large;旧后端对未知
  /// size 字段忽略,双向兼容)。后端按 asset_id 出 urls + missing(不存在或无
  /// thumbnail_key);响应顺序不保证,按 id 匹配;urls[] 每项新增 `variant`
  /// 字段按手工 JSON 解析容忍语义忽略。同打 noErrorReport(预热失败静默,
  /// 等单发兜底)。
  Future<
    ({Map<String, ({String url, int expiresIn})> byId, Set<String> missing})
  >
  thumbnailUrls(List<String> assetIds, {String? size}) async {
    final r = await _api.http.post(
      '/api/v1/assets/thumbnail-urls',
      data: {'asset_ids': assetIds, if (size == 'small') 'size': size},
      options: Options(extra: const {'noErrorReport': true}),
    );
    if (r.statusCode != 200) throw _api.err(r, '缩略图批量加载失败');
    final d = r.data as Map<String, dynamic>;
    final byId = <String, ({String url, int expiresIn})>{};
    for (final e in (d['urls'] as List? ?? const [])) {
      final m = e as Map<String, dynamic>;
      byId[m['asset_id'] as String] = (
        url: m['url'] as String,
        expiresIn: (m['expires_in'] ?? 1800) as int,
      );
    }
    final missing = {
      for (final e in (d['missing'] as List? ?? const [])) e as String,
    };
    return (byId: byId, missing: missing);
  }

  /// livp 实况短片 presigned URL:can_download enforce(403 无权),
  /// 无 live_video_key 404 → 调用方落回静态缩略图(web 同口径)。
  /// noErrorReport(风暴修复 D2):断网横切 livp 张不弹整页报错页。
  Future<({String url, int expiresIn})> livePreviewUrl(String assetId) async {
    final r = await _api.http.get(
      '/api/v1/assets/$assetId/live-preview-url',
      options: Options(extra: const {'noErrorReport': true}),
    );
    if (r.statusCode != 200) throw _api.err(r, '实况预览加载失败');
    final d = r.data as Map<String, dynamic>;
    return (
      url: d['url'] as String,
      expiresIn: (d['expires_in'] ?? 1800) as int,
    );
  }

  /// 下载 presigned URL;[variant]='unpacked' 请求 livp 解包档(条目恒
  /// {基名}.jpg + {基名}.mp4,web 端同款)。缺省不带 variant 键(行为不变)。
  /// 认知锚点:后端 `variant: Literal["original","unpacked"] = "original"`
  /// (assets.py,非 None 可选)——请求体带 `"variant": null` 必被 pydantic
  /// 判 422,故仅非空才向 body 添加该键,勿改成恒携带。
  Future<String> downloadLink(
    String assetId, {
    bool asAttachment = true,
    String? variant,
  }) async {
    final r = await _api.http.post(
      '/api/v1/assets/$assetId/download-link',
      data: {'as_attachment': asAttachment, 'variant': ?variant},
    );
    if (r.statusCode != 200) throw _api.err(r, '获取下载链接失败');
    return (r.data as Map<String, dynamic>)['url'] as String;
  }

  /// 下载到本地文件,返回文件;onProgress(0..1);cancelToken 取消=dio abort 即刻落终态。
  Future<File> downloadTo(
    String url,
    String savePath, {
    void Function(double)? onProgress,
    CancelToken? cancelToken,
  }) async {
    await _api.presignedHttp.download(
      url,
      savePath,
      onReceiveProgress: (c, t) {
        if (t > 0 && onProgress != null) onProgress(c / t);
      },
      cancelToken: cancelToken,
    );
    return File(savePath);
  }

  Future<void> delete(String assetId) async {
    final r = await _api.http.delete('/api/v1/assets/$assetId');
    // FastAPI DELETE 默认 204 No Content
    if (r.statusCode != 200 && r.statusCode != 204) throw _api.err(r, '删除失败');
  }

  // B5 操作端点(updateMeta/batchPrefix/batchMove/listTrash/restore)拆至 assets_ops_api.dart(MsApi.ops)。
}
