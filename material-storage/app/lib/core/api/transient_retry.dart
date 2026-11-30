/// 连接类瞬态错误重试(iOS 后台上传回前台误判失败修复,2026-11-30):
/// 仅重试「请求必未达服务端」的错误——
/// - connectionTimeout(连接从未建立,请求必未达)→ 可重试,含挂起恢复场景
///   (iOS 挂起期间计时器冻结,回前台才触发,此刻网络往往已恢复,重试即成);
/// - connectionError(连接类,请求可能已达)→ 仅 [retryMayHaveArrived]=true
///   的调用点重试(create 可能建出孤儿会话 / abort 尽力清理 / 无状态 sign);
/// - 其余类型(badResponse/cancel/receiveTimeout/unknown…)一律不重试,原样上抛;
/// - 非 DioException(含 UploadAmbiguousException)一律原样上抛,绝不重试。
library;

import 'package:dio/dio.dart';

/// [e] 是否属于 [withTransientRetry] 可重试的瞬态连接错误(纯函数,可单测)。
bool isTransientRetryable(DioException e, {required bool retryMayHaveArrived}) {
  switch (e.type) {
    case DioExceptionType.connectionTimeout:
      return true; // 连接未建立,请求必未达
    case DioExceptionType.connectionError:
      return retryMayHaveArrived; // 可能已达,由调用点按副作用定
    default:
      return false; // badResponse/cancel/receiveTimeout/unknown 一律不重试
  }
}

/// 瞬态重试:[op] 抛出的 [DioException] 命中 [isTransientRetryable] 且总尝试
/// 次数 [attempts](含首次)未耗尽 → 退避 [sleep] 后再试;耗尽抛最后一次异常。
/// [backoff] 逐次退避(不足次数取末位)。退避前后都查 [cancelToken]:已取消
/// 则立即抛取消错误(不带包装),不再尝试。非 DioException 直接穿透(op 内
/// 已转换的 UploadAmbiguousException / ApiException 等语义不被重试稀释)。
/// [sleep] 可注入:单测零真实等待。
Future<T> withTransientRetry<T>(
  Future<T> Function() op, {
  bool retryMayHaveArrived = false,
  int attempts = 3,
  List<Duration> backoff = const [Duration(seconds: 1), Duration(seconds: 2)],
  CancelToken? cancelToken,
  required Future<void> Function(Duration) sleep,
}) async {
  for (var attempt = 1;; attempt++) {
    try {
      return await op();
    } on DioException catch (e) {
      final canRetry = attempt < attempts &&
          isTransientRetryable(e, retryMayHaveArrived: retryMayHaveArrived);
      if (!canRetry) rethrow;
      final delay = backoff.isEmpty
          ? Duration.zero
          : backoff[(attempt - 1).clamp(0, backoff.length - 1)];
      // 退避前已取消 → 立即抛取消,不再进入等待
      if (cancelToken?.isCancelled ?? false) {
        throw cancelToken!.cancelError ?? e;
      }
      await sleep(delay);
      // 退避期间被取消 → 立即抛取消,不再发起下一次尝试
      if (cancelToken?.isCancelled ?? false) {
        throw cancelToken!.cancelError ?? e;
      }
    }
  }
}
