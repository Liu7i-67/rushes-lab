/// 安卓实况图下载编排单测(2026-11-02 方案 §7 第 3 条全集):
/// 注入假 DownloadIo / 假 flm(generate)/ 假权限 / 假 saveImage,PC 零平台
/// 通道、零网络。覆盖:快路径合成 / 自校验失败→D1(对抗样本=「image 半段
/// 拦腰截断、video 尾与 XMP 长度完好」——该形态下输出 image 尾 32B 必不等于
/// 输入尾段;只构造 video 侧畸形的用例对本防线是假绿)/ unpacked 补抓成功 /
/// unpacked 404→D1 / 403·超时外溢 / heic 补抓(含 jpg-only 退化)/ 解包失败
/// →D1 / flm 异常→D1 / 无视频→saveImage(不补抓)/ m4v 退化 / 空间分档
/// (free∈(4×,6×) 走 D1、≥6× 合成、≤4× 中止)/ freeBytes=null 放行 / 进度
/// 映射:首段完成 0.95、补抓恒 0.95、无时刻 >0.95 且无回跳 / 临时清理 /
/// 取消透传(fetch 后取消删临时)/ 同名走 photo_manager(断言不触
/// media_store_plus 入相册)/ 权限拒绝→D1 / 残缺临时不进 D1 / 大小闸门
/// >150MB 直接 D1 / 回落不重入 motion 分流(capable 机回落无二次分流)/
/// 小米 composer 分流(2026-11-16 方案 §6 第二段:步骤 -1 null→flm 回归锚 /
/// supported=false→D1 双落盘 / supported=true→假产物入相册 / oracle=false→
/// D1 / 顺序钉:oracle 先于字节三段,T3 矛盾信号标记)。
/// oplus 分流(2026-11-30 方案 §9-6:realme 桩→oplus generate 被调入相册 /
/// null 桩→flm 回归锚 / generate 抛→D1(catch 文案不回归)/ 产物字节校验
/// 不过→D1(realme 支路无 T3 标记)/ xiaomi+oplus 双注入→xiaomi 胜出(D8))。
library;

import 'dart:convert';
import 'dart:io';

import 'package:archive/archive.dart';
import 'package:dio/dio.dart'
    show CancelToken, DioException, DioExceptionType, RequestOptions, Response;
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/ms_api.dart' show ApiException;
import 'package:ms_app/models/models.dart';
import 'package:ms_app/services/downloads.dart';
import 'package:ms_app/services/media_save.dart';
import 'package:ms_app/services/motion_photo_oplus.dart' show OplusComposer;
import 'package:ms_app/services/motion_photo_save.dart';
import 'package:ms_app/services/motion_photo_vivo.dart'
    show VivoComposer, composeVivoMotionPhotoFile;
import 'package:ms_app/services/motion_photo_xiaomi.dart' show XiaomiComposer;

import '../core/session_restore_log_test.dart' show captureLogs;

Asset _asset(
  String filename, {
  required int size,
  String ct = 'application/zip',
}) => Asset(
  id: 'a-$filename',
  filename: filename,
  sizeBytes: size,
  contentType: ct,
  createdAt: '2026-11-02T00:00:00Z',
);

// ── 字节 fixture(最小 JPEG SOI+尾段确定 / 伪 mp4 ftyp 头 / heic·mov·m4v)──

final _jpg = <int>[0xFF, 0xD8, ...List.generate(64, (i) => i & 0xFF)];
final _mp4 = <int>[
  0, 0, 0, 24, 0x66, 0x74, 0x79, 0x70, // size box + 'ftyp'(守卫 5 强特征)
  ...List.generate(1100, (i) => (i * 7) & 0xFF), // ≥1KB(自校验 minVideoBytes 守卫)
];
final _heic = <int>[
  0,
  0,
  0,
  32,
  0x66,
  0x74,
  0x79,
  0x70,
  0x68,
  0x65,
  0x69,
  0x63,
];
final _mov = <int>[0, 0, 0, 20, 0x66, 0x74, 0x79, 0x70, 0x71, 0x74];
final _m4v = <int>[0, 0, 0, 16, 0x66, 0x74, 0x79, 0x70, 0x4D, 0x34];

/// GContainer+MicroVideo 双标记(flm 默认模板形态;区间一致 → gcontainer)。
String _motionXmp(int videoLen) =>
    '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF rdf:about="" '
    'GCamera:MotionPhoto="1" GCamera:MicroVideo="1" '
    'GCamera:MicroVideoOffset="$videoLen"><Container:Directory>'
    '<Container:Item Item:Semantic="Primary" Item:Mime="image/jpeg"/>'
    '<Container:Item Item:Semantic="MotionPhoto" Item:Mime="video/mp4" '
    'Item:Length="$videoLen"/></Container:Directory></rdf:RDF></x:xmpmeta>';

/// 模拟 flm 产物字节形态:JPEG 骨架(SOI+APP1(XMP)+EOI)+ 输入主图原字节 +
/// 输入视频原字节(尾段/头段确定性成立)。[truncateTail]=对抗样本:image 半段
/// 拦腰截断(去尾 64B),video 尾与 XMP 长度仍完好——自校验必须拦下。
List<int> _motionProduct({
  required List<int> image,
  required List<int> video,
  bool truncateTail = false,
}) {
  final xmp = utf8.encode(_motionXmp(video.length));
  final payload = utf8.encode('http://ns.adobe.com/xap/1.0/\x00') + xmp;
  final app1 = <int>[
    0xFF,
    0xE1,
    (payload.length + 2) >> 8,
    (payload.length + 2) & 0xFF,
    ...payload,
  ];
  final imgPart = truncateTail ? image.sublist(0, image.length - 64) : image;
  return <int>[0xFF, 0xD8, ...app1, 0xFF, 0xD9, ...imgPart, ...video];
}

