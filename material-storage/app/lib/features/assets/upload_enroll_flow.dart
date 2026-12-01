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

/// P2-5:flow 持有的完整批次结果(含 failures)——pick 调用方在 runEnrollIfIOS
/// 返回后随即调 [finishEnrolled](同轴串行,库级单值足够);全失败兜底提示凭
/// failures 判定,避免「enrolled 空即静默 return」吞掉全军覆没场景。
EnrollBatchOutcome? _lastOutcome;

/// iOS 入伍流程入口。
///
/// 返回 null=未走此流程(非 iOS / 小批量 D2 / 会话缺失),调用方按旧流程
/// 处理(D12);空列表=用户取消(D4:enroller 已尽力 abort 已建会话)或
/// 入伍零成功(P2-5:全失败时 [finishEnrolled] 凭批次 failures 补 skips
/// toast),均不产生入队;非空=(候选, 结果) 配对列表,调用方经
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
  // 留底 outcome:取消/异常外的部分失败按「结果差集」配对回联;P2-5:先
  // 清零防串批(上一轮批次不外溢),enroll 正常返回再落 _lastOutcome 落库
  EnrollBatchOutcome? outcome;
  _lastOutcome = null;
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
  _lastOutcome = o; // P2-5:全失败兜底提示依据(enrolled 空时 finishEnrolled 读)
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
/// P2-5:全失败(enrolled 空 + failures 非空)不再静默——按 0 入队 + skips
/// 汇总 toast;用户取消(failures 空)维持现状(false 语义已 toast)。
Future<void> finishEnrolled(
  BuildContext context,
  List<(EnrollItem, EnrollResult)> enrolled,
  List<EnrollItem> candidates,
  Iterable<(String, Future<void> Function())> leftovers,
  String where, {
  EnrollBatchOutcome? outcome, // P2-5:批次注入(单测直喂;生产读 _lastOutcome)
}) async {
  final batch = outcome ?? _lastOutcome;
  if (enrolled.isEmpty) {
    // P2-5:iCloud 解析失败等全军覆没场景不得静默丢弃——failures 映射
    // UploadSkip 走汇总 toast(enqueued=0,「查看」可见明细);failures 空
    //= 用户取消/无结果:提示已由 flow/sheet 给出,维持零入队零提示。
    final failures = batch?.failures ?? const <(EnrollItem, Object)>[];
    if (failures.isEmpty || !context.mounted) return;
    showUploadBatchToast(
      context,
      enqueued: 0,
      skips: [
        for (final (item, e) in failures)
          UploadSkip(filename: item.filename, reason: UploadSkip.reasonOf(e)),
      ],
      where: where.split('/').last,
    );
    return;
  }
  final (enqueued, skips) = await enqueueBatchNamed([
    for (final (item, r) in enrolled)
      (
        item.filename,
        () => enqueueLocalUpload(
          folderId: item.folderId,
          where: where,
          filename: item.filename,
          // P0-2:loader 轨 path/bytes 双空,免源入队;P2-10:totalBytes 透传
          //入伍真值(r.totalBytesReal:path/bytes 轨=实际长度,loader 轨=物化
          //后长度;队列展示/进度分母口径,不再用 item.totalBytes 估算)
          path: item.path,
          bytes: item.bytes,
          totalBytes: r.totalBytesReal,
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
