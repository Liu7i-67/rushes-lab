/// UploadEnroller — iOS 入伍编排器(A3,feat/ios-bg-enqueue §3.2),§3.3
/// 数据流上半段:逐文件「create → signPartsBatch 批量签(按 batchSignMax
/// 分批)→ 全片 enqueueOnly 入队(不等传输)」,分片全在系统 background
/// URLSession,complete 由回前台对账(A5b)补完。D2 isSmallBatch 小批量
/// 跳过过渡页;D4 取消=已 create 会话全 abort+已入队分片 cancelForToken;
/// D9 入队进度=文件数 N/M;D14 入伍完成不占 TransferQueue 并发槽;P1-1 单文件
/// 失败不中断整批;分片读取在主 isolate 做,临时分片目录由 bg 通道自管。
library;

import 'dart:io';
import 'dart:typed_data';

import 'package:dio/dio.dart';

import '../../services/app_log.dart';
import '../api/assets_upload_api.dart';
import '../api/ms_api.dart';
import 'part_put_channel.dart';

/// 入伍条目:一个待入伍的本地文件(path / bytes / bytesLoader 三轨择一,
/// 字段均 create 透传)。
class EnrollItem {
  const EnrollItem({
    required this.filename,
    required this.folderId,
    required this.where,
    required this.contentType,
    required this.totalBytes,
    this.path,
    this.bytes,
    this.bytesLoader,
  }) : assert(
         bytes == null || bytesLoader == null,
         'bytes / bytesLoader 互斥(P1-3:loader 轨按需物化)',
       );

  final String filename;
  final String folderId;

  /// 所在位置显示路径:队列层建 TransferTask 用,本类不消费。
  final String where;

  /// path 轨:本地文件绝对路径;bytes 轨(livp 小包):文件全量字节;
  /// bytesLoader 轨(P1-3 惰性):物化前不驻留内存。
  final String? path;
  final List<int>? bytes;
  final String contentType;

  /// bytes 惰性加载轨(P1-3):与 [bytes] 互斥。到队时逐文件物化一次——先
  /// 物化再 create,size_bytes/分片区间一律按实际长度(全链一致),用完即释:
  /// 同时至多驻留一个文件的字节,百个实况图不数百 MB 峰值驻留。物化抛错
  /// (iCloud 未下载等)走单文件 failures,不中断整批。
  final Future<Uint8List> Function()? bytesLoader;

  /// 声明总字节数(size_bytes 与分片区间口径;实际短于声明由后端 complete 校验报错,与 uploadFile 同语义)。
  final int totalBytes;
}

/// 入伍结果(单文件):会话三元组+总片数+已入队句柄(供对账 resultOf 用)。
class EnrollResult {
  const EnrollResult({
    required this.uploadId,
    required this.bucket,
    required this.key,
    required this.totalParts,
    required this.handles,
    required this.cancelToken, // P2-6:入伍期 token(队列侧取消桥接锚点)
    required this.totalBytesReal, // P2-10:实际字节总数(进度分母真值)
  });

  final String uploadId;
  final String bucket;
  final String key;
  final int totalParts;
  final List<PartHandle> handles;

  /// P2-6:入伍时的取消 token(enroll 内部已持有,传出即可)——原生分片
  /// 挂在它名下,队列 token 的 cancelForToken 对其恒 no-op,队列侧取消须
  /// 桥接到本 token 才能真停在途原生分片。
  final CancelToken cancelToken;

  /// P2-10:该文件实际物化/读取的字节总数(enroll 时已知:path 轨=文件
  /// size,bytes 轨=bytes.length,loader 轨=物化后长度)。队列展示/进度
  /// 分母真值,优先于 EnrollItem.totalBytes 估算。
  final int totalBytesReal;
}

/// 批次结果:成功入伍列表 + 单文件失败列表(P1-1 单点失败不中断整批)。
class EnrollBatchOutcome {
  const EnrollBatchOutcome({required this.enrolled, required this.failures});

