/// realme Motion Photo 纯格式合成层单测(2026-11-30 方案 §9 测试点 1-3,包 A):
/// 全部字节级 fixture,零 IO 零平台通道(PC 可跑)。覆盖:模板三件套/五件套/
/// Container 目录且全文无 MicroVideo/MiCamera(flm XmpMerger.kt 反面教材)、
/// xmlns 布局、XMP<64KB;最小 Exif APP1 字节断言;合成内核字节级阳阴例(无 Exif
/// 插最小 Exif+新 XMP/有 Exif XMP 紧随/旧 motion XMP 整段剔除/ICC 原样/熵数据
/// FF D9 假象尾块不动/阴例四态 throw)+内核互验(头 256KB 喂 extractMotionXmp
/// 命中 gcontainer 且 videoBytes==video.length)。
library;

import 'dart:convert' show utf8;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/services/motion_photo.dart' show extractMotionXmp;
import 'package:ms_app/services/motion_photo_oplus_format.dart';

/// Adobe 标准 XMP APP1 段头(29B 含结尾 \0)。
final _xmpMarker = utf8.encode('http://ns.adobe.com/xap/1.0/\x00');

/// 伪熵数据(内嵌 FF D9 假象——header walk 误越 SOS 即破坏此处)。
const _entropy = <int>[0x11, 0x22, 0x33, 0xAB, 0xFF, 0xD9, 0xCD, 0x44, 0x55];

/// 旧 motion XMP 残留(标准 XMP APP1 头 + 含 GCamera:MicroVideo="1" 的 XMP,
/// flm 产物形态,合成器必须整段剔除)。
const String _oldMotionXmp =
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description GCamera:MicroVideo="1" GCamera:MicroVideoOffset="123456"/>'
    '</rdf:RDF></x:xmpmeta>';

/// 段构造:FF `<marker>` `<len:2B 大端>` `<payload>`(len 含长度字段自身)。
List<int> _seg(int marker, List<int> payload) {
  final len = payload.length + 2;
  return <int>[0xFF, marker, (len >> 8) & 0xFF, len & 0xFF, ...payload];
}

/// 拼接多段字节。
List<int> _concat(Iterable<List<int>> parts) => parts.expand((p) => p).toList();

List<int> _app0Seg() => _seg(0xE0, utf8.encode('JFIF\x00\x01\x02\x00'));

List<int> _exifSeg() => _seg(0xE1, utf8.encode('Exif\x00\x00camera-exif'));

List<int> _oldXmpSeg() =>
    _seg(0xE1, <int>[..._xmpMarker, ...utf8.encode(_oldMotionXmp)]);

List<int> _iccSeg() => _seg(0xE2, utf8.encode('ICC_PROFILE\x00${'w' * 24}'));

/// 最小 JPEG fixture:SOI + [segments...] + SOS + 伪熵(FF D9 假象)+ EOI。
List<int> _jpegFixture(List<List<int>> segments) {
  final b = BytesBuilder(copy: false);
  b.add(const <int>[0xFF, 0xD8]); // SOI
  segments.forEach(b.add);
  b.add(const <int>[0xFF, 0xDA, 0x00, 0x08]); // SOS(段长字段属尾部块)
  b.add(_entropy);
  b.add(const <int>[0xFF, 0xD9]); // 真 EOI
  return b.toBytes();
}

/// 伪 mp4 fixture:任意 4 字节(box size)+ 'ftyp' + 填充,≥1KB。
List<int> _mp4Fixture([int length = 2048]) => _concat(<List<int>>[
  const <int>[0x00, 0x00, 0x00, 0x20],
  utf8.encode('ftypisom'),
  List.filled(length - 12, 0x5A),
]);

/// 期望的新 XMP APP1 段字节(镜像 lib 侧算式:29B marker + XMP + '\n' + 2)。
List<int> _expectedXmpApp1(int videoLength, int ts) {
  final payload = utf8.encode(
    buildOplusMotionXmp(videoLength: videoLength, presentationTimestampUs: ts),
  );
  final segLen = _xmpMarker.length + payload.length + 1 + 2;
  return _concat(<List<int>>[
    <int>[0xFF, 0xE1, (segLen >> 8) & 0xFF, segLen & 0xFF],
    _xmpMarker,
    payload,
    const <int>[0x0A],
  ]);
}

/// 内核调用简写(缺省时间戳 123456)。
Uint8List _compose(List<int> image, List<int> video, [int ts = 123456]) =>
    composeOplusMotionPhotoBytes(
      image: image,
      video: video,
      presentationTimestampUs: ts,
    );

/// 容错 UTF-8 解码(XMP/标记均为 ASCII,熵数据乱码无害)。
String _dec(List<int> b) => utf8.decode(b, allowMalformed: true);

