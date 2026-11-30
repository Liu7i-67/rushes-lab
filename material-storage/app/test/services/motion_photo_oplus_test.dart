/// realme Motion Photo 合成器 Dart 侧单测(2026-11-30 方案 §9 测试点 4-5,包 A):
/// probe 五分支全部经注入缝注假件(isAndroidPlatform/fetchDeviceInfo),测试宿主
/// 零平台通道(与 motion_photo_xiaomi_test.dart 同风格;本模块无 SDK 通道,故无
/// invokeSdk 假件,假件签名钉子不适用);generate 封装为临时文件真读真写
/// (Isolate.run 真实跨 isolate),覆盖成功落盘/缺文件失败语义/时间戳取值。
library;

import 'dart:convert' show utf8;
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/services/motion_photo.dart' show extractMotionXmp;
import 'package:ms_app/services/motion_photo_oplus.dart';

import '../core/session_restore_log_test.dart' show captureLogs;

/// 段构造:FF `<marker>` `<len:2B 大端>` `<payload>`。
List<int> _seg(int marker, List<int> payload) {
  final len = payload.length + 2;
  return <int>[0xFF, marker, (len >> 8) & 0xFF, len & 0xFF, ...payload];
}

/// 残留 motion XMP(安卓原拍快路径 jpg 形态,带 PresentationTimestampUs)。
const String _residueXmp =
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description GCamera:MotionPhoto="1" '
    'GCamera:MotionPhotoPresentationTimestampUs="654321"/>'
    '</rdf:RDF></x:xmpmeta>';

const List<int> _xmpApp1Header = <int>[
  0x68, 0x74, 0x74, 0x70, 0x3A, 0x2F, 0x2F, 0x6E, 0x73, 0x2E, 0x61, 0x64, 0x6F,
  0x62, 0x65, 0x2E, 0x63, 0x6F, 0x6D, 0x2F, 0x78, 0x61, 0x70, 0x2F, 0x31, 0x2E,
  0x30, 0x2F, 0x00, // "http://ns.adobe.com/xap/1.0/\0"
];

/// 最小 JPEG fixture:SOI + [残留 motion XMP APP1] + SOS + 熵数据 + EOI。
List<int> _jpegFixture({bool withResidueXmp = false}) {
  final b = BytesBuilder(copy: false);
  b.add(<int>[0xFF, 0xD8]);
  if (withResidueXmp) {
    b.add(_seg(0xE1, <int>[..._xmpApp1Header, ...utf8.encode(_residueXmp)]));
  }
  b.add(<int>[0xFF, 0xDA, 0x00, 0x04]);
  b.add(<int>[0x11, 0x22, 0x33]);
  b.add(<int>[0xFF, 0xD9]);
  return b.toBytes();
}

/// 伪 mp4 fixture:≥1KB,含 ftyp。
List<int> _mp4Fixture() {
  final b = BytesBuilder(copy: false);
  b.add(<int>[0x00, 0x00, 0x00, 0x20]);
  b.add(utf8.encode('ftypisom'));
  while (b.length < 1024) {
    b.addByte(0x5A);
  }
  return b.toBytes();
}

