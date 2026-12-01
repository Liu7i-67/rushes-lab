/// 上传入队主体(upload_sheet;选择器与面板见 upload_pick.dart):
/// - filename 净化/批量入队纯循环/汇总文案(可单测);
/// - enqueueLocalUpload:相册/文件两路汇合点(bytes 小包轨 / path 流式轨),
///   worker 内桥接上传会话三元组给队列(feat/ios-bg-upload F5);`enrolled:`
///   入伍直入队轨(2026-12-01 ios-bg-enqueue A10/F4):分片已在入伍期全部
///   入系统后台会话,worker 免 create/sign/PUT,只收割 etag → complete;
/// - 跳过明细收集与汇总 toast。
/// 空态引导/跳过清单已拆到 upload_guide.dart,进度胶囊拆到
/// upload_progress_pill.dart;此处 export 保持既有公开 API 不变。
library;

import 'dart:async' show unawaited;
import 'dart:io';

import 'package:flutter/material.dart';

import '../../core/api/assets_upload_api.dart' show AssetsUploadApi;
import '../../core/api/content_types.dart';
import '../../core/api/ms_api.dart' show MsApi;
import '../../core/refresh_bus.dart';
import '../../core/session.dart';
import '../../core/transfers/part_put_channel.dart' show createPartPutChannel;
import '../../core/transfers/transfer_queue.dart';
import '../../core/transfers/transfer_task.dart';
import '../../core/transfers/upload_enroller.dart' show EnrollResult;
import '../../services/app_log.dart';
import '../../services/livp.dart';
import '../../widgets/toast.dart';
import '../shell/home_shell.dart' show HomeShell;
import '../transfers/transfers_page.dart' show TransfersPage;
import 'upload_guide.dart';

export 'upload_guide.dart'
    show UploadEmptyGuide, UploadSkip, showUploadSkipsSheet;
export 'upload_progress_pill.dart' show UploadMiniBar, UploadProgressPill;

/// 上传成功后的数据新鲜度:失效宫格 scope + folders(子树计数)。
void notifyUploadSuccess(String folderId) {
  RefreshBus.I.invalidate('assets:$folderId');
  RefreshBus.I.invalidate('folders');
}

/// UploadMiniBar 点击 → 传输视图。HomeShell 已挂 RefreshBus
/// `shell:tab:transfers` 监听:收到即切传输 tab,并把 shell 之上的推入页
/// (迷你条所在的宫格页)弹回。本函数按「shell 是否在树」分流:
/// - 在树 → 已接管为真·切 tab,仅广播不 push;
/// - 不在树(深链等非 shell 上下文)→ push 传输页全屏路由兜底。
void openTransfersView(BuildContext context) {
  RefreshBus.I.invalidate('shell:tab:transfers');
  if (HomeShell.isInTree) return;
  Navigator.of(context)
      .push(MaterialPageRoute<void>(builder: (_) => const TransfersPage()));
}

/// filename 净化:basename 后沿用 `LivpService.baseNameOf` 钉子(空标题兜底、
/// `/` `\` 分隔符净化,勿回退),扩展名保留;`.livp` 这类点文件按空基名走兜底。
String sanitizeUploadName(String raw, {String fallback = '文件'}) {
  final name = raw.trim().replaceAll('\\', '/').split('/').last.trim();
  final dot = name.lastIndexOf('.');
  final ext = dot > 0 ? name.substring(dot) : '';
  return '${LivpService.baseNameOf(name, fallback)}$ext';
}

/// 批量入队结果:(enqueued 入队数, skipped 跳过数)。
typedef EnqueueBatchResult = (int enqueued, int skipped);

/// 批量逐项入队(P1-1 钉子:单点失败不中断整批):对 [items] 逐个调用
/// 「打包+入队」惰性闭包,任一项抛错只计跳过并继续后续项。
Future<EnqueueBatchResult> enqueueBatch(
  Iterable<Future<void> Function()> items, {
  void Function(Object error)? onError,
}) async {
  var enqueued = 0;
  var skipped = 0;
  for (final item in items) {
    try {
      await item();
      enqueued += 1;
    } catch (e) {
      skipped += 1;
      onError?.call(e);
    }
  }
  return (enqueued, skipped);
}

/// 批量入队汇总文案:有跳过时「已入队 x 个,跳过 y 个」,否则仅报入队数。
String batchSummary(int enqueued, int skipped) =>
    skipped > 0 ? '已入队 $enqueued 个,跳过 $skipped 个' : '已入队 $enqueued 个';

