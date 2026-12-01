/// 入伍过渡页(iOS,A4/F4/G3;docs/qdev/2026-12-01-ios-bg-enqueue.md):
/// 选完文件后的全屏遮罩,展示「正在准备上传,请勿切换至后台」+ 进度 N/M
/// (D9:入伍阶段按文件数推进,附当前文件名);由调用方注入的 [run] 驱动
/// UploadEnroller(A3)。入伍完成瞬间卡片切成功态「已开始上传,现在可以后台
/// 运行啦~」停留 1.2s 自动收起,此后分片传输由系统后台 URLSession 接管,
/// 不依赖 Dart 存活。PopScope 禁返回 + 唯一「取消」按钮(D1:防误触;
/// 取消经 CancelToken 通知 enroller,等 run 收尾后统一 pop)。
///
/// 返回值:true=全部入伍完成;false=用户取消(含 run 抛取消类异常,P2-4);
/// null=部分失败(仍可继续,失败项由调用方按结果差集记 skipped)。取消类
/// pop(false) 不 toast(flow 对 false 已统一提示「已取消上传」);意外异常
/// pop null(会话清理由 enroller 尽力 abort,D4),本层只负责 toast 兜底提示。
///
/// 与 A3 的类型缝(并行包 upload_enroller.dart,未就绪时 analyze 报 undefined
/// 属预期):EnrollBatchOutcome 暴露成功结果列表 `results`;EnrollProgress 为
/// 回调 `void Function(int done, int total, String currentName)`。
library;

import 'package:dio/dio.dart' show CancelToken, DioException, DioExceptionType;
import 'package:flutter/material.dart';

import '../../core/api/ms_api.dart' show errorMessage;
import '../../core/transfers/upload_enroller.dart'
    show EnrollBatchOutcome, EnrollProgress;
import '../../theme/context_tk.dart';
import '../../theme/tokens.dart';

/// 入伍成功态停留时长(G3:「已开始上传…」一瞬可见即收,不阻塞切后台)。
const _kSuccessHold = Duration(milliseconds: 1200);

/// 弹出入伍过渡页(阻塞至收起;返回语义见文件头)。
Future<bool?> showEnrollSheet(
  BuildContext context, {
  required int total,
  required Future<EnrollBatchOutcome> Function(
    EnrollProgress onProgress,
    CancelToken token,
  )
  run,
  required void Function(String message) toast,
}) {
  return showGeneralDialog<bool>(
    context: context,
    barrierDismissible: false,
    barrierColor: context.tk.scrim,
    transitionDuration: const Duration(milliseconds: 150),
    pageBuilder: (_, _, _) => PopScope<bool?>(
      canPop: false, // D1:禁返回键/点遮罩关闭,唯一出口是「取消」
      child: _EnrollSheet(total: total, run: run, toast: toast),
    ),
  );
}

class _EnrollSheet extends StatefulWidget {
  const _EnrollSheet({
    required this.total,
    required this.run,
    required this.toast,
  });

  final int total;
  final Future<EnrollBatchOutcome> Function(
    EnrollProgress onProgress,
    CancelToken token,
  )
  run;
  final void Function(String message) toast;

  @override
  State<_EnrollSheet> createState() => _EnrollSheetState();
}

class _EnrollSheetState extends State<_EnrollSheet> {
  final _token = CancelToken();
  var _done = 0;
  var _currentName = '';
  var _success = false; // G3:入伍完成成功态(卡片文案切换)
  var _cancelling = false; // 已请求取消(按钮禁用,等 run 收尾)
  var _settled = false; // pop 防重入(取消按钮与 run 收尾竞态)

  @override
  void initState() {
    super.initState();
    _drive();
  }

  /// D9:按文件数推进进度(逐文件回调,频率低,setState 直刷)。
  void _onProgress(int done, int total, String currentName) {
    if (!mounted || _success) return;
    setState(() {
      _done = done;
      _currentName = currentName;
    });
  }

