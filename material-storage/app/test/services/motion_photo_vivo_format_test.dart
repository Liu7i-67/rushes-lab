/// vivo / iQOO(OriginOS)Motion Photo 纯格式合成层单测(2026-12-04 方案 A):
/// 全部字节级 fixture,零 IO 零平台通道(PC 可跑)。覆盖:
/// 1. 模板:GCamera 三件套 + VCamera 三件套 + Container 目录双 Padding="0" +
///    零 MicroVideo/MiCamera/OpCamera + xmlns 布局 + <64KB;
/// 2. 92B `kVivoMediaExtInfoBox` 字节常量与 live-photo-box#11 实证 hex 逐字节一致;
/// 3. `hasVivoMediaExtInfoBox` 顶层 ISO-BMFF box 遍历(32/64 位 size / 无误扫 mdat);
/// 4. 合成内核阳阴例(非 vivo MP4 追加 92B / 已有 vivoMediaExtInfo 不重加 /
///    非 motion XMP 清理 / 残留 MicroVideo 清理 / Exif 原位 / JFIF 序 / FF FF 填充 /
///    熵数据 FF D9 假象 / 阴例四态 throw) + probeMotionPhoto / extractMotionXmp 互验。
library;

import 'dart:convert' show utf8;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/services/motion_photo.dart'
    show extractMotionXmp, probeMotionPhoto;
import 'package:ms_app/services/motion_photo_vivo_format.dart';

final _xmpMarker = utf8.encode('http://ns.adobe.com/xap/1.0/\x00');

const _entropy = <int>[0x11, 0x22, 0x33, 0xAB, 0xFF, 0xD9, 0xCD, 0x44, 0x55];

const String _oldMotionXmp =
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description GCamera:MicroVideo="1" GCamera:MicroVideoOffset="123456" '
    'OpCamera:MotionPhotoOwner="oplus" MiCamera:XMPMeta="bad"/>'
    '</rdf:RDF></x:xmpmeta>';

/// 普通非 motion XMP(如 iPhone/Photoshop 导出 JPEG,曾触发 flm 原位更新不写
/// GCamera 导致自校验败→D1 降级)。
const String _nonMotionXmp =
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
    'xmp:CreatorTool="Apple Photos"/>'
    '</rdf:RDF></x:xmpmeta>';

List<int> _seg(int marker, List<int> payload) {
  final len = payload.length + 2;
  return <int>[0xFF, marker, (len >> 8) & 0xFF, len & 0xFF, ...payload];
}

List<int> _concat(Iterable<List<int>> parts) => parts.expand((p) => p).toList();

List<int> _be32Bytes(int n) => <int>[
  (n >> 24) & 0xFF,
  (n >> 16) & 0xFF,
  (n >> 8) & 0xFF,
  n & 0xFF,
];

List<int> _mp4Box(String type, List<int> payload) => _concat(<List<int>>[
  _be32Bytes(8 + payload.length),
  utf8.encode(type),
  payload,
]);

List<int> _app0Seg() => _seg(0xE0, utf8.encode('JFIF\x00\x01\x02\x00'));

List<int> _exifSeg() => _seg(0xE1, utf8.encode('Exif\x00\x00camera-exif'));

List<int> _xmpSeg(String xml) =>
    _seg(0xE1, <int>[..._xmpMarker, ...utf8.encode(xml)]);

List<int> _iccSeg() => _seg(0xE2, utf8.encode('ICC_PROFILE\x00${'w' * 24}'));

List<int> _jpegFixture(List<List<int>> segments) {
  final b = BytesBuilder(copy: false);
  b.add(const <int>[0xFF, 0xD8]);
  segments.forEach(b.add);
  b.add(const <int>[0xFF, 0xDA, 0x00, 0x08]);
  b.add(_entropy);
  b.add(const <int>[0xFF, 0xD9]);
  return b.toBytes();
}

/// 合法顶层 ISO-BMFF box 序列(ftyp + mdat + moov,≥1KB,不含 vivoMediaExtInfo)。
List<int> _cleanMp4([int mdatPayload = 1500]) => _concat(<List<int>>[
  _mp4Box('ftyp', utf8.encode('isom\x00\x00\x02\x00isommp42')),
  _mp4Box('mdat', List.filled(mdatPayload, 0x5A)),
  _mp4Box('moov', List.filled(64, 0x11)),
]);