List<int> _zip(Map<String, List<int>> entries) {
  final arc = Archive();
  entries.forEach((name, bytes) {
    arc.addFile(ArchiveFile(name, bytes.length, bytes));
  });
  return ZipEncoder().encode(arc)!;
}

/// ZIP_STORED 版(zip 长度≈条目原长;补抓空间复检用例按字节数可控)。
List<int> _zipStored(Map<String, List<int>> entries) {
  final arc = Archive();
  entries.forEach((name, bytes) {
    arc.addFile(ArchiveFile(name, bytes.length, bytes)..compress = false);
  });
  return ZipEncoder().encode(arc)!;
}

/// 轮询等待(fire-and-forget 删除落定的窗口)。
Future<bool> _until(bool Function() cond, {int maxMs = 2000}) async {
  final deadline = DateTime.now().add(Duration(milliseconds: maxMs));
  while (DateTime.now().isBefore(deadline)) {
    if (cond()) return true;
    await Future<void>.delayed(const Duration(milliseconds: 5));
  }
  return cond();
}

// ── 假件 ──

class FakeSavers {
  FakeSavers({this.ok = true});
  bool ok;
  final galleryCalls = <GalleryAction>[];
  final downloadsCalls = <File>[];
  PlatformSavers build() => PlatformSavers(
    gallery: (f, a) async {
      galleryCalls.add(a);
      return ok
          ? const SinkOutcome.ok('Pictures/x')
          : const SinkOutcome.fail('gallery fail(模拟)');
    },
    downloads: (f) async {
      downloadsCalls.add(f);
      return ok
          ? const SinkOutcome.ok('Download/浣花视界/x')
          : const SinkOutcome.fail('downloads fail(模拟)');
    },
    share: (f) async => const SinkOutcome.ok('已弹出分享面板'),
  );
}

/// 假 IO 束:link 记录 (filename, variant) 并可注入 variant 轨错误;fetch 按
/// savePath 是否含 `_unpacked` 分原始档/补抓档字节,可注入错误(先写残缺
/// 半截再抛,复刻现状「残缺临时保留」暴露面);独占 tempRoot 供残留断言。
class FakeIo {
  FakeIo({this.free = 1 << 40, this.originalBytes, this.refetchBytes});

  int? free; // null → freeBytes 返回 null(unknown 语义)
  List<int>? originalBytes;
  List<int>? refetchBytes;
  Object? linkError; // variant='unpacked' 的 link 抛出
  Object? fetchError; // 原始档轨 fetch 抛出(写残缺半截后)
  Object? refetchFetchError; // 补抓轨 fetch 抛出(404=D1;403/超时=外溢)
  bool cancelAfterFetch = false;
  final links = <(String, String?)>[];
  final fetchPaths = <String>[];
  final toasts = <String>[];
  Directory? _root;

  Future<Directory> get root async =>
      _root ??= await Directory.systemTemp.createTemp('motion_save_test');

  DownloadIo bundle(FakeSavers savers) => DownloadIo(
    link: (a, {variant}) async {
      links.add((a.filename, variant));
      if (variant != null && linkError != null) throw linkError!;
      return 'http://presigned/${variant ?? 'orig'}/${a.filename}';
    },
    fetch:
        ({
          required url,
          required savePath,
          required totalBytes,
          required onProgress,
          required token,
        }) async {
          fetchPaths.add(savePath);
          final f = File(savePath);
          final isRefetch = savePath.contains('_unpacked');
          final err = isRefetch ? refetchFetchError : fetchError;
          if (err != null) {
            await f.writeAsBytes(const [1, 2, 3]); // 残缺半截
            throw err;
          }
          final bytes = (isRefetch ? refetchBytes : originalBytes) ?? const [1];
          await f.writeAsBytes(bytes);
          // 多帧进度(25%/60%/100% 的 doneBytes 序列,复刻 dio onReceiveProgress
          // 真实多拍——单帧序列会让「无任何时刻 >0.95 且无回跳」断言近乎恒真);
          // contentLength 透传真实字节长(dio 语义取响应 Content-Length,
          // 与资产 sizeBytes 可不同——补抓段空间复检即按此取数)
          for (final frac in const [0.25, 0.6, 1.0]) {
            onProgress((bytes.length * frac).round(), bytes.length);
          }
          if (cancelAfterFetch) token.cancel('用户取消');
          return f;
        },
    freeBytes: (_) async => free,
    tempRoot: () => root,
    savers: savers.build(),
    toast: toasts.add,
  );

  Future<void> dispose() async {
    final r = _root;
    if (r != null) {
      try {
        await r.delete(recursive: true);
      } catch (_) {}
    }
  }
}

/// 假 flm(generate 注入束):按输入 image/video 构造产物(可选对抗样本);
/// 产物落在 io 独占 root 内,成功路径清理后应一并消失。
class FakeGenerate {
  FakeGenerate({this.truncateTail = false, this.boom = false});
  final bool truncateTail;
  final bool boom;
  final calls = <String>[];
  int _seq = 0;

