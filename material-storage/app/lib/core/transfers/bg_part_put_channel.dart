/// BgPartPutChannel — iOS 后台分片 PUT 通道(包 B 核心):chunk 写临时文件 →
/// UploadTask(binary PUT,httpRequestMethod 'PUT')→ enqueue 进系统
/// background URLSession 队列 → Completer 桥把 TaskStatusUpdate 收敛成
/// [PartPutResult]。App 切后台/锁屏后被挂起,分片由系统网络进程继续传;
/// 挂起期间的更新由插件 iOS 原生 delegate 直投(handleEventsForBackground
/// URLSession,系统唤醒窗口自动转发,见 bg_downloader_adapter 库头注释),
/// 回前台后进度与终态不丢。
///
/// ETag 来源:TaskStatusUpdate.responseHeaders['etag'](插件已在原生侧把
/// 键统一小写;缺失回空串,与 dio 路径口径一致)。失败映射:403 →
/// 「分片签名已过期」(预签 TTL 过期,7200s 窗口极端场景兜底);其余 HTTP
/// 码/连接类/取消分别映射回 DioException 对应形态,传输队列文案语义不变。
///
/// 临时分片目录:`<Documents>/bg-upload-parts/<uploadId>/part-<n>.bin`。
/// base 用 BaseDirectory.applicationDocuments(与 path_provider
/// getApplicationDocumentsDirectory 在 iOS 同源 NSDocumentDirectory 一一对应;
/// 插件的 BaseDirectory.temporary 在 iOS 原生侧映射 NSCachesDirectory,与
/// path_provider 的 tmp 目录不同源,写入/上传会找不到文件——源码核验后规避)。
///
/// 结构钉子:Dart 禁止同名 static 与 instance 成员共存,而 PartPutChannel
/// 接口的 ensureInit 是实例方法、main.dart 启动接线要静态入口——拆成
/// [BgPartPutChannel] 静态门面 + [BgPartPutChannelImpl] 单例实现两班倒。
///
/// A6(feat/ios-bg-enqueue)增量:[BgPartPutChannelImpl.enqueueOnly] 入队
/// 即返回 [PartHandle](不等 completer 收敛),分片全量进系统后台队列供
/// iOS 切后台续传,收割走 [BgPartPutChannelImpl.resultOf];准备阶段抽成
/// _prepare 与 put 共用(任务形态逐字节等价),收尾(在途注销+临时文件
/// 删除)在 enqueueOnly 路径改挂 completer 终态后(原生任务在后台仍要读
/// 临时文件,不能在返回时删)。
library;

import 'dart:async';
import 'dart:io';

import 'package:background_downloader/background_downloader.dart';
import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:path_provider/path_provider.dart';

import '../api/ms_api.dart' show ApiException;
import 'bg_downloader_adapter.dart';
import 'part_put_channel.dart';

/// 分片任务/回调共用的 group(回调注册与任务 group 必须一致才会收到更新)
const String kBgPartGroup = 'ms-upload-parts';

/// 临时分片根目录名(Documents 下)
const String kBgPartDirName = 'bg-upload-parts';

/// 静态门面:main.dart 等 App 接线入口(仅静态,无状态)。
class BgPartPutChannel {
  BgPartPutChannel._();

  /// 通道单例(工厂 createPartPutChannel 在 iOS 返回它)。
  static final BgPartPutChannelImpl instance = BgPartPutChannelImpl.I;

  /// F2/F6 启动初始化(幂等):注册组状态回调 + 插件就绪 +
  /// 清进程被杀残留的分片临时目录。失败静默处可 put 时幂等重试。
  static Future<void> ensureInit() => instance.ensureInit();
}

/// 通道实现(单例):PartPutChannel 的 iOS 后台 URLSession 实现;
/// A6 起兼具 [EnqueueOnlyCapable](入队即返回,供全量入伍)。
class BgPartPutChannelImpl implements PartPutChannel, EnqueueOnlyCapable {
  BgPartPutChannelImpl._(this._downloader, this._baseDirOverride);

  /// 进程级单例:registerCallbacks 按 group 全局注册,多实例会互相顶掉
  /// 回调导致 put 永不收敛,必须全 App 复用同一实例。
  static final BgPartPutChannelImpl I = BgPartPutChannelImpl._(null, null);

