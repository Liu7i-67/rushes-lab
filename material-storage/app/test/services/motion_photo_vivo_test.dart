/// vivo / iQOO(OriginOS)Motion Photo 合成器 Dart 侧单测(2026-12-04 方案 A):
/// probe 分流 + Isolate.run 真读真写封装 + 与 verifyMotionProductWithInputs 的
/// 92B `kVivoMediaExtInfoBox` 校验联动(含防回归锚与篡改拦截)。
library;

import 'dart:convert' show utf8;
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/services/motion_photo.dart' show extractMotionXmp;
import 'package:ms_app/services/motion_photo_verify.dart'
    show verifyMotionProductWithInputs;
import 'package:ms_app/services/motion_photo_vivo.dart';
import 'package:ms_app/services/motion_photo_vivo_format.dart'
    show kVivoMediaExtInfoBox;

import '../core/session_restore_log_test.dart' show captureLogs;

List<int> _seg(int marker, List<int> payload) {
  final len = payload.length + 2;
  return <int>[0xFF, marker, (len >> 8) & 0xFF, len & 0xFF, ...payload];
}

const String _residueXmp =
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description GCamera:MotionPhoto="1" '
    'GCamera:MotionPhotoPresentationTimestampUs="778899"/>'
    '</rdf:RDF></x:xmpmeta>';

final _xmpHeader = utf8.encode('http://ns.adobe.com/xap/1.0/\x00');

List<int> _jpegFixture({bool withResidueXmp = false}) {
  final b = BytesBuilder(copy: false);
  b.add(const <int>[0xFF, 0xD8]);
  b.add(_seg(0xE1, utf8.encode('Exif\x00\x00exif-data')));
  if (withResidueXmp) {
    b.add(_seg(0xE1, <int>[..._xmpHeader, ...utf8.encode(_residueXmp)]));
  }
  b.add(const <int>[0xFF, 0xDA, 0x00, 0x04]);
  b.add(List.filled(48, 0x2A));
  b.add(const <int>[0xFF, 0xD9]);
  return b.toBytes();
}

List<int> _be32(int n) => [
  (n >> 24) & 0xFF,
  (n >> 16) & 0xFF,
  (n >> 8) & 0xFF,
  n & 0xFF,
];

List<int> _box(String type, List<int> payload) => [
  ..._be32(8 + payload.length),
  ...utf8.encode(type),
  ...payload,
];

List<int> _cleanMp4() => [
  ..._box('ftyp', utf8.encode('isom\x00\x00\x02\x00isommp42')),
  ..._box('mdat', List.filled(1400, 0x5A)),
  ..._box('moov', List.filled(64, 0x11)),
];