  Future<String> call({
    required String imagePath,
    required String videoPath,
    Directory? root,
  }) async {
    calls.add('$imagePath+$videoPath');
    if (boom) throw StateError('flm boom(模拟)');
    final image = await File(imagePath).readAsBytes();
    final video = await File(videoPath).readAsBytes();
    final out = File('${root!.path}/MVIMG_${_seq++}_MP.jpg');
    await out.writeAsBytes(
      _motionProduct(image: image, video: video, truncateTail: truncateTail),
    );
    return out.path;
  }
}

/// supported=true 的小米 composer 假件(§4.5 步骤 -1 注入缝):generate/
/// verifyProduct 显式注入,编排层 xiaomi.generate 优先于 flm 注入参。
XiaomiComposer xiaomiSupported({
  required Future<String> Function({
    required String imagePath,
    required String videoPath,
  })
  gen,
  required Future<bool> Function(String productPath) verify,
}) =>
    () async => (supported: true, generate: gen, verifyProduct: verify);

/// supported=true 的 oplus composer 假件(§5.3 步骤 -1.5 注入缝,2026-11-30
/// 方案 §9-6):generate 显式注入(realme 无需 SDK oracle,编排层字节三段校验
/// 自动兜底),编排层选择链第二位优先于 flm 注入参。
OplusComposer oplusSupported({
  required Future<String> Function({
    required String imagePath,
    required String videoPath,
  })
  gen,
}) =>
    () async => (supported: true, generate: gen);

/// supported=true 的 vivo composer 假件(步骤 -1.6 注入缝,2026-12-04 方案 A)。
VivoComposer vivoSupported({
  required Future<String> Function({
    required String imagePath,
    required String videoPath,
  })
  gen,
}) =>
    () async => (supported: true, generate: gen);