void main() {
  group('defaultOplusComposer(§9-4 probe 五分支)', () {
    test('非 Android → null 且 fetchDeviceInfo 零调用(平台门先于通道)', () async {
      var fetchCalls = 0;
      Future<Map<Object?, Object?>?> fetch() async {
        fetchCalls += 1;
        return {'manufacturer': 'realme'};
      }

      // 测试宿主(VM,非 Android)缺省 gate 即 null;显式非 Android 同样 null
      expect(await defaultOplusComposer()(), isNull);
      expect(
        await defaultOplusComposer(
          isAndroidPlatform: false,
          fetchDeviceInfo: fetch,
        )(),
        isNull,
      );
      expect(fetchCalls, 0, reason: '平台门必须先于 device_info 通道,不白付调用');
    });

    test('device_info 通道异常 → null(意外异常≈今日行为,整体 try/catch 兜)', () async {
      expect(
        await defaultOplusComposer(
          isAndroidPlatform: true,
          fetchDeviceInfo: () async => throw StateError('channel 瞬断(模拟)'),
        )(),
        isNull,
      );
    });

    test(
      'device_info 字段缺失(返回 null / map 缺 manufacturer / 非 String)→ null',
      () async {
        expect(
          await defaultOplusComposer(
            isAndroidPlatform: true,
            fetchDeviceInfo: () async => null,
          )(),
          isNull,
        );
        expect(
          await defaultOplusComposer(
            isAndroidPlatform: true,
            fetchDeviceInfo: () async => {'model': 'RPW110'},
          )(),
          isNull,
          reason: 'map 缺 manufacturer 字段同走 null',
        );
        expect(
          await defaultOplusComposer(
            isAndroidPlatform: true,
            fetchDeviceInfo: () async => {'manufacturer': 123},
          )(),
          isNull,
          reason: 'manufacturer 非 String 同走 null',
        );
      },
    );

    test(
      'realme 命中(REALME/Realme/realme 大小写归一)→ supported=true 且 generate 非空',
      () async {
        for (final m in <String>['realme', 'REALME', 'Realme']) {
          final r = await defaultOplusComposer(
            isAndroidPlatform: true,
            fetchDeviceInfo: () async => {'manufacturer': m, 'model': 'RPW110'},
          )();
          expect(r, isNotNull, reason: 'manufacturer=$m');
          expect(r!.supported, isTrue, reason: 'realme 无需 SDK 探活,命中即 true');
          expect(
            r.generate,
            isNotNull,
            reason: 'supported=true 时 generate 必非空',
          );
        }
      },
    );

    test('非 realme(oppo/xiaomi/google)→ null(照旧 flm,其余品牌零影响)', () async {
      for (final m in <String>['oppo', 'xiaomi', 'google']) {
        expect(
          await defaultOplusComposer(
            isAndroidPlatform: true,
            fetchDeviceInfo: () async => {'manufacturer': m},
          )(),
          isNull,
          reason: 'manufacturer=$m',
        );
      }
    });
  });

  group('composeOplusMotionPhotoFile(§9-5 generate 封装,真读真写)', () {
    late Directory tmp;
    setUp(() async {
      tmp = await Directory.systemTemp.createTemp('oplus_compose_test');
    });
    tearDown(() async {
      try {
        await tmp.delete(recursive: true);
      } catch (_) {}
    });

    test('真读真写 → 返回 outPath 且文件存在;产物喂 extractMotionXmp 可解析', () async {
      final imagePath = '${tmp.path}/i.jpg';
      final videoPath = '${tmp.path}/v.mp4';
      final outPath = '${tmp.path}/out_motion.jpg';
      await File(imagePath).writeAsBytes(_jpegFixture());
      await File(videoPath).writeAsBytes(_mp4Fixture());

      final out = await composeOplusMotionPhotoFile(
        imagePath: imagePath,
        videoPath: videoPath,
        outPath: outPath,
      );
      expect(out, outPath);
      final product = await File(outPath).readAsBytes();
      expect(product.length, greaterThan(0));
      // 互验:头 256KB 喂 App 自有解析内核,video 长度与输入恒一致
      final windowEnd = product.length < 256 * 1024
          ? product.length
          : 256 * 1024;
      final xmp = extractMotionXmp(product.sublist(0, windowEnd));
      expect(xmp, isNotNull);
      expect(xmp!.videoBytes, _mp4Fixture().length);
      expect(product.length - xmp.videoBytes, greaterThan(xmp.xmpEnd));
    });

    test('image 缺失 → 抛 oplus 前缀异常 + ERROR 日志 + 幂等删半成品', () async {
      final outPath = '${tmp.path}/orphan.jpg';
      await File(outPath).writeAsString('orphan'); // 预置半成品占盘
      final (lines, restore) = captureLogs();
      try {
        await expectLater(
          composeOplusMotionPhotoFile(
            imagePath: '${tmp.path}/missing.jpg',
            videoPath: '${tmp.path}/v.mp4',
            outPath: outPath,
          ),
          throwsA(
            isA<Exception>().having(
              (e) => e.toString(),
              'toString',
              contains('oplus 合成失败'),
            ),
          ),
        );
        expect(File(outPath).existsSync(), isFalse, reason: '失败路径删半成品防孤儿占盘');
        final errorLines = lines
            .where((l) => l.contains('[ERROR] [motion]'))
            .toList();
        expect(errorLines, hasLength(1), reason: '失败恰记一条 ERROR');
        expect(errorLines.single, contains('oplus 合成失败'));
      } finally {
        restore();
      }
    });

    test('时间戳:残留 MotionPhoto 时间戳被采用;无残留兜 0(D3)', () async {
      final video = _mp4Fixture();
      // 残留形态:jpg 带 PresentationTimestampUs="654321"(旧 XMP 段被剔除,值被采用)
      final residuePath = '${tmp.path}/residue.jpg';
      await File(residuePath).writeAsBytes(_jpegFixture(withResidueXmp: true));
      final videoPath = '${tmp.path}/v.mp4';
      await File(videoPath).writeAsBytes(video);
      final out1 = await composeOplusMotionPhotoFile(
        imagePath: residuePath,
        videoPath: videoPath,
        outPath: '${tmp.path}/out1.jpg',
      );
      final decoded1 = utf8.decode(
        await File(out1).readAsBytes(),
        allowMalformed: true,
      );
      expect(
        decoded1,
        contains('GCamera:MotionPhotoPresentationTimestampUs="654321"'),
      );

      // 无残留形态(iOS 补抓 unpacked jpg):兜 0,仍可识别
      final plainPath = '${tmp.path}/plain.jpg';
      await File(plainPath).writeAsBytes(_jpegFixture());
      final out2 = await composeOplusMotionPhotoFile(
        imagePath: plainPath,
        videoPath: videoPath,
        outPath: '${tmp.path}/out2.jpg',
      );
      final decoded2 = utf8.decode(
        await File(out2).readAsBytes(),
        allowMalformed: true,
      );
      expect(
        decoded2,
        contains('GCamera:MotionPhotoPresentationTimestampUs="0"'),
      );
      expect(decoded2, isNot(contains('MicroVideo')));
    });
  });
}
