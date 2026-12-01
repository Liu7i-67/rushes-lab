/// UploadReconciler — 回前台上传对账器(A5b;iOS 后台上传周期,方案
/// docs/qdev/2026-12-01-ios-bg-enqueue.md §3.3 数据流下半段,F3/G4/D7/D8/D13)。
/// 三态:completed→done(A-T5);open∧齐→补 complete 幂等=done(A-T6);
/// open∧不齐→running 分片回填(A-T7/D9);gone→failed(A-T8);抛错交既有
/// 重试;不做 resume cancel(F3 红线)。D7:只查+补 complete 不改 task;
/// D13:无 uploadId 跳过。A5 行数解法:[ReconcileLifecycleMixin] 收本文件,
/// queue 挂 WidgetsBindingObserver+本 mixin;依赖 A1/A1b/A8 符号(注 A1b)。
library;

import 'dart:async';

import 'package:flutter/widgets.dart';

import '../../models/models.dart' show Asset;
import '../../services/app_log.dart';
import '../api/assets_upload_api.dart' show AssetsUploadApi;
import '../api/upload_status_api.dart' show UploadState, UploadStatus;
import 'transfer_task.dart';

/// 对账处置动作(sealed 穷尽收口):对账器产出,队列 apply 侧执行落定。
sealed class ReconcileAction {
  const ReconcileAction(this.taskId);
  final String taskId; // 目标任务 id(对账器不改 task,队列据此落定)
}

/// completed:直接落 done 不再补 complete(A-T5;幂等可重发省往返)。
class MarkDone extends ReconcileAction {
  const MarkDone(super.taskId, this.asset);
  final Asset? asset; // 服务端既有资产(回执语义,队列落定不消费)
}

/// open∧齐,补 complete 成功:语义=done,同 MarkDone 落定(A-T6)。
class RetryComplete extends ReconcileAction {
  const RetryComplete(super.taskId, this.asset);
  final Asset asset;
}

/// open∧不齐:保持 running,进度按分片回填字节(A-T7/D9)。
class KeepRunning extends ReconcileAction {
  const KeepRunning(super.taskId, this.doneParts, this.totalParts);
  final int doneParts, totalParts; // 已齐分片数 / 期望总分片数
}

/// gone(会话死∧无资产,§5.3):落 failed 提示重新上传(A-T8)。
class MarkFailed extends ReconcileAction {
  const MarkFailed(super.taskId, this.message);
  final String message;
}

/// 回前台对账器:逐 running 上传任务查服务端会话状态并静默收尾。
class UploadReconciler {
  UploadReconciler({
    required this.uploadApi,
    required this.folderIdOf,
    this.debounce = const Duration(seconds: 2),
  });

  final AssetsUploadApi uploadApi;

  /// 任务→文件夹 id(§5.2 body.folder_id;queue 注入;req 缺失→空串跳过补)。
  final String Function(TransferTask task) folderIdOf;
  final Duration debounce; // resumed 去抖窗口(D8;挂 mixin 的队列读取)
  static const _goneMessage = '上传会话已失效,请重新上传';

  /// D13 候选:running ∧ upload ∧ 会话三元组齐全(无 uploadId 跳过)。
  static bool _reconcilable(TransferTask t) =>
      t.status == TransferStatus.running &&
      t.kind == TransferKind.upload &&
      t.uploadId != null &&
      t.uploadBucket != null &&
      t.uploadKey != null;

  /// 对候选任务逐个对账;返回处置结果,由 TransferQueue 落定(D7)。
  Future<List<ReconcileAction>> reconcile(List<TransferTask> tasks) async {
    final candidates = tasks.where(_reconcilable).toList();
    if (candidates.isEmpty) return const [];
    final actions = await Future.wait(candidates.map(_reconcileOne));
    return actions.whereType<ReconcileAction>().toList();
  }

  /// 单任务对账:三态处置;任何抛错→null(F3:保持原状交既有重试)。
  Future<ReconcileAction?> _reconcileOne(TransferTask task) async {
    try {
      final st = await uploadApi.uploadStatus(
        uploadId: task.uploadId!,
        bucket: task.uploadBucket!,
        key: task.uploadKey!,
      );
      if (st.state == UploadState.completed) return MarkDone(task.id, st.asset);
      if (st.state == UploadState.gone) {
        return MarkFailed(task.id, _goneMessage);
      }
      return await _open(task, st); // state=open
    } catch (e) {
      AppLog.error('transfer', '对账查询失败,保持原状 ${task.filename}', e);
      return null;
    }
  }