void main() {
  late FakeIo io;
  late FakeSavers savers;
  final progress = <int>[];
  final saved = <(String, String)>[]; // (path, title)
  var granted = true;
  Object? saveImageError;
  late FakeGenerate generate;

  Future<void> run({
    Asset? withAsset,
    XiaomiComposer? xiaomiComposer,
    OplusComposer? oplusComposer,
    VivoComposer? vivoComposer,
  }) => runMotionPhotoDownload(
    asset:
        withAsset ?? _asset('IMG_0001.livp', size: 1000, ct: 'application/zip'),
    onProgress: progress.add,
    token: CancelToken(),
    io: io.bundle(savers),
    generate: ({required imagePath, required videoPath}) => generate.call(
      imagePath: imagePath,
      videoPath: videoPath,
      root: io._root,
    ),
    // 步骤 -1 桩:null=非 xiaomi(不依赖宿主平台门巧合,Windows/Android
    // 宿主断言一致);经 runDownloadJob 的「回落不重入」用例无此参数,
    // 依赖缺省 probe fail-safe 兜底(见该用例)。
    xiaomiComposer: xiaomiComposer ?? () async => null,
    // 步骤 -1.5 桩:null=非 realme(2026-11-30 方案:直接调用点统一显式
    // 注入,防 PC 宿主真触平台通道;经 runDownloadJob 的用例同上靠 probe 兜底)。
    oplusComposer: oplusComposer ?? () async => null,
    // 步骤 -1.6 桩:null=非 vivo/iqoo(2026-12-04 方案 A)。
    vivoComposer: vivoComposer ?? () async => null,
    ensureGalleryPermission: () async => granted,
    saveImage: (path, title) async {
      if (saveImageError != null) throw saveImageError!;
      saved.add((path, title));
      return null;
    },
  );

  setUp(() async {
    io = FakeIo(
      originalBytes: _zip({'IMG_0001.jpg': _jpg, 'IMG_0001.mp4': _mp4}),
    );
    savers = FakeSavers();
    progress.clear();
    saved.clear();
    granted = true;
    saveImageError = null;
    generate = FakeGenerate();
  });
  tearDown(() => io.dispose());

  group('快路径(jpg+mp4)合成 + 入相册', () {
    test('合成成功:photo_manager 入相册({base}.jpg)、不触 media_store_plus、'
        '不写 Downloads、临时/解包目录/flm 产物全清', () async {
      await run();
      expect(generate.calls, hasLength(1), reason: '解包 jpg+mp4 直合成本地零额外请求');
      expect(io.links.single.$2, isNull, reason: '原始档 link 不带 variant');
      expect(
        saved.single.$2,
        'IMG_0001.jpg',
        reason: 'title 基名 .jpg 结尾(MIME 推断)',
      );
      expect(
        savers.galleryCalls,
        isEmpty,
        reason: '成功路径不走 runSavePlan/gallerySaver',
      );
      expect(
        savers.downloadsCalls,
        isEmpty,
        reason: '合成成功不再写 Downloads 原档(D3);downloads 即 media_store_plus 路',
      );
      expect(io.toasts.single, contains('实况图已存入相册'));
      expect(
        await _until(() => io._root!.listSync().isEmpty),
        isTrue,
        reason: '原档临时+解包目录+flm cache 产物 finally 全清(幂等静默)',
      );
    });

    test('进度映射:整链 [0,0.95]——首段完成报 0.95,无任何时刻 >0.95 且无回跳', () async {
      await run();
      expect(
        progress.length,
        greaterThan(1),
        reason: 'fake 多帧序列(25%/60%/100%),断言在真实多拍上生效',
      );
      expect(
        progress,
        everyElement(lessThanOrEqualTo(950)),
        reason: 'sizeBytes=1000 → 0.95 上界=950',
      );
      expect(progress.last, 950);
      for (var i = 1; i < progress.length; i++) {
        expect(
          progress[i],
          greaterThanOrEqualTo(progress[i - 1]),
          reason: '无回跳',
        );
      }
    });

    test('输入条目校验不过(image 非 SOI / video 非 ftyp)→ D1,不进合成', () async {
      io.originalBytes = _zip({'IMG.jpg': _heic, 'IMG.mp4': _mp4}); // 改名 HEIC
      await run();
      expect(generate.calls, isEmpty);
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('快路径 image SOI 合法但 video 非 ftyp(假 mp4 条目)→ D1,不进合成', () async {
      // 对照上例反侧:image 门过、video 门拦(外部异构 livp 的假 mp4 条目)
      io.originalBytes = _zip({
        'IMG.jpg': _jpg, // FF D8 SOI 合法
        'IMG.mp4': <int>[0, 0, 0, 24, 0x6D, 0x64, 0x61, 0x74], // 'mdat' 非 ftyp
      });
      await run();
      expect(generate.calls, isEmpty);
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('自校验失败→D1(对抗样本:image 半段拦腰截断、video 尾与 XMP 长度完好)', () async {
      generate = FakeGenerate(truncateTail: true);
      await run();
      expect(generate.calls, hasLength(1), reason: 'flm 已产出,自校验拦在入相册前');
      expect(saved, isEmpty, reason: '可疑产物不落盘');
      expect(savers.galleryCalls, [
        GalleryAction.saveLivpPair,
      ], reason: 'D1 收尾:gallery 解包双存');
      expect(
        savers.downloadsCalls,
        hasLength(1),
        reason: 'D1 收尾:原档写 Downloads',
      );
      expect(io.toasts.single, contains('已存入相册'), reason: 'D1 沿用 saveSummary');
    });

    test('flm 异常→D1 收尾(原始档已在手,零额外请求)', () async {
      generate = FakeGenerate(boom: true);
      await run();
      expect(io.links, hasLength(1), reason: '仅原始档一次 link,无补抓');
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('权限拒绝→D1(权限前置显式复刻,不进合成)', () async {
      granted = false;
      await run();
      expect(generate.calls, isEmpty);
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('saveImage 抛错→D1', () async {
      saveImageError = StateError('save boom(模拟)');
      await run();
      expect(saved, isEmpty);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('解包失败(zip 损坏)→ D1 收尾', () async {
      io.originalBytes = const [9, 9, 9, 9];
      await run();
      expect(generate.calls, isEmpty);
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });
  });

  group('无视频 / m4v → D7 静图退化', () {
    test('无视频条目:saveImage 收尾(title=条目名,勿强制 .jpg),不补抓 unpacked', () async {
      io.originalBytes = _zip({'IMG_0001.heic': _heic});
      await run();
      expect(io.links, hasLength(1), reason: '不付 unpacked 请求(原档静图已可用)');
      expect(io.fetchPaths, hasLength(1), reason: '无补抓段');
      expect(saved.single.$2, 'IMG_0001.heic');
      expect(savers.downloadsCalls, isEmpty, reason: '退化即完成,不写 Downloads');
      expect(io.toasts.single, contains('静态帧已存入相册'));
    });

    test('m4v 视频条目:按无视频退化(m4v 不付 unpacked——后端只认 mov/mp4)', () async {
      io.originalBytes = _zip({'IMG.jpg': _jpg, 'IMG.m4v': _m4v});
      await run();
      expect(io.links, hasLength(1));
      expect(saved.single.$2, 'IMG.jpg');
      expect(io.toasts.single, contains('静态帧已存入相册'));
    });
  });

  group('按需补抓 variant=unpacked(heic/mov/png)', () {
    setUp(() {
      io.originalBytes = _zip({'IMG_0001.heic': _heic, 'IMG_0001.mov': _mov});
      io.refetchBytes = _zip({'IMG_0001.jpg': _jpg, 'IMG_0001.mp4': _mp4});
    });

    test('补抓成功:link 带 unpacked、二次解包合成、补抓段进度恒 0.95 无回跳', () async {
      await run();
      expect(io.links.map((l) => l.$2), [
        isNull,
        'unpacked',
      ], reason: '原始档一次(不带 variant)+ 补抓一次(带 unpacked)');
      expect(generate.calls, hasLength(1));
      expect(saved.single.$2, 'IMG_0001.jpg');
      expect(
        progress,
        everyElement(lessThanOrEqualTo(950)),
        reason: '整链上界 0.95(size=1000;首段 fake 多帧 25%/60%/100% 映射)',
      );
      final firstFull = progress.indexOf(950);
      expect(firstFull, greaterThan(0), reason: '首段仅在完成帧才报满 0.95');
      expect(
        progress.skip(firstFull),
        everyElement(equals(950)),
        reason: 'heic 输入:首段完成报 0.95 后,补抓段每拍恒报 0.95 无回跳',
      );
    });

    test('补抓 404(link 层)→ D1 收尾;404 不重派资产亦同路(恒 404 接受)', () async {
      io.linkError = ApiException(404, 'not found');
      await run();
      expect(generate.calls, isEmpty);
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('补抓 404(fetch/presigned 层 DioException badResponse)→ D1', () async {
      // 两层 404 异常形态不同:link 层 ApiException vs 裸 presigned GET 层
      // DioException——判定统一收口 legacy_download.isNotFound
      io.refetchFetchError = DioException(
        type: DioExceptionType.badResponse,
        requestOptions: RequestOptions(path: '/x'),
        response: Response(
          requestOptions: RequestOptions(path: '/x'),
          statusCode: 404,
        ),
      );
      await run();
      expect(generate.calls, isEmpty);
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('补抓 403 / 超时 → 任务失败外溢(残缺临时不进 D1)', () async {
      io.refetchFetchError = DioException(
        type: DioExceptionType.badResponse,
        requestOptions: RequestOptions(path: '/x'),
        response: Response(
          requestOptions: RequestOptions(path: '/x'),
          statusCode: 403,
        ),
      );
      await expectLater(
        run(),
        throwsA(isA<DioException>()),
        reason: '仅 404 走 D1;403/超时/5xx=任务失败外溢',
      );
      expect(savers.galleryCalls, isEmpty, reason: '外溢路径不进 D1 收尾');
      expect(savers.downloadsCalls, isEmpty);
    });

    test('补抓 link 403 → 外溢(ApiException 非 404 不收 D1)', () async {
      io.linkError = ApiException(403, '无权下载');
      await expectLater(run(), throwsA(isA<ApiException>()));
      expect(savers.galleryCalls, isEmpty);
    });

    test('补抓 5xx(badResponse 500)→ 任务失败外溢(残缺临时不进 D1)', () async {
      io.refetchFetchError = DioException(
        type: DioExceptionType.badResponse,
        requestOptions: RequestOptions(path: '/x'),
        response: Response(
          requestOptions: RequestOptions(path: '/x'),
          statusCode: 500,
        ),
      );
      await expectLater(
        run(),
        throwsA(isA<DioException>()),
        reason: '仅 404 走 D1;5xx 与 403/超时同义=任务失败外溢',
      );
      expect(savers.galleryCalls, isEmpty, reason: '外溢路径不进 D1 收尾');
      expect(savers.downloadsCalls, isEmpty);
    });

    test('补抓解包失败(zip 损坏)→ D1', () async {
      io.refetchBytes = const [7, 7, 7];
      await run();
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('补抓后「仅 jpg 的 zip」(mov 转码失败降级)→ 静图退化', () async {
      io.refetchBytes = _zip({'IMG_0001.jpg': _jpg});
      await run();
      expect(generate.calls, isEmpty);
      expect(saved.single.$2, 'IMG_0001.jpg');
      expect(io.toasts.single, contains('静态帧已存入相册'));
    });

    test('补抓档落地后剩余空间不足 → D1(Content-Length 复检)', () async {
      // free=6001 先过 6× 合成闸(gate1),补抓 len 复检按 4× 补抓档估——
      // refetch mp4 加大到 ~2KB,4× zip 远超 free → 放弃合成走 D1
      final bigMp4 = <int>[
        0x66,
        0x74,
        0x79,
        0x70,
        ...List.generate(2048, (i) => (i * 3) & 0xFF),
      ];
      io.refetchBytes = _zipStored({
        'IMG_0001.jpg': _jpg,
        'IMG_0001.mp4': bigMp4,
      });
      io.free = 6001;
      await run();
      expect(generate.calls, isEmpty);
      expect(savers.downloadsCalls, hasLength(1), reason: 'D1 收尾');
    });
  });

  group('步骤 0/1 闸门与 D1 回落', () {
    test('大小闸门:>150MB 直接 D1,不进合成链(链接仅一次原始档)', () async {
      final a = _asset('big.livp', size: 151 * 1024 * 1024);
      await run(withAsset: a);
      expect(generate.calls, isEmpty);
      expect(io.links, hasLength(1));
      expect(io.links.single.$2, isNull);
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('空间分档:free∈(4×,6×) 不中止、直接 D1 回落(放弃合成)', () async {
      io.free = 5000; // 4×=4000 过检,6×=6000 不足
      await run();
      expect(generate.calls, isEmpty);
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
      expect(io.toasts.single, contains('已存入相册'), reason: '回落走现状 legacy 全流程');
    });

    test('空间分档:free≥6× 进合成链', () async {
      io.free = 6000;
      await run();
      expect(generate.calls, hasLength(1));
    });

    test('空间分档:free≤4× 中止于预检(现状中止语义,不发任何请求)', () async {
      io.free = 4000; // checkSpace 相等即不足(保守中止)
      await expectLater(
        run(),
        throwsA(
          isA<SaveAbortException>().having(
            (e) => e.message,
            'message',
            contains('空间不足'),
          ),
        ),
      );
      expect(io.links, isEmpty);
      expect(io.fetchPaths, isEmpty);
    });

    test('freeBytes=null(df 失败)沿现状 unknown 语义放行进合成链', () async {
      io.free = null;
      await run();
      expect(generate.calls, hasLength(1));
    });

    test('回落不重入 motion 分流:capable 机回落无二次分流(经 runDownloadJob)', () async {
      io.originalBytes = const [9, 9, 9, 9]; // 非 zip → motion 解包失败 → D1 回落
      var capableCalls = 0;
      await runDownloadJob(
        asset: _asset('IMG_9.livp', size: 1000),
        onProgress: (_) {},
        token: CancelToken(),
        platform: SavePlatform.android,
        io: io.bundle(savers),
        motionCapable: () async {
          capableCalls += 1;
          return true;
        },
      );
      expect(
        capableCalls,
        1,
        reason: 'D1 回落直调 legacy 主体,不经 runDownloadJob 顶部再分流',
      );
      expect(
        io.fetchPaths.length,
        1,
        reason: '解包失败的 D1 收尾复用原始档临时(零二次下载);重入分流会再探测再下载',
      );
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
    });
  });

  group('小米 composer 分流(步骤 -1,2026-11-16 方案 §6 第二段)', () {
    test('composer 返回 null → 照旧 flm 缺省链(回归锚:flm 假件被调)', () async {
      var composerCalls = 0;
      await run(
        xiaomiComposer: () async {
          composerCalls += 1;
          return null;
        },
      );
      expect(composerCalls, 1, reason: '步骤 -1 恰一次 probe');
      expect(generate.calls, hasLength(1), reason: 'null → 一切照旧 flm 缺省');
      expect(saved.single.$2, 'IMG_0001.jpg');
      expect(io.toasts.single, contains('实况图已存入相册'));
    });

    test('supported=false → D1 双落盘(解包双存+Downloads 原档),flm 假件零调用', () async {
      await run(
        xiaomiComposer: () async =>
            (supported: false, generate: null, verifyProduct: null),
      );
      expect(generate.calls, isEmpty, reason: 'MIUI/旧相册不进合成链(D2)');
      expect(savers.galleryCalls, [
        GalleryAction.saveLivpPair,
      ], reason: 'D1 收尾:gallery 解包双存');
      expect(
        savers.downloadsCalls,
        hasLength(1),
        reason: 'D1 收尾:原档写 Downloads',
      );
      expect(saved, isEmpty, reason: '无合成产物入相册');
      expect(io.toasts.single, contains('已存入相册'), reason: '回落走现状 legacy 全流程');
    });

    test('supported=true+假 generate+假 verifyProduct → saveImage 收到假产物路径,'
        'finishOk 文案不变', () async {
      String? fakeProduct;
      await run(
        xiaomiComposer: xiaomiSupported(
          gen: ({required String imagePath, required String videoPath}) async {
            fakeProduct = await generate.call(
              imagePath: imagePath,
              videoPath: videoPath,
              root: io._root,
            );
            return fakeProduct!;
          },
          verify: (_) async => true,
        ),
      );
      expect(
        generate.calls,
        hasLength(1),
        reason: '假 generate 恰一次(产物构造沿用既有假件)',
      );
      expect(
        saved.single.$1,
        fakeProduct,
        reason: 'saveImageWithPath 收到 xiaomi.generate 产物路径',
      );
      expect(saved.single.$2, 'IMG_0001.jpg');
      expect(io.toasts.single, contains('实况图已存入相册'), reason: 'finishOk 文案不变');
      expect(savers.galleryCalls, isEmpty, reason: '成功路径不走 runSavePlan');
      expect(savers.downloadsCalls, isEmpty, reason: '成功路径不写 Downloads');
    });

    test('oracle=false → D1 收尾(reason=小米产物语义校验未过,字节校验未到)', () async {
      final (lines, restore) = captureLogs();
      addTearDown(restore);
      await run(
        xiaomiComposer: xiaomiSupported(
          gen: ({required String imagePath, required String videoPath}) =>
              generate.call(
                imagePath: imagePath,
                videoPath: videoPath,
                root: io._root,
              ),
          verify: (_) async => false,
        ),
      );
      expect(generate.calls, hasLength(1), reason: '产物已合成,oracle 拦在入相册前');
      final d1Lines = lines.where((l) => l.contains('降级 D1')).toList();
      expect(d1Lines, hasLength(1));
      expect(d1Lines.single, contains('小米产物语义校验未过(SDK oracle)'));
      expect(saved, isEmpty);
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('顺序钉:oracle 先于字节三段——oracle 放行同时截断产物尾(字节必败),'
        'D1 reason 含 T3 矛盾信号标记', () async {
      final (lines, restore) = captureLogs();
      addTearDown(restore);
      await run(
        xiaomiComposer: xiaomiSupported(
          gen: ({required String imagePath, required String videoPath}) =>
              generate.call(
                imagePath: imagePath,
                videoPath: videoPath,
                root: io._root,
              ),
          verify: (productPath) async {
            // 副作用法:oracle 返回 true 的同时截断产物文件尾 64B——后跑的
            // 字节三段校验必败;若实现倒序(字节先跑)则字节校验通过、oracle
            // 截尾无从触发本标记,顺序由此钉死(字节校验是真函数非注入件,
            // 调用序断言法不可行)。
            final f = File(productPath);
            final bytes = await f.readAsBytes();
            await f.writeAsBytes(bytes.sublist(0, bytes.length - 64));
            return true;
          },
        ),
      );
      final d1Lines = lines.where((l) => l.contains('降级 D1')).toList();
      expect(d1Lines, hasLength(1), reason: '截尾使字节校验失败 → D1(oracle 已放行)');
      expect(
        d1Lines.single,
        contains('(SDK oracle 已过——字节校验形态分歧,T3 校准点)'),
        reason: 'oracle 先跑才有机会截尾;实现倒序则无标记',
      );
      expect(saved, isEmpty, reason: '可疑产物不落盘');
      expect(savers.downloadsCalls, hasLength(1), reason: 'D1 收尾发生');
    });
  });

  group('oplus 分流(步骤 -1.5,2026-11-30 方案 §9-6)', () {
    test('realme 桩(supported=true)→ oplus generate 被调、flm 位零调用、'
        'saveImage 收到产物路径,finishOk 文案不变', () async {
      String? fakeProduct;
      final oplusFake = FakeGenerate();
      await run(
        oplusComposer: oplusSupported(
          gen: ({required String imagePath, required String videoPath}) async {
            fakeProduct = await oplusFake.call(
              imagePath: imagePath,
              videoPath: videoPath,
              root: io._root,
            );
            return fakeProduct!;
          },
        ),
      );
      expect(
        oplusFake.calls,
        hasLength(1),
        reason: 'oplus 假 generate 恰一次(realme 支路命中选择链第二位)',
      );
      expect(
        generate.calls,
        isEmpty,
        reason: 'oplus?.generate 优先于 flm 注入位,flm 假件零调用',
      );
      expect(
        saved.single.$1,
        fakeProduct,
        reason: 'saveImageWithPath 收到 oplus.generate 产物路径',
      );
      expect(saved.single.$2, 'IMG_0001.jpg', reason: 'title 基名 .jpg 结尾不变');
      expect(io.toasts.single, contains('实况图已存入相册'), reason: 'finishOk 文案不变');
      expect(savers.galleryCalls, isEmpty, reason: '成功路径不走 runSavePlan');
      expect(savers.downloadsCalls, isEmpty, reason: '成功路径不写 Downloads');
    });

    test('null 桩(非 realme)→ flm 缺省生成器回归锚:注入 flm 位假件被调,'
        '行为与既有快路径用例一致', () async {
      await run(); // run 缺省注入 oplusComposer: () async => null
      expect(generate.calls, hasLength(1), reason: 'null → 一切照旧 flm 缺省');
      expect(saved.single.$2, 'IMG_0001.jpg');
      expect(io.toasts.single, contains('实况图已存入相册'));
    });

    test('oplus generate 抛异常 → D1 收尾(既有 catch 文案「flm 合成异常」不回归)', () async {
      final (lines, restore) = captureLogs();
      addTearDown(restore);
      final oplusFake = FakeGenerate(boom: true);
      await run(
        oplusComposer: oplusSupported(
          gen: ({required String imagePath, required String videoPath}) =>
              oplusFake.call(
                imagePath: imagePath,
                videoPath: videoPath,
                root: io._root,
              ),
        ),
      );
      final d1Lines = lines.where((l) => l.contains('降级 D1')).toList();
      expect(d1Lines, hasLength(1), reason: 'D1 收尾恰一次');
      expect(
        d1Lines.single,
        contains('flm 合成异常'),
        reason: '既有 catch 文案不回归(oplus 前缀在 reason/日志可分诊,文案不改)',
      );
      expect(generate.calls, isEmpty, reason: 'oplus 支路不触 flm 注入位');
      expect(saved, isEmpty, reason: '无产物入相册');
      expect(savers.galleryCalls, [
        GalleryAction.saveLivpPair,
      ], reason: 'D1 收尾:runSavePlan 解包双存');
      expect(
        savers.downloadsCalls,
        hasLength(1),
        reason: 'D1 收尾:原档写 Downloads',
      );
    });

    test(
      'oplus 产物字节校验不过(截断字节)→ D1(realme 支路 xiaomiOracle=null,无 T3 标记)',
      () async {
        final (lines, restore) = captureLogs();
        addTearDown(restore);
        final oplusFake = FakeGenerate(truncateTail: true);
        await run(
          oplusComposer: oplusSupported(
            gen: ({required String imagePath, required String videoPath}) =>
                oplusFake.call(
                  imagePath: imagePath,
                  videoPath: videoPath,
                  root: io._root,
                ),
          ),
        );
        final d1Lines = lines.where((l) => l.contains('降级 D1')).toList();
        expect(d1Lines, hasLength(1), reason: 'D1 收尾恰一次');
        expect(d1Lines.single, contains('合成产物自校验失败'));
        expect(
          d1Lines.single,
          isNot(contains('T3')),
          reason:
              'realme 支路 xiaomi.generate 为 null → xiaomiOracle=null,'
              '仅字节三段校验,reason 为既有文案无 T3 标记',
        );
        expect(saved, isEmpty, reason: '可疑产物不落盘');
        expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
        expect(savers.downloadsCalls, hasLength(1));
      },
    );

    test('xiaomi supported 桩与 oplus 桩同时注入 → xiaomi.generate 胜出、'
        'oplus 假件零调用(D8 优先级)', () async {
      final oplusFake = FakeGenerate();
      await run(
        xiaomiComposer: xiaomiSupported(
          gen: ({required String imagePath, required String videoPath}) =>
              generate.call(
                imagePath: imagePath,
                videoPath: videoPath,
                root: io._root,
              ),
          verify: (_) async => true,
        ),
        oplusComposer: oplusSupported(
          gen: ({required String imagePath, required String videoPath}) =>
              oplusFake.call(
                imagePath: imagePath,
                videoPath: videoPath,
                root: io._root,
              ),
        ),
      );
      expect(
        generate.calls,
        hasLength(1),
        reason: 'xiaomi 假 generate 被调(经 flm 假件构造合法产物)',
      );
      expect(
        oplusFake.calls,
        isEmpty,
        reason: 'D8:xiaomi > oplus,链首位命中后 oplus 假件零调用',
      );
      expect(saved.single.$2, 'IMG_0001.jpg');
      expect(io.toasts.single, contains('实况图已存入相册'));
    });
  });

  group('vivo composer 分流(步骤 -1.6,2026-12-04 方案 A)', () {
    /// 真实可解码最小 JPEG(含非 motion XMP,复现 msapp.log flm 失效场景)。
    List<int> jpegWithNonMotionXmp() {
      const xml =
          '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
          '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
          '<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
          'xmp:CreatorTool="Apple Photos"/>'
          '</rdf:RDF></x:xmpmeta>';
      final payload = [
        ...utf8.encode('http://ns.adobe.com/xap/1.0/\x00'),
        ...utf8.encode(xml),
      ];
      final segLen = payload.length + 2;
      return <int>[
        0xFF,
        0xD8,
        0xFF,
        0xE1,
        (segLen >> 8) & 0xFF,
        segLen & 0xFF,
        ...payload,
        0xFF,
        0xDA,
        0x00,
        0x04,
        ...List.filled(40, 0x22),
        0xFF,
        0xD9,
      ];
    }

    test('vivo 真合成器端到端(追加 92B vivoMediaExtInfo + 清理非 motion XMP)→ '
        '自校验通过并入相册,不降级 D1', () async {
      io = FakeIo(
        originalBytes: _zip({
          'IMG_0001.jpg': jpegWithNonMotionXmp(),
          'IMG_0001.mp4': _mp4,
        }),
      );
      await run(
        vivoComposer: vivoSupported(
          gen: ({required imagePath, required videoPath}) =>
              composeVivoMotionPhotoFile(
                imagePath: imagePath,
                videoPath: videoPath,
                outPath: '${io._root!.path}/vivo_out.jpg',
              ),
        ),
      );
      expect(generate.calls, isEmpty, reason: 'vivo 支路不触 flm');
      expect(saved, hasLength(1));
      expect(saved.single.$2, 'IMG_0001.jpg');
      expect(io.toasts.single, contains('实况图已存入相册'));
      expect(savers.galleryCalls, isEmpty);
      expect(savers.downloadsCalls, isEmpty);
    });

    test('vivo generate 抛异常 → D1 收尾(双落盘+Downloads 原档)', () async {
      final (lines, restore) = captureLogs();
      addTearDown(restore);
      final vivoFake = FakeGenerate(boom: true);
      await run(
        vivoComposer: vivoSupported(
          gen: ({required imagePath, required videoPath}) => vivoFake.call(
            imagePath: imagePath,
            videoPath: videoPath,
            root: io._root,
          ),
        ),
      );
      final d1Lines = lines.where((l) => l.contains('降级 D1')).toList();
      expect(d1Lines, hasLength(1));
      expect(d1Lines.single, contains('flm 合成异常'));
      expect(saved, isEmpty);
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('vivo 产物篡改(长度+92 但尾块不对)→ 自校验拦下走 D1', () async {
      io = FakeIo(
        originalBytes: _zip({
          'IMG_0001.jpg': jpegWithNonMotionXmp(),
          'IMG_0001.mp4': _mp4,
        }),
      );
      final (lines, restore) = captureLogs();
      addTearDown(restore);
      await run(
        vivoComposer: vivoSupported(
          gen: ({required imagePath, required videoPath}) async {
            final outPath = '${io._root!.path}/vivo_bad_tail.jpg';
            await composeVivoMotionPhotoFile(
              imagePath: imagePath,
              videoPath: videoPath,
              outPath: outPath,
            );
            final f = File(outPath);
            final b = await f.readAsBytes();
            b[b.length - 1] ^= 0xFF; // 破坏 92B ext box 末字节
            await f.writeAsBytes(b, flush: true);
            return outPath;
          },
        ),
      );
      final d1Lines = lines.where((l) => l.contains('降级 D1')).toList();
      expect(d1Lines, hasLength(1));
      expect(d1Lines.single, contains('合成产物自校验失败'));
      expect(d1Lines.single, contains('video 附加尾块失配'));
      expect(saved, isEmpty);
      expect(savers.galleryCalls, [GalleryAction.saveLivpPair]);
      expect(savers.downloadsCalls, hasLength(1));
    });

    test('优先级 oplus > vivo:双注入时 oplus 胜出且 vivo 零调用', () async {
      final oplusFake = FakeGenerate();
      final vivoFake = FakeGenerate();
      await run(
        oplusComposer: oplusSupported(
          gen: ({required imagePath, required videoPath}) => oplusFake.call(
            imagePath: imagePath,
            videoPath: videoPath,
            root: io._root,
          ),
        ),
        vivoComposer: vivoSupported(
          gen: ({required imagePath, required videoPath}) => vivoFake.call(
            imagePath: imagePath,
            videoPath: videoPath,
            root: io._root,
          ),
        ),
      );
      expect(oplusFake.calls, hasLength(1));
      expect(vivoFake.calls, isEmpty);
      expect(saved.single.$2, 'IMG_0001.jpg');
    });
  });

  group('取消与残缺临时', () {
    test('fetch 后取消:删临时静默返回,不落盘不通知(P2-2)', () async {
      io.cancelAfterFetch = true;
      await run();
      expect(savers.galleryCalls, isEmpty);
      expect(savers.downloadsCalls, isEmpty);
      expect(io.toasts, isEmpty);
      expect(io._root!.listSync(), isEmpty, reason: '临时已补删');
    });

    test('fetch 网络异常(首段)→ 任务失败外溢:残缺临时保留,不进 D1', () async {
      io.fetchError = DioException(
        type: DioExceptionType.connectionError,
        requestOptions: RequestOptions(path: '/x'),
      );
      await expectLater(run(), throwsA(isA<DioException>()));
      expect(savers.galleryCalls, isEmpty, reason: '残缺临时不能进 D1 存相册');
      expect(savers.downloadsCalls, isEmpty);
      expect(
        File(io.fetchPaths.single).existsSync(),
        isTrue,
        reason: '残缺临时对齐现状不删保留(app cache 系统可回收)',
      );
    });
  });
}