  /// 单测构造:注入 fake BgDownloader + 临时 baseDir,不触真实平台通道。
  @visibleForTesting
  factory BgPartPutChannelImpl.forTest({
    BgDownloader? downloader,
    Directory? baseDir,
  }) => BgPartPutChannelImpl._(downloader, baseDir);

  final BgDownloader? _downloader;
  final Directory? _baseDirOverride;

  /// 下游下载器:测试注入优先;生产包 RealBgDownloader(FileDownloader)。
  BgDownloader get _dl => _downloader ?? RealBgDownloader.instance;

  /// 在途任务:taskId → 收敛器与取消令牌(终态回调据此路由)。
  final Map<String, _PendingPart> _inflight = {};

  /// token → 在途 taskId 集(cancelForToken / whenCancel 联动取消)。
  final Map<CancelToken, Set<String>> _tokenTasks = {};

  Future<void>? _initFuture;

  @override
  bool get batchCapable => true;

  /// 单测可断言的最小计数(P2-1:token 映射不残留用例)。
  @visibleForTesting
  int get tokenKeyCount => _tokenTasks.length;

  /// 幂等初始化:注册组回调(须先于 init,插件直投更新才有人接)→
  /// 插件就绪(内部含唯一一次落库补收)→ F6 清理进程被杀残留的临时分片
  /// 目录。并发调用合一。
  @override
  Future<void> ensureInit() {
    return _initFuture ??= _doInit();
  }

  Future<void> _doInit() async {
    try {
      _dl.registerStatusCallback(kBgPartGroup, _onStatus);
      await _dl.init();
      await clearStaleChunkDir();
    } catch (_) {
      _initFuture = null; // 失败允许下次重试(初值短路会让后续 put 用裸回调)
      rethrow;
    }
  }

  @override
  Future<PartPutResult> put(PartPutRequest req) async {
    await ensureInit();
    final (file, task, completer) = await _prepare(req);
    try {
      final ok = await _dl.enqueue(task);
      if (!ok) {
        // 插件拒绝入队(如原生侧找不到上传文件):按未知传输失败收场
        throw DioException(
          requestOptions: RequestOptions(path: req.url),
          type: DioExceptionType.unknown,
          error: '后台分片任务入队失败(part ${req.partNumber})',
        );
      }
      return await completer.future;
    } finally {
      await _finishPart(task.taskId, req.cancelToken, file);
    }
  }

  /// A6 入队即返回(feat/ios-bg-enqueue):与 [put] 完全同款的准备阶段
  /// (写临时分片 + 同款 UploadTask + 在途/cancelToken 联动注册)→ enqueue
  /// 进系统 background URLSession 队列后**不等收敛**立即返回句柄;终态由
  /// 调用方(入伍编排器/回前台对账)凭 [resultOf] 收割。收尾(在途注销+
  /// 临时文件删除)改挂 completer 终态后——原生任务在后台仍要读临时文件,
  /// 不能像 put 那样在 await 返回时删。
  @override
  Future<PartHandle> enqueueOnly(PartPutRequest req) async {
    await ensureInit();
    final (file, task, completer) = await _prepare(req);
    final token = req.cancelToken;
    final ok = await _dl.enqueue(task);
    if (!ok) {
      // 插件拒绝入队(如原生侧找不到上传文件):与 put 同款语义按未知
      // 传输失败收场,并即刻同步收尾(completer 不会收敛,终态收尾挂不上)
      await _finishPart(task.taskId, token, file);
      throw DioException(
        requestOptions: RequestOptions(path: req.url),
        type: DioExceptionType.unknown,
        error: '后台分片任务入队失败(part ${req.partNumber})',
      );
    }
    // 终态后收尾(同 put finally 的三步,仅触发点从「await 终态」改为
    // 「completer 终态回调」)。ignore() 吞掉派生 future 重发的终态异常
    // (收割方凭句柄 result 另有监听),避免失败上抛成 unhandled error。
    completer.future
        .whenComplete(() => _finishPart(task.taskId, token, file))
        .ignore();
    return PartHandle(
      taskId: task.taskId,
      result: completer.future,
      partNumber: req.partNumber,
      url: req.url,
    );
  }