List<int> _expectedXmpApp1(int videoLength, int ts) {
  final payload = utf8.encode(
    buildVivoMotionXmp(videoLength: videoLength, presentationTimestampUs: ts),
  );
  final segLen = _xmpMarker.length + payload.length + 1 + 2;
  return _concat(<List<int>>[
    <int>[0xFF, 0xE1, (segLen >> 8) & 0xFF, segLen & 0xFF],
    _xmpMarker,
    payload,
    const <int>[0x0A],
  ]);
}

String _toHex(List<int> b) =>
    b.map((v) => v.toRadixString(16).padLeft(2, '0')).join();

String _dec(List<int> b) => utf8.decode(b, allowMalformed: true);

void main() {
  const ts = 654321;

  group('buildVivoMotionXmp(模板)', () {
    test('GCamera 三件套 + VCamera 三件套 + Container 目录双 Padding="0"、'
        '全文无 MicroVideo/MiCamera/OpCamera', () {
      final xmp = buildVivoMotionXmp(
        videoLength: 2048,
        presentationTimestampUs: ts,
      );
      const expected = <String>[
        'GCamera:MotionPhoto="1"',
        'GCamera:MotionPhotoVersion="1"',
        'GCamera:MotionPhotoPresentationTimestampUs="654321"',
        'xmlns:VCamera="http://ns.vivo.com/photos/1.0/camera/"',
        'VCamera:VMotionPhotoVersion="1"',
        'VCamera:VMotionPhotoSource="1"',
        'VCamera:VMediaKitVersion="1.0.0.5"',
        'Item:Mime="image/jpeg" Item:Semantic="Primary" Item:Length="0" Item:Padding="0"',
        'Item:Mime="video/mp4" Item:Semantic="MotionPhoto" Item:Length="2048" Item:Padding="0"',
      ];
      for (final s in expected) {
        expect(xmp, contains(s));
      }
      expect(xmp, isNot(contains('MicroVideo')));
      expect(xmp, isNot(contains('MiCamera')));
      expect(xmp, isNot(contains('OpCamera')));
      expect(xmp.startsWith('<x:xmpmeta'), isTrue);
      expect(xmp.endsWith('</x:xmpmeta>'), isTrue);
      expect(utf8.encode(xmp).length, lessThan(64 * 1024));
    });

    test('xmlns 布局:xmlns:rdf 在 rdf:RDF 行;四 xmlns 在 rdf:Description 之后', () {
      final lines = buildVivoMotionXmp(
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
      for (final ns in const <String>[
        'xmlns:GCamera="http://ns.google.com/photos/1.0/camera/"',
        'xmlns:VCamera="http://ns.vivo.com/photos/1.0/camera/"',
        'xmlns:Container="http://ns.google.com/photos/1.0/container/"',
        'xmlns:Item="http://ns.google.com/photos/1.0/container/item/"',
      ]) {
        final i = lines.indexWhere((l) => l.contains(ns));
        expect(i, greaterThan(descIdx), reason: ns);
        expect(i, lessThan(attrIdx), reason: ns);
      }
    });
  });

  group('kVivoMediaExtInfoBox(92 字节顶层 uuid box)', () {
    test('与 live-photo-box#11 实证 92B hex 逐字节一致且内部长度自洽', () {
      expect(kVivoMediaExtInfoBox, hasLength(92));
      const verifiedHex =
          '0000005c757569647669766f4d65646961457874496e666f'
          '7669766f7b7d0000000263616d6572616c62756d210000002f'
          '6d6f74696f6e70686f746f3030303130303030303030303030303030'
          'ffffffff1b2a39485766758493a2b3';
      expect(_toHex(kVivoMediaExtInfoBox), verifiedHex);
    });
  });

  group('hasVivoMediaExtInfoBox(ISO-BMFF 顶层 box 探测)', () {
    test('纯净 MP4 返回 false;含顶层 vivoMediaExtInfo 返回 true', () {
      final clean = _cleanMp4();
      expect(hasVivoMediaExtInfoBox(clean), isFalse);
      final withExt = _concat([clean, kVivoMediaExtInfoBox]);
      expect(hasVivoMediaExtInfoBox(withExt), isTrue);
    });

    test('支持 64 位 largesize box;不误判 mdat 内子串或其它 uuid usertype', () {
      // mdat 内部故意塞入 "vivoMediaExtInfo" 字串,绝不能误命中
      final decoyPayload = _concat([
        utf8.encode('uuidvivoMediaExtInfo'),
        List.filled(1200, 0x33),
      ]);
      final otherUuid = _mp4Box(
        'uuid',
        _concat([utf8.encode('vivoMediaEStream'), List.filled(32, 0x00)]),
      );
      final mp4NoExt = _concat([
        _mp4Box('ftyp', utf8.encode('isom\x00\x00\x02\x00isom')),
        _mp4Box('mdat', decoyPayload),
        otherUuid,
      ]);
      expect(hasVivoMediaExtInfoBox(mp4NoExt), isFalse);

      // 64 位 largesize mdat(size32=1, size64=16+1024) 后跟 vivoMediaExtInfo
      final largeMdat = _concat([
        _be32Bytes(1),
        utf8.encode('mdat'),
        _be32Bytes(0),
        _be32Bytes(16 + 1024),
        List.filled(1024, 0x22),
      ]);
      final mp4Large = _concat([
        _mp4Box('ftyp', utf8.encode('isom\x00\x00\x02\x00isom')),
        largeMdat,
        kVivoMediaExtInfoBox,
      ]);
      expect(hasVivoMediaExtInfoBox(mp4Large), isTrue);
    });

    test('畸形/越界 box 静默返回 false(不抛异常)', () {
      expect(
        hasVivoMediaExtInfoBox(const <int>[0, 0, 0, 3, 1, 2, 3, 4]),
        false,
      );
      expect(
        hasVivoMediaExtInfoBox(const <int>[0x7F, 0, 0, 0, 1, 2, 3, 4]),
        false,
      );
    });
  });

  group('composeVivoMotionPhotoBytes(合成内核字节级阳阴例)', () {
    test(
      '带 Exif + 非 vivo MP4 → 追加 92B ext box,XMP 紧随 Exif,Item:Length=+92',
      () {
        final exif = _exifSeg();
        final icc = _iccSeg();
        final image = _jpegFixture([_app0Seg(), exif, icc]);
        final video = _cleanMp4();
        final res = composeVivoMotionPhotoBytes(
          image: image,
          video: video,
          presentationTimestampUs: ts,
        );
        expect(res.appendedExtInfo, isTrue);
        final finalLen = video.length + kVivoMediaExtInfoBox.length;
        final tailStart = image.length - (4 + _entropy.length + 2);
        expect(
          res.bytes,
          _concat([
            const <int>[0xFF, 0xD8],
            _app0Seg(),
            exif,
            _expectedXmpApp1(finalLen, ts),
            icc,
            image.sublist(tailStart),
            video,
            kVivoMediaExtInfoBox,
          ]),
        );
      },
    );

    test('已有 vivoMediaExtInfo 的 MP4(vivo 原拍快路径)→ 不重复追加', () {
      final image = _jpegFixture([_exifSeg()]);
      final vivoVideo = _concat([_cleanMp4(), kVivoMediaExtInfoBox]);
      final res = composeVivoMotionPhotoBytes(
        image: image,
        video: vivoVideo,
        presentationTimestampUs: ts,
      );
      expect(res.appendedExtInfo, isFalse);
      final xmp = extractMotionXmp(res.bytes);
      expect(xmp, isNotNull);
      expect(xmp!.videoBytes, vivoVideo.length);
      expect(res.bytes.sublist(res.bytes.length - vivoVideo.length), vivoVideo);
    });

    test('非 motion XMP 与旧 MicroVideo XMP 均被整段剔除,彻底规避 flm 失效', () {
      final video = _cleanMp4();
      for (final oldXml in [_nonMotionXmp, _oldMotionXmp]) {
        final image = _jpegFixture([_exifSeg(), _xmpSeg(oldXml)]);
        final res = composeVivoMotionPhotoBytes(
          image: image,
          video: video,
          presentationTimestampUs: ts,
        );
        final text = _dec(res.bytes);
        expect(text, isNot(contains('Apple Photos')));
        expect(text, isNot(contains('MicroVideo')));
        expect(text, isNot(contains('OpCamera')));
        expect(text, isNot(contains('MiCamera')));
        expect(text, contains('VCamera:VMotionPhotoVersion="1"'));
        expect(extractMotionXmp(res.bytes)?.videoBytes, video.length + 92);
      }
    });

    test('无 Exif 时:有 APP0(JFIF) 插在 APP0 之后;无 APP0 插在 SOI 之后', () {
      final video = _cleanMp4();
      final finalLen = video.length + 92;
      final xmpApp1 = _expectedXmpApp1(finalLen, ts);

      final withApp0 = _jpegFixture([_app0Seg(), _iccSeg()]);
      final r1 = composeVivoMotionPhotoBytes(
        image: withApp0,
        video: video,
        presentationTimestampUs: ts,
      );
      final app0 = _app0Seg();
      expect(r1.bytes.sublist(2, 2 + app0.length), app0, reason: 'JFIF 居首');
      expect(
        r1.bytes.sublist(2 + app0.length, 2 + app0.length + xmpApp1.length),
        xmpApp1,
      );

      final bare = _jpegFixture([_iccSeg()]);
      final r2 = composeVivoMotionPhotoBytes(
        image: bare,
        video: video,
        presentationTimestampUs: ts,
      );
      expect(r2.bytes.sublist(2, 2 + xmpApp1.length), xmpApp1);
    });

    test('兼容 ITU-T.81 头部合法 FF FF 填充字节', () {
      final image = _concat([
        const <int>[0xFF, 0xD8],
        const <int>[0xFF, 0xFF], // 填充字节紧贴在 APP1 前
        _exifSeg().sublist(1), // 省略首 FF,形成 FF FF FF E1
        const <int>[0xFF, 0xDA, 0x00, 0x08],
        _entropy,
        const <int>[0xFF, 0xD9],
      ]);
      final video = _cleanMp4();
      final res = composeVivoMotionPhotoBytes(
        image: image,
        video: video,
        presentationTimestampUs: ts,
      );
      expect(extractMotionXmp(res.bytes)?.videoBytes, video.length + 92);
    });

    test('阴例:缺 SOI / 非 ftyp / video<1KB / 段长越界 → throw FormatException', () {
      final goodVideo = _cleanMp4();
      final badFtyp = _concat([
        const <int>[0, 0, 0, 16],
        utf8.encode('XXXX'),
        List.filled(1024, 0x5A),
      ]);
      final shortVideo = _concat([
        const <int>[0, 0, 0, 16],
        utf8.encode('ftyp'),
        List.filled(64, 0x5A),
      ]);
      const brokenLen = <int>[0xFF, 0xD8, 0xFF, 0xE1, 0xFF, 0xFF, 0x01, 0x02];
      for (final (label, img, vid) in <(String, List<int>, List<int>)>[
        ('缺 SOI', const <int>[0x00, 0x01], goodVideo),
        ('非 ftyp', _jpegFixture(const []), badFtyp),
        ('video<1KB', _jpegFixture(const []), shortVideo),
        ('段长越界', brokenLen, goodVideo),
      ]) {
        expect(
          () => composeVivoMotionPhotoBytes(
            image: img,
            video: vid,
            presentationTimestampUs: 0,
          ),
          throwsA(isA<FormatException>()),
          reason: label,
        );
      }
    });

    test('上传侧 probeMotionPhoto 闭环互验:产物可无损拆回主图与含 ext box 的 MP4', () {
      final image = _jpegFixture([
        _app0Seg(),
        _exifSeg(),
        _xmpSeg(_nonMotionXmp),
      ]);
      final video = _cleanMp4();
      final res = composeVivoMotionPhotoBytes(
        image: image,
        video: video,
        presentationTimestampUs: ts,
      );
      final split = probeMotionPhoto(res.bytes);
      expect(split, isNotNull);
      expect(split!.format, 'gcontainer');
      expect(split.video, _concat([video, kVivoMediaExtInfoBox]));
      expect(hasVivoMediaExtInfoBox(split.video), isTrue);
      expect(split.image.sublist(split.image.length - 2), const [0xFF, 0xD9]);
    });
  });
}