  final List<EnrollResult> enrolled;
  final List<(EnrollItem item, Object error)> failures;
}

/// 进度回调(D9):done/total 为文件数,current 为当前文件名;失败文件也计入 done,过渡页不停滞。
typedef EnrollProgress = void Function(int done, int total, String current);

typedef _Session = ({String uploadId, String bucket, String key});

class UploadEnroller {
  UploadEnroller({
    required this.uploadApi,
    required this.api,
    required this.channel,
    this.batchSignMax = 64,
    this.yieldEvery = const Duration(milliseconds: 0),
  });

  final AssetsUploadApi uploadApi;
  final MsApi api;
  final PartPutChannel channel;

  /// 批量签名单批片数上限(后端 count 1–64)/ 每文件入队完让出事件循环的间隔(Duration.zero 也让一次,防批量入伍卡主线程)。
  final int batchSignMax;
  final Duration yieldEvery;

  void _log(String msg) => AppLog.info('enroll', msg);

  /// 尽力执行,异常静默(清理失败不阻断取消态/失败收尾,启动清理兜底)。
  Future<void> _silent(Future<void> Function() f) => f().catchError((_) {});

  /// 小批量阈值判定(D2):文件数 ≤3 且总片数 ≤4 → true 表示可跳过过渡页直接入队;
  /// 总片数按 [AssetsUploadApi.partRanges] 口径(0 字节也算 1 片)。
  static bool isSmallBatch(List<EnrollItem> items, int partSize) {
    if (items.length > 3) return false;
    var parts = 0;
    for (final it in items) {
      parts += AssetsUploadApi.partRanges(it.totalBytes, partSize).length;
    }
    return parts <= 4;
  }

  /// 执行入伍;逐文件 create → 批量签 → 全片 enqueueOnly,每入完一个文件回调
  /// [onProgress] 并让出一次事件循环。取消(D4):已 create 会话全部 abortUpload +
  /// 已入队句柄 cancelForToken,未 create 的跳过,抛 cancel 型 DioException;
  /// 单文件失败(P1-1)记入 failures 继续下一个。
  Future<EnrollBatchOutcome> enroll(
    List<EnrollItem> items, {
    CancelToken? cancelToken,
    EnrollProgress? onProgress,
  }) async {
    final outcome = EnrollBatchOutcome(enrolled: [], failures: []);
    // 凡 create 成功的会话都登记(含后续被取消的),取消清理逐个 abort,不留孤儿 multipart(D4)。
    final created = <_Session>[];
    var done = 0;
    try {
      for (final item in items) {
        _checkCancel(cancelToken); // 未 create 的直接跳过
        try {
          final r = await _enrollOne(item, cancelToken, created);
          outcome.enrolled.add(r);
        } catch (e) {
          if (_isCancelled(e, cancelToken)) rethrow; // 交批次层统一清理
          outcome.failures.add((item, e));
          AppLog.error('enroll', '入伍失败跳过 file=${item.filename}', e);
        } finally {
          done++;
          onProgress?.call(done, items.length, item.filename); // D9 N/M
          await Future<void>.delayed(yieldEvery); // 分批 yield 防卡顿
        }
      }
    } catch (e) {
      if (_isCancelled(e, cancelToken)) {
        await _cleanupOnCancel(created, cancelToken);
      }
      rethrow;
    }
    final ok = outcome.enrolled.length, bad = outcome.failures.length;
    _log('批次完成 enrolled=$ok failed=$bad');
    return outcome;
  }