  /// A6 凭句柄收割终态(未终态则等待):句柄内已是 completer.future,
  /// 直接透传(终态回调 _onStatus 已把它收敛成 etag/同 put 口径的异常)。
  @override
  Future<PartPutResult> resultOf(PartHandle handle) => handle.result;

  /// put/enqueueOnly 共用的准备阶段(A6 重构):写临时分片文件 + 构造
  /// UploadTask(两路径完全同款参数)+ 注册在途映射(含 cancelToken 联动)。
  /// 返回 (临时文件, 原生任务, 收敛器) 三元组。
  Future<(File, UploadTask, Completer<PartPutResult>)> _prepare(
    PartPutRequest req,
  ) async {
    final filename = 'part-${req.partNumber}.bin';
    final dir = await _sessionDir(req.uploadId);
    final file = File('${dir.path}/$filename');
    await file.writeAsBytes(req.chunk, flush: true);
    // binary PUT 任务:文件即请求体(iOS 原生 uploadTask fromFile,
    // Content-Length 由系统按文件尺寸设定;显式头一并带上作双保险,
    // 与 dio 通道 411 钉子同源)。Content-Disposition 空串=插件约定不设该头
    // (S3/MinIO 预签 PUT 无需;非空会额外塞 attachment 文件名)。retries=0:
    // 失败即失败,按现状由上层任务语义处置,不做分片级自动重试。
    final task = UploadTask(
      url: req.url,
      filename: filename,
      directory: '$kBgPartDirName/${req.uploadId}',
      baseDirectory: BaseDirectory.applicationDocuments,
      group: kBgPartGroup,
      updates: Updates.status,
      httpRequestMethod: 'PUT',
      post: 'binary',
      mimeType: 'application/octet-stream',
      retries: 0,
      headers: {
        Headers.contentLengthHeader: '${req.chunk.length}',
        'Content-Disposition': '',
      },
    );
    final completer = Completer<PartPutResult>();
    final token = req.cancelToken;
    _inflight[task.taskId] = _PendingPart(completer, token, req.url);
    if (token != null) {
      _tokenTasks.putIfAbsent(token, () => <String>{}).add(task.taskId);
      // 取消联动(前台取消即刻生效):token 取消 → 取消原生任务 →
      // canceled 终态回调让 completer 以取消等价异常收场。任务已终态时
      // 本监听空跑(cancelForToken 对空集合 no-op),无需反注册。
      unawaited(token.whenCancel.then((_) => cancelForToken(token)));
    }
    return (file, task, completer);
  }

  /// put/enqueueOnly 共用的收尾(A6 重构):注销在途映射(P2-1 空集整键删)
  /// + 删临时分片文件(目录留待 cleanupUpload/F6 收口)。put 在 finally
  /// 调用;enqueueOnly 在 completer 终态后调用(A6:原生任务在后台仍要读
  /// 临时文件,不得在返回时删)。
  Future<void> _finishPart(String taskId, CancelToken? token, File file) async {
    _inflight.remove(taskId);
    if (token != null) {
      // P2-1:移除 taskId 后空集整键删——进程级单例的 _tokenTasks
      // 不随上传次数无界累积空 Set+CancelToken
      final ids = _tokenTasks[token];
      if (ids != null) {
        ids.remove(taskId);
        if (ids.isEmpty) _tokenTasks.remove(token);
      }
    }
    // 临时分片文件用完即删(目录留待 cleanupUpload/F6 收口)
    try {
      await file.delete();
    } catch (_) {}
  }

  @override
  Future<void> cancelForToken(CancelToken token) async {
    final ids = _tokenTasks[token];
    if (ids == null || ids.isEmpty) return;
    await _dl.cancelTasksWithIds(List<String>.from(ids));
    // 名下任务已全部下发取消 → 整键清理(P2-1,防残留);canceled 终态
    // 回调负责把对应 put 的 completer 以取消收场,届时 finally 的移除为
    // no-op;重复 cancelForToken 对空映射亦空跑
    _tokenTasks.remove(token);
  }

