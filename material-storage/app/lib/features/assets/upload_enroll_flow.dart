/// iOS 入伍流程编排(A9/F4;docs/qdev/2026-12-01-ios-bg-enqueue.md):
/// 「选完文件 → 判定是否走过渡页 → 驱动入伍 → 交回结果」单点收口。
/// upload_pick 两入口(相册/文件)只经 [runEnrollIfIOS]/[finishEnrolled]
/// 对接,Android/桌面/小批量(D2)在此短路返回 null,调用方按旧流程处理
/// (D12,零变化)。
///
/// 与并行包契约:A3 的 [EnrollResult] 只带会话三元组+句柄、不回指源文件,
/// 故本流程在收口处把 outcome.enrolled 与「未失败候选」按序配对
/// (enrolled 与未失败候选同为 items 的保序子序列,下标一一对应),
/// 返回 `(EnrollItem, EnrollResult)` 对,调用方凭 item 回联入队参数。
library;

import 'dart:io' show Platform;

import 'package:flutter/material.dart';

import '../../core/api/assets_upload_api.dart' show AssetsUploadApi;
import '../../core/api/ms_api.dart' show MsApi;
import '../../core/session.dart';
import '../../core/transfers/part_put_channel.dart' show createPartPutChannel;
import '../../core/transfers/upload_enroller.dart'
    show EnrollBatchOutcome, EnrollItem, EnrollResult, UploadEnroller;
import '../../services/app_log.dart';
import '../../services/ios_bg_task.dart' show IosBgTask;
import '../../widgets/toast.dart';
import 'upload_sheet.dart'
    show
        UploadSkip,
        enqueueBatchNamed,
        enqueueLocalUpload,
        showUploadBatchToast;
import 'upload_enroll_sheet.dart';

/// iOS 入伍流程入口。
///
/// 返回 null=未走此流程(非 iOS / 小批量 D2 / 会话缺失),调用方按旧流程
/// 处理(D12);空列表=用户取消(D4:enroller 已尽力 abort 已建会话)或
/// 入伍零成功,均不产生入队;非空=(候选, 结果) 配对列表,调用方经
/// [finishEnrolled] 逐对转正式队列任务。
Future<List<(EnrollItem, EnrollResult)>?> runEnrollIfIOS(
  BuildContext context, {
  required String folderId,
  required String where,
  required List<EnrollItem> items,
}) async {
  // D12:Android 有前台服务,不显示过渡页(桌面/web 同旧流程,零变化)
  if (!Platform.isIOS) return null;
  // D2:小批量(文件数 ≤3 且总片数 ≤4)入伍 <2s,不值得打扰,直接旧流程
  if (UploadEnroller.isSmallBatch(items, MsApi.partSize)) return null;
  final api = session.api;
  // 防御:未登录/会话清理中无 API 可用,落旧流程逐项报错(口径与旧轨一致)
  if (api == null) return null;
  // AssetsUploadApi 为无状态薄封装(AssetsApi 同式内构),直接构造;
  // 与 A5b 对账器同入口(completeEnrolled/signPartsBatch/abortUpload)。
  final enroller = UploadEnroller(
    uploadApi: AssetsUploadApi(api),
    api: api,
    // 与正式传输同工厂:iOS 命中 bg 通道进程级单例;presignedHttp 供批量签
    channel: createPartPutChannel(presignedHttp: api.presignedHttp),
  );
  // 留底 outcome:取消/异常外的部分失败按「结果差集」配对回联
  EnrollBatchOutcome? outcome;
  final verdict = await showEnrollSheet(
    context,
    total: items.length,
    toast: (message) => toast(context, message),
    run: (onProgress, token) => withEnrollKeepalive(() async {
      final o = await enroller.enroll(
        items,
        cancelToken: token,
        onProgress: onProgress,
      );
      outcome = o;
      return o;
    }),
  );
  if (verdict == false) {
    if (!context.mounted) return const [];
    toast(context, '已取消上传'); // D4:会话已由 enroller 尽力 abort,零入队
    return const [];
  }
  final o = outcome;
  if (o == null) return const []; // 防御:无结果(异常已由过渡页提示)
  // 保序配对:enrolled 与未失败候选同为 items 的子序列,同序下标一一对应
  // (failures 元素为 (item, error) 位置记录,取 $1 回联候选)
  final failedItems = {for (final f in o.failures) f.$1};
  final okItems = [
    for (final it in items)
      if (!failedItems.contains(it)) it,
  ];
  return [
    for (var i = 0; i < o.enrolled.length; i++) (okItems[i], o.enrolled[i]),
  ];
}

/// P1-1/D3:入伍期后台续命包裹——begin 拿 taskId(null=无续命,照跑),run
/// future settle 后 finally 立即 end(D3a:入伍完成即释放,不在传输阶段持有
/// ——分片传输由系统 background URLSession 接管)。begin/end 失败在 IosBgTask
/// 内部降级 no-op,绝不阻断入伍主流程。提取成函数便于 begin/end 配对直测。
@visibleForTesting
Future<T> withEnrollKeepalive<T>(Future<T> Function() run) async {
  final taskId = await IosBgTask.begin();
  try {
    return await run();
  } finally {
    if (taskId != null) await IosBgTask.end(taskId);
  }
}

/// F4/A9:入伍分支收口(upload_pick 相册/文件两路共用)——成功配对逐个转
/// 正式队列任务(`enrolled:` 免 create/sign/PUT)+ leftover 走旧轨补跑,统一
/// 经 [enqueueBatchNamed] 计数记 skip(单点失败不中断,D6 口径);未入伍成功
/// 的候选(会话已被 enroller 尽力 abort,D4)不重走旧轨防二次上传,只记
/// skip。最后汇总 toast 同 D6(入队数 + 跳过清单「查看」)。
Future<void> finishEnrolled(
  BuildContext context,
  List<(EnrollItem, EnrollResult)> enrolled,
  List<EnrollItem> candidates,
  Iterable<(String, Future<void> Function())> leftovers,
  String where,
) async {
  if (enrolled.isEmpty) return; // 取消/零成功:提示已由 flow/sheet 给出
  final (enqueued, skips) = await enqueueBatchNamed([
    for (final (item, r) in enrolled)
      (
        item.filename,
        () => enqueueLocalUpload(
          folderId: item.folderId,
          where: where,
          filename: item.filename,
          // P0-2:loader 轨 path/bytes 双空,免源入队;totalBytes 透传估算
          //(loader 轨=fileSize 估,真值以分片和为准;队列展示/进度分母口径)
          path: item.path,
          bytes: item.bytes,
          totalBytes: item.totalBytes,
          contentType: item.contentType,
          enrolled: r,
        ),
      ),
    ...leftovers,
  ], onError: (f, e) => AppLog.error('upload', '单项入队失败,已跳过:$f', e));
  final okItems = {for (final (item, _) in enrolled) item};
  for (final item in candidates) {
    if (!okItems.contains(item)) {
      skips.add(UploadSkip(filename: item.filename, reason: '准备上传失败,已跳过'));
    }
  }
  if (context.mounted) {
    showUploadBatchToast(
      context,
      enqueued: enqueued,
      skips: skips,
      where: where.split('/').last,
    );
  }
}