  /// open:齐判据=expectedParts(§5.3)优先→enrolledParts(A8)→1;齐→补 complete。
  Future<ReconcileAction> _open(TransferTask task, UploadStatus st) async {
    final expected = st.expectedParts ?? task.enrolledParts ?? 1;
    if (st.parts.length < expected) {
      return KeepRunning(task.id, st.parts.length, expected);
    }
    final folderId = folderIdOf(task);
    if (folderId.isEmpty) {
      AppLog.error('transfer', '对账缺 folderId,跳过补 complete ${task.filename}');
      return KeepRunning(task.id, st.parts.length, expected);
    }
    final asset = await uploadApi.completeEnrolled(
      folderId: folderId,
      uploadId: task.uploadId!,
      bucket: task.uploadBucket!,
      key: task.uploadKey!,
      // §5.2 complete 契约:parts=[{PartNumber,ETag}](status.parts 映射)。
      parts: [
        for (final p in st.parts) {'PartNumber': p.partNumber, 'ETag': p.etag},
      ],
    );
    return RetryComplete(task.id, asset);
  }
}

/// A5 lifecycle 挂载(行数解法):attach/去抖/apply 收本文件,queue 挂
/// WidgetsBindingObserver + 本 mixin 即用。抽象出口桥接 queue 库私有成员:
/// [reconcileTasks]=候选集(_tasks)、[reconcileSettle]=终态落定(_settle,含
/// 非终态守卫/持久化/通知)、[reconcileFolderIdOf]=任务→folderId(_requests)。
mixin ReconcileLifecycleMixin on ChangeNotifier, WidgetsBindingObserver {
  /// A5b 对账器(null=未挂:测试/非 iOS,resumed no-op;main 接线一次)。
  UploadReconciler? reconciler;
  void setReconciler(UploadReconciler r) => reconciler = r;

  /// 对账 done→失效素材宫格(A5:F3,upload_sheet 接线;不调 notifyUploadSuccess)。
  void Function(String folderId)? onReconciledDone;

  Timer? _reconcileTimer;
  var _reconcileInFlight = false;
  var _reconcilePending = false;
  var _lifecycleAttached = false;

  /// 挂应用生命周期监听(main 调一次;幂等,重复调用不重复注册)。
  void attachLifecycle() {
    if (_lifecycleAttached) return;
    _lifecycleAttached = true;
    WidgetsBinding.instance.addObserver(this);
  }

  /// resumed 入口(只认 resumed,D8/F3:不做 resume cancel)。
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed || reconciler == null) return;
    if (_reconcileInFlight) {
      _reconcilePending = true; // 对账中再 resumed:本轮结束补一轮(D8)
      return;
    }
    _reconcile();
  }

  Future<void> _runReconcile() async {
    final r = reconciler;
    if (r == null || _reconcileInFlight) return;
    _reconcileInFlight = true;
    try {
      apply(await r.reconcile(reconcileTasks));
    } catch (e) {
      AppLog.error('transfer', '回前台对账失败(忽略,双保险不弹错)', e);
    } finally {
      _reconcileInFlight = false;
      if (_reconcilePending) _reconcile(); // D8:期间 resumed 合并补一轮
      _reconcilePending = false;
    }
  }

  /// D8:去抖 2s 后跑一轮(去抖期内重复 resumed 重置计时)。
  void _reconcile() {
    _reconcileTimer?.cancel();
    _reconcileTimer = Timer(reconciler!.debounce, _runReconcile);
  }

  /// 逐 action 落定(A5):done 同义→_settle done(uploadId 三元组保留);
  /// gone→_settle failed;不齐→分片进度回填(D9)。
  void apply(List<ReconcileAction> actions) {
    if (actions.isEmpty) return;
    var changed = false;
    for (final action in actions) {
      // 等待期被取消/移除的任务不再覆盖(终态守卫,与 A-T12 同源)。
      final task = reconcileTasks
          .where((t) => t.id == action.taskId)
          .firstOrNull;
      if (task == null || task.status.isTerminal) continue;
      switch (action) {
        case MarkDone():
        case RetryComplete():
          reconcileSettle(action.taskId, TransferStatus.done, null);
          final folderId = reconcileFolderIdOf(task);
          if (folderId.isNotEmpty) onReconciledDone?.call(folderId); // F3
          changed = true;
        case MarkFailed(:final message):
          reconcileSettle(action.taskId, TransferStatus.failed, message);
          changed = true;
        case KeepRunning(:final doneParts, :final totalParts)
            when totalParts > 0 && task.totalBytes > 0:
          final bytes = task.totalBytes * doneParts ~/ totalParts;
          if (bytes > task.doneBytes) {
            task.doneBytes = bytes; // D9:单调不回退(worker 可能已超分片口径)
            changed = true;
          }
        case KeepRunning():
          break; // total/totalBytes 未知(0):无从回填,保持原进度(D9)
      }
    }
    if (changed) notifyListeners();
  }

  List<TransferTask> get reconcileTasks; // 对账候选集(queue._tasks 原表)
  /// 终态落定桥接(queue._settle:非终态守卫+快照+前台服务+通知)。
  void reconcileSettle(String id, TransferStatus status, String? error);
  String reconcileFolderIdOf(TransferTask task); // 任务→folderId(缺失空串)
}