  /// 驱动入伍并统一收尾:run 结束(含抛取消/异常)后按口径 pop。
  Future<void> _drive() async {
    EnrollBatchOutcome? outcome;
    try {
      outcome = await widget.run(_onProgress, _token);
    } catch (e) {
      if (!mounted) return;
      // P2-4 取消分类:run 抛 cancel 型 DioException 或 token 已取消 → 按
      // 用户取消口径 pop(false) 且不 toast(flow 对 false 统一提示「已取消
      // 上传」,本层不重复);非取消的意外异常:toast 兜底后按「部分失败」
      // 收口(pop null);已建会话的尽力 abort 由 enroller 内部负责(D4),
      // 本层不重复清理。
      final cancelled =
          _token.isCancelled ||
          (e is DioException && e.type == DioExceptionType.cancel);
      if (cancelled) {
        _pop(false);
        return;
      }
      widget.toast(errorMessage(e, '准备上传失败,请稍后重试'));
      _pop(null);
      return;
    }
    if (!mounted || _settled) return;
    if (_token.isCancelled) {
      _pop(false); // D4:取消竞态(run 半途返回)同取消口径
      return;
    }
    // run 抛错路径已在 catch 内 pop,此处 outcome 必已赋值(流程分析提升非空)
    final okCount = outcome.enrolled.length;
    if (okCount >= widget.total) {
      // 入伍完成瞬间(§3.3/G3):切成功态停留 1.2s 后自动收起
      setState(() {
        _success = true;
        _done = widget.total;
        _currentName = '';
      });
      await Future<void>.delayed(_kSuccessHold);
      _pop(true);
      return;
    }
    // 全部失败且无异常抛出:A3 逐文件失败继续(A-T3),此处兜底提示;
    // 部分失败不在此提示(调用方按结果差集记 skipped 后统一汇总)。
    if (okCount == 0) widget.toast('准备上传失败,请稍后重试');
    _pop(null);
  }

  void _cancel() {
    if (_settled || _cancelling) return;
    setState(() => _cancelling = true);
    // 先 cancel 再等 run 收尾(它会抛 cancel 或返回 outcome),pop 统一在收尾
    _token.cancel('用户取消');
  }

  void _pop(bool? verdict) {
    if (_settled || !mounted) return;
    _settled = true;
    Navigator.of(context).pop(verdict);
  }

  @override
  Widget build(BuildContext context) {
    final tk = context.tk;
    return Material(
      type: MaterialType.transparency,
      child: Center(
        child: _success
            ? _card(context, [
                Icon(Icons.check_circle_rounded, color: tk.ok, size: 40),
                const SizedBox(height: Tk.spaceMd),
                Text('已开始上传', style: Theme.of(context).textTheme.titleLarge),
                const SizedBox(height: Tk.spaceXs),
                Text(
                  '现在可以后台运行啦~',
                  style: Theme.of(context).textTheme.bodyMedium
                      ?.copyWith(color: tk.ink2),
                ),
              ])
            : _card(context, [
                Text('正在准备上传', style: Theme.of(context).textTheme.titleLarge),
                const SizedBox(height: Tk.spaceXs),
                Text(
                  '请勿切换至后台,保持 App 在前台',
                  style: Theme.of(context).textTheme.bodyMedium
                      ?.copyWith(color: tk.ink2),
                ),
                const SizedBox(height: Tk.spaceLg),
                ClipRRect(
                  borderRadius: BorderRadius.circular(Tk.rPill),
                  child: LinearProgressIndicator(
                    value: widget.total > 0
                        ? (_done / widget.total).clamp(0.0, 1.0)
                        : null,
                    minHeight: 8,
                    backgroundColor: tk.surface3,
                    valueColor: AlwaysStoppedAnimation<Color>(tk.gold),
                  ),
                ),
                const SizedBox(height: Tk.spaceSm),
                Text(
                  '$_done / ${widget.total}',
                  style: Theme.of(context).textTheme.labelLarge
                      ?.copyWith(color: tk.goldInk),
                ),
                if (_currentName.isNotEmpty) ...[
                  const SizedBox(height: Tk.spaceXs),
                  Text(
                    _currentName,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: Theme.of(context).textTheme.bodySmall
                        ?.copyWith(color: tk.ink2),
                  ),
                ],
                const SizedBox(height: Tk.spaceSm),
                TextButton(
                  onPressed: _cancelling ? null : _cancel,
                  child: Text(_cancelling ? '取消中…' : '取消'),
                ),
              ]),
      ),
    );
  }

  /// 居中卡片(surface + rMd + shadow2;视觉口径对齐 update_dialogs)。
  Widget _card(BuildContext context, List<Widget> children) {
    final tk = context.tk;
    return Container(
      width: 320,
      padding: const EdgeInsets.all(Tk.spaceXl),
      decoration: BoxDecoration(
        color: tk.surface,
        borderRadius: BorderRadius.circular(Tk.rMd),
        boxShadow: tk.shadow2,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: children,
      ),
    );
  }
}