/// 带名批量入队(语义与 [enqueueBatch] 完全一致,P1-1 单点失败不中断):
/// items=(文件名, 惰性闭包) 对,失败项经 [onError] 上报后记入跳过明细。
Future<(int enqueued, List<UploadSkip> skips)> enqueueBatchNamed(
  Iterable<(String filename, Future<void> Function() enqueue)> items, {
  void Function(String filename, Object error)? onError,
}) async {
  var enqueued = 0;
  final skips = <UploadSkip>[];
  for (final (filename, enqueue) in items) {
    try {
      await enqueue();
      enqueued += 1;
    } catch (e) {
      onError?.call(filename, e);
      skips.add(UploadSkip(filename: filename, reason: UploadSkip.reasonOf(e)));
    }
  }
  return (enqueued, skips);
}

/// 入队汇总 toast:无跳过=success 纯报数;有跳过=info 报双数 + 「查看」action
/// 打开跳过清单 sheet(文件名+原因)。
void showUploadBatchToast(
  BuildContext context, {
  required int enqueued,
  required List<UploadSkip> skips,
  String? where,
}) {
  if (skips.isEmpty) {
    toast(context, batchSummary(enqueued, 0), tone: ToastTone.success);
    return;
  }
  toast(
    context,
    batchSummary(enqueued, skips.length),
    tone: ToastTone.info,
    actionLabel: '查看',
    onAction: () => showUploadSkipsSheet(context, skips: skips, where: where),
  );
}

/// 上传 content_type:显式 override 优先,其次 .livp 固定 zip,再按扩展名推断。
/// override 来自相册名解析(真 MIME 优先于文件名猜测,如 iOS 兜底名无扩展名);
/// 空串/纯空白视同未传,避免把空值当显式类型发给后端。
String uploadContentTypeFor(String filename, {String? override}) {
  final explicit = (override ?? '').trim();
  if (explicit.isNotEmpty) return explicit;
  if (filename.toLowerCase().endsWith('.livp')) return 'application/zip';
  return contentTypeForFilename(filename);
}