  /// 单文件三步编排:create → 批量签 → 全片入队。非取消失败:尽力 abort 本文件会话 +
  /// 清临时分片目录(不留孤儿);文件级不调 cancelForToken——会误杀同批其他文件已入队
  /// 分片,原生分片随会话 abort 自然失败。
  Future<EnrollResult> _enrollOne(
    EnrollItem item,
    CancelToken? token,
    List<_Session> created,
  ) async {
    // P1-3:loader 轨先物化(单文件、用完即释),create 的 size_bytes 与分片
    // 区间统一按实际长度(bytes/path 轨 loaded 为 null,item.totalBytes 不变);
    // 物化抛错(iCloud 未下载等)→ 单文件 failures,不中断整批。
    final loaded = item.bytes ?? await item.bytesLoader?.call();
    final size = loaded?.length ?? item.totalBytes;
    final session = await _createSession(item, token, size);
    created.add(session);
    _log('建会话成功 file=${item.filename} uploadId=${session.uploadId}');
    try {
      final ranges = AssetsUploadApi.partRanges(size, MsApi.partSize);
      final urls = await _signAll(session, ranges.length, token);
      final handles = await _enqueueAll(
        item,
        session,
        urls,
        ranges,
        token,
        loaded,
      );
      _log('文件入伍完成 file=${item.filename} parts=${ranges.length}');
      return EnrollResult(
        uploadId: session.uploadId,
        bucket: session.bucket,
        key: session.key,
        totalParts: ranges.length,
        handles: handles,
        // P2-6:入伍 token 透传(无 token 调用=从不取消的占位,原生分片
        // 未挂任何 token,桥接/联动对其自然 no-op);P2-10:size 即真值。
        cancelToken: token ?? CancelToken(),
        totalBytesReal: size,
      );
    } catch (e) {
      if (!_isCancelled(e, token)) {
        final (:uploadId, :bucket, :key) = session;
        await uploadApi.abortUpload(uploadId, bucket, key);
        await _silent(() => channel.cleanupUpload(uploadId));
      }
      rethrow;
    }
  }

  /// create 步骤:POST /api/v1/assets/uploads,直接走 MsApi 主 Dio
  /// (AssetsUploadApi._createSession 私有不公开);noErrorReport=G1/F1:入伍请求
  /// 不触发全局错误报告页;不走 withTransientRetry,过渡页有进度与取消,iOS 挂起由回前台对账(A5b)兜底。
  /// [sizeBytes]=实际(物化)长度:loader 轨物化后取实际,bytes/path 轨=item.totalBytes。
  Future<_Session> _createSession(
    EnrollItem item,
    CancelToken? token,
    int sizeBytes,
  ) async {
    final res = await api.http.post(
      '/api/v1/assets/uploads',
      data: {
        'folder_id': item.folderId,
        'filename': item.filename,
        'content_type': item.contentType,
        'size_bytes': sizeBytes,
      },
      options: Options(extra: const {'noErrorReport': true}),
      cancelToken: token,
    );
    if (res.statusCode != 200) throw api.err(res, '创建上传失败');
    final c = res.data as Map<String, dynamic>;
    return (
      uploadId: c['upload_id'] as String,
      bucket: c['bucket'] as String,
      key: c['key'] as String,
    );
  }

  /// 批量签名:按 [batchSignMax] 分批调 signPartsBatch 汇总全片 URL(presign TTL 6h,
  /// D10;整文件一次签完,F6 预签窗口循环不再适用);返回第 i 项即分片 i+1 的预签名 PUT URL。
  Future<List<String>> _signAll(
    _Session session,
    int totalParts,
    CancelToken? token,
  ) async {
    final urls = List<String>.filled(totalParts, '');
    for (var start = 1; start <= totalParts; start += batchSignMax) {
      _checkCancel(token);
      final count = batchSignMax.clamp(1, totalParts - start + 1);
      final batch = await uploadApi.signPartsBatch(
        uploadId: session.uploadId,
        bucket: session.bucket,
        key: session.key,
        start: start,
        count: count,
        cancelToken: token,
      );
      urls.setRange(start - 1, start - 1 + batch.length, batch);
      _log('批量签名成功 start=$start count=${batch.length}');
    }
    return urls;
  }