  @override
  Future<void> cleanupUpload(String uploadId) async {
    final dir = Directory(
      '${(await _rootDir()).path}/$kBgPartDirName/$uploadId',
    );
    if (await dir.exists()) {
      try {
        await dir.delete(recursive: true);
      } catch (_) {}
    }
  }

  /// F6 启动清理:整个 bg-upload-parts 树(进程被杀残留的 chunk 文件;
  /// 正常路径 put 的 finally 已逐文件删,此处兜底)。幂等。
  Future<void> clearStaleChunkDir() async {
    final root = Directory('${(await _rootDir()).path}/$kBgPartDirName');
    if (await root.exists()) {
      try {
        await root.delete(recursive: true);
      } catch (_) {}
    }
  }

  Future<Directory> _rootDir() async =>
      _baseDirOverride ?? await getApplicationDocumentsDirectory();

  Future<Directory> _sessionDir(String uploadId) async {
    final dir = Directory(
      '${(await _rootDir()).path}/$kBgPartDirName/$uploadId',
    );
    await dir.create(recursive: true);
    return dir;
  }

  /// 组状态回调:仅处理终态(complete/notFound/failed/canceled),
  /// 非终态(enqueued/running/waitingToRetry/paused)忽略。
  void _onStatus(TaskStatusUpdate update) {
    final pending = _inflight[update.task.taskId];
    if (pending == null) return;
    switch (update.status) {
      case TaskStatus.complete:
        // responseHeaders 键已被插件统一小写 → etag 直接小写键取
        pending.completer.complete(
          PartPutResult(update.responseHeaders?['etag'] ?? ''),
        );
      case TaskStatus.failed || TaskStatus.notFound:
        pending.completer.completeError(
          _mapFailure(
            _TaskFailure(
              update.exception ?? TaskHttpException('upload failed', -1),
              url: pending.url,
              notFound: update.status == TaskStatus.notFound,
            ),
          ),
        );
      case TaskStatus.canceled:
        // 取消等价异常:与 dio 取消同形态(队列/表单按取消语义处置)
        pending.completer.completeError(
          pending.cancelToken?.cancelError ?? _cancelException(pending.url),
        );
      default:
        break;
    }
  }

  /// 插件失败态 → 与 dio 路径同构的异常形态(队列文案映射不变):
  /// 403(预签过期)→ ApiException「分片签名已过期」;其余 HTTP 码 →
  /// DioException.badResponse(落传输失败兜底文案);连接类 → connectionError;
  /// 其余 → unknown。
  Exception _mapFailure(_TaskFailure f) {
    final ex = f.exception;
    if (ex is TaskHttpException && ex.httpResponseCode == 403) {
      return ApiException(403, '分片签名已过期,请重新上传');
    }
    final code = f.notFound
        ? 404
        : ex is TaskHttpException && ex.httpResponseCode > 0
        ? ex.httpResponseCode
        : null;
    if (code != null) {
      return DioException(
        requestOptions: RequestOptions(path: f.url),
        type: DioExceptionType.badResponse,
        response: Response<dynamic>(
          requestOptions: RequestOptions(path: f.url),
          statusCode: code,
        ),
      );
    }
    if (ex is TaskConnectionException) {
      return DioException(
        requestOptions: RequestOptions(path: f.url),
        type: DioExceptionType.connectionError,
        error: ex.description,
      );
    }
    return DioException(
      requestOptions: RequestOptions(path: f.url),
      type: DioExceptionType.unknown,
      error: ex.description.isEmpty ? '后台分片上传失败' : ex.description,
    );
  }

  DioException _cancelException(String url) => DioException(
    requestOptions: RequestOptions(path: url),
    type: DioExceptionType.cancel,
  );
}

/// 在途分片的收敛上下文。
class _PendingPart {
  _PendingPart(this.completer, this.cancelToken, this.url);

  final Completer<PartPutResult> completer;
  final CancelToken? cancelToken;
  final String url;
}

/// 失败映射的中间载体(异常 + 请求形态 + notFound 标记)。
class _TaskFailure {
  const _TaskFailure(
    this.exception, {
    required this.url,
    this.notFound = false,
  });

  final TaskException exception;
  final String url;
  final bool notFound;
}