void main() {
  const ts = 123456;

  group('buildOplusMotionXmp(§9-1 模板)', () {
    test('三件套+五件套+Container 目录(值随参插值)、全文无 MicroVideo/MiCamera、'
        '<x:xmpmeta 边界(尾部 \\n 由 APP1 组装补)', () {
      final xmp = buildOplusMotionXmp(
        videoLength: 2048,
        presentationTimestampUs: ts,
      );
      const substrings = <String>[
        'GCamera:MotionPhoto="1"',
        'GCamera:MotionPhotoVersion="1"',
        'GCamera:MotionPhotoPresentationTimestampUs="123456"',
        'OpCamera:MotionPhotoOwner="oplus"',
        'OpCamera:MotionPhotoPrimaryPresentationTimestampUs="123456"',
        'OpCamera:OLivePhotoVersion="2"',
        'OpCamera:VideoLength="2048"',
        'xmlns:OpCamera="http://ns.oplus.com/photos/1.0/camera/"',
        'Item:Mime="image/jpeg" Item:Semantic="Primary" Item:Length="0"',
        'Item:Padding="0"',
        'Item:Mime="video/mp4" Item:Semantic="MotionPhoto" Item:Length="2048"',
      ];
      for (final s in substrings) {
        expect(xmp, contains(s));
      }
      expect(xmp, isNot(contains('MicroVideo')), reason: '根因 #1');
      expect(xmp, isNot(contains('MiCamera')), reason: '根因 #3');
      expect(xmp.startsWith('<x:xmpmeta'), isTrue);
      expect(xmp.endsWith('</x:xmpmeta>'), isTrue);
    });

    test('xmlns 布局:xmlns:rdf 在 rdf:RDF 行;四 xmlns 在 rdf:Description 行', () {
      final lines = buildOplusMotionXmp(
        videoLength: 1024,
        presentationTimestampUs: 0,
      ).split('\n');
      final rdfLine = lines.singleWhere((l) => l.contains('<rdf:RDF'));
      expect(
        rdfLine,
        contains('xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"'),
      );
      final descIdx = lines.indexWhere((l) => l.contains('<rdf:Description'));
      final attrIdx = lines.indexWhere((l) => l.contains('MotionPhoto="'));
      expect(descIdx, greaterThanOrEqualTo(0));
      expect(attrIdx, greaterThan(descIdx));
      const xmlns = <String>[
        'xmlns:GCamera="http://ns.google.com/photos/1.0/camera/"',
        'xmlns:OpCamera="http://ns.oplus.com/photos/1.0/camera/"',
        'xmlns:Container="http://ns.google.com/photos/1.0/container/"',
        'xmlns:Item="http://ns.google.com/photos/1.0/container/item/"',
      ];
      for (final ns in xmlns) {
        final i = lines.indexWhere((l) => l.contains(ns));
        expect(i, greaterThan(descIdx), reason: '$ns 须在 rdf:Description 之后');
        expect(i, lessThan(attrIdx), reason: '$ns 须在 Description 属性区之前');
      }
    });

    test('XMP 总长 <64KB(APP1 上限;大值视频长度/时间戳仍满足)', () {
      final big = utf8.encode(
        buildOplusMotionXmp(
          videoLength: 150 * 1024 * 1024,
          presentationTimestampUs: 4000000000,
        ),
      );
      expect(big.length, lessThan(64 * 1024));
      final small = utf8.encode(
        buildOplusMotionXmp(videoLength: 2048, presentationTimestampUs: ts),
      );
      expect(small.length, lessThan(64 * 1024));
    });
  });

  group('kOplusMinimalExifApp1(§9-2 最小 Exif APP1)', () {
    test('FF E1 开头 / 含 Exif\\0\\0 / 含 oplus_8388608\\0 / 段长字段自洽(len==56)', () {
      expect(kOplusMinimalExifApp1.sublist(0, 2), const <int>[0xFF, 0xE1]);
      final len = (kOplusMinimalExifApp1[2] << 8) | kOplusMinimalExifApp1[3];
      expect(len, kOplusMinimalExifApp1.length - 2, reason: 'len 含长度字段自身');
      expect(len, 56);
      expect(kOplusMinimalExifApp1.sublist(4, 10), utf8.encode('Exif\x00\x00'));
      // UserComment 值(TIFF 起算偏移 26 → 绝对 4+6+26=36)=ASCII\0\0\0+oplus_8388608\0
      final value = kOplusMinimalExifApp1.sublist(36);
      expect(value, hasLength(22));
      expect(_dec(value), 'ASCII\x00\x00\x00oplus_8388608\x00');
    });
  });

  group('composeOplusMotionPhotoBytes(§9-3 合成内核字节级阳阴例)', () {
    test('无 Exif 无 XMP → SOI+最小Exif+新XMP+原段+尾块+video;伪熵 FF D9 假象'
        '不动;videoStart==image+插入段总长;视频逐字节一致;产物无 MicroVideo', () {
      final image = _jpegFixture([_app0Seg(), _iccSeg()]);
      final video = _mp4Fixture();
      final product = _compose(image, video);
      final imageHalf = _concat(<List<int>>[
        const <int>[0xFF, 0xD8],
        kOplusMinimalExifApp1,
        _expectedXmpApp1(video.length, ts),
        image.sublist(2), // APP0+ICC+SOS 尾块(伪熵含 FF D9 假象)原样
      ]);
      final videoStart = product.length - video.length;
      expect(videoStart, imageHalf.length);
      expect(product.sublist(0, videoStart), imageHalf, reason: 'image 半段零漂移');
      expect(product.sublist(videoStart), video, reason: '视频字节逐字节一致');
      expect(_dec(product), isNot(contains('MicroVideo')));
    });

    test('有 Exif → 新 XMP APP1 紧随 Exif;原 Exif 字节原位保留(D4 一字节不动)', () {
      final exifSeg = _exifSeg();
      final video = _mp4Fixture();
      final product = _compose(_jpegFixture([exifSeg]), video);
      final xmpApp1 = _expectedXmpApp1(video.length, ts);
      expect(product.sublist(2, 2 + exifSeg.length), exifSeg); // 原 Exif 原位
      final xmpAt = 2 + exifSeg.length;
      expect(product.sublist(xmpAt, xmpAt + xmpApp1.length), xmpApp1); // 紧随
      final videoStart = product.length - video.length;
      expect(videoStart, xmpAt + xmpApp1.length + 4 + _entropy.length + 2);
    });

    test('旧 motion XMP(含 MicroVideo 残留)→ 整段剔除、产物无 MicroVideo', () {
      final oldSeg = _oldXmpSeg();
      final video = _mp4Fixture();
      final image = _jpegFixture([oldSeg]);
      expect(_dec(image), contains('MicroVideo'), reason: 'fixture 自检:确含残留');
      final product = _compose(image, video);
      expect(_dec(product), isNot(contains('MicroVideo')));
      expect(
        product,
        _concat(<List<int>>[
          const <int>[0xFF, 0xD8],
          kOplusMinimalExifApp1,
          _expectedXmpApp1(video.length, ts),
          image.sublist(2 + oldSeg.length), // 仅剩 SOS 尾块
          video,
        ]),
        reason: '剔除段恰为旧 XMP APP1',
      );
    });

    test('APP0+Exif+旧XMP+ICC 齐发 → 旧XMP 剔除、Exif 原位、新XMP 紧随、ICC 原样', () {
      final segs = [_app0Seg(), _exifSeg(), _oldXmpSeg(), _iccSeg()];
      final video = _mp4Fixture();
      final image = _jpegFixture(segs);
      final product = _compose(image, video);
      final tailStart = image.length - (4 + _entropy.length + 2); // SOS 起点
      expect(
        product,
        _concat(<List<int>>[
          const <int>[0xFF, 0xD8], // SOI
          segs[0], // 原段:APP0
          segs[1], // 原段:Exif 原位
          _expectedXmpApp1(video.length, ts), // 新 XMP 紧随 Exif
          segs[3], // 原段:ICC 后段原样
          image.sublist(tailStart), // SOS 尾块
          video, // 恒贴尾
        ]),
        reason: '段序与字节零漂移,剔除段恰为旧 XMP(segs[2])',
      );
    });

    test('阴例:非 SOI image / 非 ftyp video / video<1KB / 段长越界 → throw', () {
      final goodVideo = _mp4Fixture();
      final badFtyp = _concat(<List<int>>[
        List.filled(4, 0x00),
        utf8.encode('XXXX'),
        List.filled(1024, 0x5A),
      ]);
      final shortFtyp = _concat(<List<int>>[
        const <int>[0x00, 0x00, 0x00, 0x20],
        utf8.encode('ftyp'),
        List.filled(92, 0x5A),
      ]);
      final brokenLen = const [0xFF, 0xD8, 0xFF, 0xE1, 0xFF, 0xFF, 0x01, 0x02];
      final cases = <(String, List<int>, List<int>)>[
        ('image 缺 SOI', const <int>[0x00, 0x01, 0x02], goodVideo),
        ('video[4..8) != ftyp', _jpegFixture(const []), badFtyp),
        ('video < 1KB', _jpegFixture(const []), shortFtyp),
        ('段长越界(0xFFFF 声称)', brokenLen, goodVideo),
      ];
      for (final (label, image, video) in cases) {
        expect(
          () => _compose(image, video),
          throwsA(isA<FormatException>()),
          reason: label,
        );
      }
    });

    test('内核互验:产物头 256KB 喂 extractMotionXmp → gcontainer 命中、'
        'videoBytes==video.length(单标记无 MicroVideo 形态可解析)', () {
      final image = _jpegFixture([_app0Seg(), _oldXmpSeg()]);
      final video = _mp4Fixture();
      final product = _compose(image, video);
      final head = product.length <= 256 * 1024
          ? product
          : product.sublist(0, 256 * 1024);
      final xmp = extractMotionXmp(head);
      expect(xmp, isNotNull, reason: 'App 自有解析内核必须命中(兼容性锚)');
      expect(xmp!.format, 'gcontainer');
      expect(xmp.videoBytes, video.length);
      expect(
        product.length - video.length,
        greaterThan(xmp.xmpEnd),
      ); // 在 XMP 之后
    });
  });
}