  /// 入队:逐片 读 chunk → enqueueOnly(每片 await 一次,通道只写临时分片文件+入原生
  /// 队列立即返回,不等传输)。path 轨 RandomAccessFile 逐片读(整文件不进内存,GB 级不 OOM);
  /// bytes/bytesLoader 轨切片([loadedBytes]=loader 轨已物化字节,P1-3)。
  Future<List<PartHandle>> _enqueueAll(
    EnrollItem item,
    _Session session,
    List<String> urls,
    List<(int, int, int)> ranges,
    CancelToken? token,
    List<int>? loadedBytes,
  ) async {
    // enqueueOnly 能力收窄(A6/A7 契约:能力不在 PartPutChannel 接口上,生产 bg/dio 通道均实现 EnqueueOnlyCapable;理论不可达,防御 fake)
    final ch = channel;
    final eo = ch is EnqueueOnlyCapable
        ? ch as EnqueueOnlyCapable
        : throw StateError('通道不支持 enqueueOnly: ${ch.runtimeType}');
    final handles = <PartHandle>[];
    Future<void> putOne(int n, Uint8List chunk) async {
      _checkCancel(token); // 片间取消检查(空隙的取消立即生效)
      final req = PartPutRequest(
        url: urls[n - 1],
        chunk: chunk,
        uploadId: session.uploadId,
        partNumber: n,
        cancelToken: token,
      );
      handles.add(await eo.enqueueOnly(req));
    }

    if (item.path != null) {
      final raf = await File(item.path!).open();
      try {
        for (final (n, start, end) in ranges) {
          await raf.setPosition(start);
          final chunk = await _readExact(raf, end - start);
          await putOne(n, chunk);
        }
      } finally {
        await raf.close();
      }
    } else {
      final bytes = loadedBytes ?? item.bytes!; // P1-3:loader 轨=已物化字节
      for (final (n, start, end) in ranges) {
        await putOne(n, _sliceBytes(bytes, start, end));
      }
    }
    return handles;
  }

  /// D4 取消清理:先联动取消该 token 名下已入队原生分片(停后台带宽),再逐会话尽力
  /// abort(不留孤儿 multipart)+ 委托通道清临时分片目录。
  Future<void> _cleanupOnCancel(List<_Session> made, CancelToken? token) async {
    if (token != null) await _silent(() => channel.cancelForToken(token));
    for (final s in made) {
      await uploadApi.abortUpload(s.uploadId, s.bucket, s.key);
      await _silent(() => channel.cleanupUpload(s.uploadId));
    }
  }

  /// 批间/片间主动取消检查:已取消即抛 cancel 异常(dio 空闲间隙的取消也立即生效),由批次层统一清理后上抛。
  void _checkCancel(CancelToken? token) {
    if (token?.isCancelled ?? false) {
      throw token!.cancelError ??
          DioException(requestOptions: RequestOptions());
    }
  }

  /// 取消分类:token 已取消,或异常本身是 cancel 型 DioException。
  bool _isCancelled(Object e, CancelToken? token) =>
      (token?.isCancelled ?? false) ||
      (e is DioException && e.type == DioExceptionType.cancel);

  /// RandomAccessFile.read 允许短读,循环读满(EOF 提前断,与 assets_upload_api 同语义)。
  static Future<Uint8List> _readExact(RandomAccessFile raf, int count) async {
    final out = BytesBuilder(copy: false);
    while (out.length < count) {
      final b = await raf.read(count - out.length);
      if (b.isEmpty) break;
      out.add(b);
    }
    return out.toBytes();
  }

  /// bytes 轨切片:Uint8List 走无拷贝视图,普通 `List<int>` 才拷贝。
  static Uint8List _sliceBytes(List<int> bytes, int start, int end) =>
      bytes is Uint8List
      ? Uint8List.sublistView(bytes, start, end)
      : Uint8List.fromList(bytes.sublist(start, end));
}