void main() {
  group('defaultVivoComposer(probe 分流)', () {
    test('非 Android → null 且 fetchDeviceInfo 零调用', () async {
      var calls = 0;
      expect(await defaultVivoComposer()(), isNull);
      expect(
        await defaultVivoComposer(
          isAndroidPlatform: false,
          fetchDeviceInfo: () async {
            calls++;
            return {'manufacturer': 'vivo'};
          },
        )(),
        isNull,
      );
      expect(calls, 0);
    });

    test('device_info 异常 / 字段缺失 / 类型错误 → null', () async {
      expect(
        await defaultVivoComposer(
          isAndroidPlatform: true,
          fetchDeviceInfo: () async => throw StateError('boom'),
        )(),
        isNull,
      );
      for (final raw in <Map<Object?, Object?>?>[
        null,
        {'model': 'V2415A'},
        {'manufacturer': 42},
      ]) {
        expect(
          await defaultVivoComposer(
            isAndroidPlatform: true,
            fetchDeviceInfo: () async => raw,
          )(),
          isNull,
        );
      }
    });

    test('vivo / iQOO 大小写归一命中 → supported=true 且 generate 非空', () async {
      for (final m in const ['vivo', 'VIVO', 'Vivo', 'iqoo', 'iQOO']) {
        final r = await defaultVivoComposer(
          isAndroidPlatform: true,
          fetchDeviceInfo: () async => {'manufacturer': m, 'model': 'V2415A'},
        )();
        expect(r, isNotNull, reason: m);
        expect(r!.supported, isTrue, reason: m);
        expect(r.generate, isNotNull, reason: m);
      }
    });

    test('非 vivo(xiaomi/realme/oppo/google)→ null(其余品牌零影响)', () async {
      for (final m in const ['xiaomi', 'realme', 'oppo', 'oneplus', 'google']) {
        expect(
          await defaultVivoComposer(
            isAndroidPlatform: true,
            fetchDeviceInfo: () async => {'manufacturer': m},
          )(),
          isNull,
          reason: m,
        );
      }
    });
  });

  group('composeVivoMotionPhotoFile(真读真写 + 92B 尾块自校验联动)', () {
    late Directory tmp;
    setUp(() async {
      tmp = await Directory.systemTemp.createTemp('vivo_compose_test');
    });
    tearDown(() async {
      try {
        await tmp.delete(recursive: true);
      } catch (_) {}
    });

    test('非 vivo MP4:追加 92B ext box;带 optionalVideoTail 自校验过、不带则拒', () async {
      final imgFile = File('${tmp.path}/i.jpg');
      final vidFile = File('${tmp.path}/v.mp4');
      final outPath = '${tmp.path}/out_motion.jpg';
      final vidBytes = _cleanMp4();
      await imgFile.writeAsBytes(_jpegFixture());
      await vidFile.writeAsBytes(vidBytes);

      final out = await composeVivoMotionPhotoFile(
        imagePath: imgFile.path,
        videoPath: vidFile.path,
        outPath: outPath,
      );
      expect(out, outPath);
      final product = File(outPath);
      final bytes = await product.readAsBytes();
      final xmp = extractMotionXmp(bytes);
      expect(xmp, isNotNull);
      expect(xmp!.videoBytes, vidBytes.length + 92);

      // 带 vivo 尾块白名单 → 校验通过
      expect(
        await verifyMotionProductWithInputs(
          product: product,
          composeImage: imgFile,
          composeVideo: vidFile,
          optionalVideoTail: kVivoMediaExtInfoBox,
        ),
        isNull,
      );
      // 不带 optionalVideoTail(非 vivo 支路语义)→ 长度+92 必被拦截
      expect(
        await verifyMotionProductWithInputs(
          product: product,
          composeImage: imgFile,
          composeVideo: vidFile,
        ),
        contains('video 长度失配'),
      );
      // 篡改末尾 92B 中任意 1 字节 → 即使长度 +92 也必须拦下
      final tampered = Uint8List.fromList(bytes);
      tampered[tampered.length - 1] ^= 0xFF;
      final tamperedFile = File('${tmp.path}/tampered.jpg');
      await tamperedFile.writeAsBytes(tampered);
      expect(
        await verifyMotionProductWithInputs(
          product: tamperedFile,
          composeImage: imgFile,
          composeVideo: vidFile,
          optionalVideoTail: kVivoMediaExtInfoBox,
        ),
        contains('video 附加尾块失配'),
      );
    });

    test('已有 vivoMediaExtInfo 的 MP4(vivo 原拍快路径):不重复追加且自校验过', () async {
      final imgFile = File('${tmp.path}/i.jpg');
      final vidFile = File('${tmp.path}/v_vivo.mp4');
      final outPath = '${tmp.path}/out_vivo.jpg';
      final vivoVid = [..._cleanMp4(), ...kVivoMediaExtInfoBox];
      await imgFile.writeAsBytes(_jpegFixture(withResidueXmp: true));
      await vidFile.writeAsBytes(vivoVid);

      await composeVivoMotionPhotoFile(
        imagePath: imgFile.path,
        videoPath: vidFile.path,
        outPath: outPath,
      );
      final product = File(outPath);
      final bytes = await product.readAsBytes();
      expect(extractMotionXmp(bytes)?.videoBytes, vivoVid.length);
      expect(
        utf8.decode(bytes, allowMalformed: true),
        contains('GCamera:MotionPhotoPresentationTimestampUs="778899"'),
      );
      expect(
        await verifyMotionProductWithInputs(
          product: product,
          composeImage: imgFile,
          composeVideo: vidFile,
          optionalVideoTail: kVivoMediaExtInfoBox,
        ),
        isNull,
      );
    });

    test('image 缺失 → 抛 vivo 前缀异常 + ERROR 日志 + 幂等删半成品', () async {
      final outPath = '${tmp.path}/orphan.jpg';
      await File(outPath).writeAsString('orphan');
      final (lines, restore) = captureLogs();
      try {
        await expectLater(
          composeVivoMotionPhotoFile(
            imagePath: '${tmp.path}/missing.jpg',
            videoPath: '${tmp.path}/v.mp4',
            outPath: outPath,
          ),
          throwsA(
            isA<Exception>().having(
              (e) => e.toString(),
              'toString',
              contains('vivo 合成失败'),
            ),
          ),
        );
        expect(File(outPath).existsSync(), isFalse);
        final errs = lines
            .where((l) => l.contains('[ERROR] [motion]'))
            .toList();
        expect(errs, hasLength(1));
        expect(errs.single, contains('vivo 合成失败'));
      } finally {
        restore();
      }
    });
  });
}