/// 入队一个本地上传(相册/文件两路汇合点):bytes 走小包轨(livp),
/// path 走流式轨;成功后失效 assets/folders scope。返回任务 id。
///
/// feat/ios-bg-upload F5:worker 内把 create 成功后的会话三元组
/// (uploadId/bucket/key,经 AssetsUploadApi 的 onSessionCreated 回调)打包为
/// [TransferUploadSession] 转交 req.onSessionCreated——队列已在 enqueue 时把它
/// 包装为「写回 task 三字段+调度快照持久化+原回调」,故 req 需携带非空原回调
/// (此处留痕建会话,快照写回由队列包装层负责)。req 先构造后入队,worker
/// 运行期读到的必是包装层回调;取消/进度语义不变。
Future<String> enqueueLocalUpload({
  required String folderId,
  required String where,
  required String filename,
  String? path,
  List<int>? bytes,
  String? contentType,
  EnrollResult? enrolled, // A10/F4:iOS 入伍结果非空 → 走「收割+complete」直入队轨
  // P0-2:enrolled 轨免源(loader 轨 path/bytes 双空);P2-10:入伍真值
  int? totalBytes,
}) async {
  // P0-2:enrolled 轨免源——分片已在系统后台会话,worker 只收割+complete,
  // 断言放行 path/bytes 双空;totalBytes 由调用方透传(P2-10:入伍真值
  // EnrollResult.totalBytesReal;队列展示/进度分母即本值,进度按句柄收割推进)。
  assert(
    (path == null) != (bytes == null) || enrolled != null,
    'path / bytes 必须二选一(仅 enrolled 轨可双空)',
  );
  final api = session.api!;
  final type = uploadContentTypeFor(filename, override: contentType);
  final resolvedTotal =
      totalBytes ??
      bytes?.length ??
      (path != null ? await File(path).length() : 0);
  // req 声明为 late:worker 闭包内引用 req 自身字段(create 成功桥接用),
  // 运行期必已构造并入队(队列包装层已就位)——late 豁免定值赋值检查,且
  // worker 由 enqueue 启动,物理上不可能早于赋值执行。
  late final TransferRequest req;
  req = TransferRequest(
    kind: TransferKind.upload,
    filename: filename,
    where: where,
    totalBytes: resolvedTotal,
    // A5:对账按 folder 定位失效面(并行包加字段,构造传入)
    folderId: folderId,
    onSessionCreated: (s) => AppLog.info(
      'upload',
      enrolled != null
          ? '入伍会话桥接:$filename uploadId=${s.uploadId}'
          : '上传会话已建立:$filename uploadId=${s.uploadId}',
    ),
    worker: (onProgress, token) async {
      // ── 入伍直入队轨(A10/F4/G2):enrolled 非空时,分片已在入伍期全部
      // 入系统后台会话(不依赖 Dart 存活),worker 免 create/sign/PUT,只做
      // 「收割 etag → complete」。会话三元组起手即桥接:队列包装层写回 task
      // 三字段并入快照,语义对齐旧轨 create 成功桥接(F5)。
      if (enrolled != null) {
        req.onSessionCreated?.call(
          TransferUploadSession(
            uploadId: enrolled.uploadId,
            bucket: enrolled.bucket,
            key: enrolled.key,
          ),
        );
        // P2-6:队列 token → 入伍 token 取消桥接——原生分片挂在入伍期 sheet
        // 的 token 名下,队列 token 的 cancelForToken 对其恒 no-op;桥接后
        // 用户在队列里取消已入伍任务 → 原生在途分片真被取消(不再白占后台
        // 带宽,bg 通道凭 token→taskId 映射联动),下方清理处
        // cancelForToken(enrolled.cancelToken) 随之真实生效。
        unawaited(token.whenCancel.then((_) => enrolled.cancelToken.cancel()));
        // 同工厂取通道:iOS 命中 bg 通道进程级单例(与入伍期 enroller 同实例);
        // completeEnrolled/abortUpload 走 AssetsUploadApi(与 A5b 对账同入口)
        final channel = createPartPutChannel(presignedHttp: api.presignedHttp);
        final uploadApi = AssetsUploadApi(api);
        try {
          final parts = <Map<String, dynamic>>[];
          var done = 0;
          // 逐片收割:底层传输已并发在系统会话里,此处仅按序等终态拿 etag
          // (凭 PartHandle.result 直收,不经通道方法,免能力接口收窄);
          // 每完成一片推进字节进度(满片 +partSize,末片 clamp 收口)。
          for (final h in enrolled.handles) {
            if (token.isCancelled) {
              throw token.cancelError ?? StateError('用户取消');
            }
            final result = await h.result;
            parts.add({'PartNumber': h.partNumber, 'ETag': result.etag});
            done = (done + MsApi.partSize).clamp(0, resolvedTotal);
            onProgress(done);
          }
          await uploadApi.completeEnrolled(
            folderId: folderId,
            uploadId: enrolled.uploadId,
            bucket: enrolled.bucket,
            key: enrolled.key,
            parts: parts,
          );
          AppLog.info('upload', '✓ 已上传:$filename → $where');
          notifyUploadSuccess(folderId);
        } catch (e) {
          // 失败/取消:尽力 abort 服务端会话 + 联动取消在途原生分片 + 清
          // 会话临时目录(语义对齐旧轨 catch:abort 不挂 token,失败不阻塞)
          await uploadApi.abortUpload(
            enrolled.uploadId,
            enrolled.bucket,
            enrolled.key,
          );
          try {
            // P2-6:对入伍 token 发联动取消(队列 token 名下无原生分片)
            await channel.cancelForToken(enrolled.cancelToken);
          } catch (_) {}
          try {
            await channel.cleanupUpload(enrolled.uploadId);
          } catch (_) {}
          rethrow;
        }
        return;
      }
      // F5 桥接:闭包引用 req 自身字段(req 已构造完成、队列包装已就位)。
      // livp 小包轨(uploadBytes)与流式轨(uploadFile)同口径桥接。
      void bridgeSession(String uploadId, String bucket, String key) =>
          req.onSessionCreated?.call(
            TransferUploadSession(uploadId: uploadId, bucket: bucket, key: key),
          );
      if (bytes != null) {
        await api.assets.uploadBytes(
          folderId: folderId,
          filename: filename,
          bytes: bytes,
          contentType: type,
          cancelToken: token,
          onSessionCreated: bridgeSession,
          onPartsDone: (d, t) =>
              onProgress((bytes.length * d / t).round().clamp(0, bytes.length)),
        );
      } else {
        await api.assets.uploadFile(
          path: path!,
          folderId: folderId,
          filename: filename,
          contentType: type,
          cancelToken: token,
          onSessionCreated: bridgeSession,
          onProgress: (done, total) => onProgress(done),
        );
      }
      AppLog.info('upload', '✓ 已上传:$filename → $where');
      notifyUploadSuccess(folderId);
    },
  );
  final id = TransferQueue.I.enqueue(req);
  // P1-2c:入伍任务补记总片数(回前台对账齐判据 expectedParts??enrolledParts
  // 的客户端回退口径;A8 字段可变、已入快照序列化)
  if (enrolled != null) {
    TransferQueue.I.byId(id)?.enrolledParts = enrolled.totalParts;
  }
  return id;
}
