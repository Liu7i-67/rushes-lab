/// vivo / iQOO(OriginOS)专用 Motion Photo 纯格式合成层(2026-12-04 方案 A)。
///
/// 产物 = **纯 Google MotionPhoto v1 标准形态 + vivo 两项必需补丁**(零
/// MicroVideo、零 MiCamera、零 OpCamera):
/// 1. XMP 含标准 `GCamera:MotionPhoto` 三件套 + `Container:Directory` +
///    **vivo 私有 `VCamera` 三件套**(`VMotionPhotoVersion="1"` /
///    `VMotionPhotoSource="1"` / `VMediaKitVersion="1.0.0.5"`,三者必须同时出现,
///    缺任意一个 vivo 相册即当普通静图,见 lucky0523 坑 8 真机实证);
/// 2. 非 vivo 源视频(如 iPhone livp 经后端 unpacked 转码的纯净 H.264 MP4)末尾
///    追加 92 字节顶层 ISO-BMFF `uuid` box(`vivoMediaExtInfo`,空 JSON `{}` +
///    `cameralbum!` + 28B 固定 ID `motionphoto00010000000000000` + magic),并把
///    `Item:Length` 同步包含该 92 字节(live-photo-box#11 X300 Ultra 实证);
///    若输入 MP4 顶层已含 `uuid vivoMediaExtInfo`(如 vivo 原拍快路径)则原样保留
///    不重复追加。
///
/// 本件为**纯函数层(零 IO、零平台通道)**:PC 可字节级单测;生产入口走
/// motion_photo_vivo.dart 的 Isolate.run 封装(主 isolate 禁直调大数据)。
library;

import 'dart:convert' show utf8;
import 'dart:typed_data';

/// 92 字节顶层 ISO-BMFF `uuid` box(`vivoMediaExtInfo`),追加于非 vivo 源 MP4 末尾:
/// - `0000005c` (92B) + `"uuid"` + `"vivoMediaExtInfo"`(16B)
/// - `"vivo"`(4B) + `"{}"`(2B) + `00000002`(JSON 长度)
/// - `"cameralbum!"`(11B) + `0000002f`(47B=4+28+4+11)
/// - `"motionphoto00010000000000000"`(28B 固定 ID)
/// - `ffffffff`(4B) + `1b2a39485766758493a2b3`(11B magic)
/// 合法 ISO/IEC 14496-12 顶层扩展 box,对 Android/iOS/FFmpeg 播放器零副作用。
const List<int> kVivoMediaExtInfoBox = <int>[
  0x00, 0x00, 0x00, 0x5C, // box size = 92
  0x75, 0x75, 0x69, 0x64, // "uuid"
  0x76, 0x69, 0x76, 0x6F, 0x4D, 0x65, 0x64, 0x69, // "vivoMedi"
  0x61, 0x45, 0x78, 0x74, 0x49, 0x6E, 0x66, 0x6F, // "aExtInfo"
  0x76, 0x69, 0x76, 0x6F, // "vivo"
  0x7B, 0x7D, // "{}"
  0x00, 0x00, 0x00, 0x02, // JSON length = 2
  0x63,
  0x61,
  0x6D,
  0x65,
  0x72,
  0x61,
  0x6C,
  0x62,
  0x75,
  0x6D,
  0x21, // "cameralbum!"
  0x00, 0x00, 0x00, 0x2F, // footer record length = 47
  0x6D,
  0x6F,
  0x74,
  0x69,
  0x6F,
  0x6E,
  0x70,
  0x68,
  0x6F,
  0x74,
  0x6F, // "motionphoto"
  0x30, 0x30, 0x30, 0x31, 0x30, 0x30, 0x30, 0x30, 0x30, 0x30, 0x30, 0x30,
  0x30, 0x30, 0x30, 0x30, 0x30, // "00010000000000000" (共 28B)
  0xFF, 0xFF, 0xFF, 0xFF, // 4B 0xFF
  0x1B, 0x2A, 0x39, 0x48, 0x57, 0x66, 0x75, 0x84, 0x93, 0xA2, 0xB3, // 11B magic
];

/// Adobe 标准 XMP 段头(29B 含结尾 \0)。
final Uint8List _xmpMarker = utf8.encode('http://ns.adobe.com/xap/1.0/\x00');

/// Exif APP1 payload 起始特征("Exif\0\0")。
const List<int> _exifMarker = <int>[0x45, 0x78, 0x69, 0x66, 0x00, 0x00];

/// MP4 ftyp box 特征(video[4..8)=='ftyp')。
const List<int> _ftypMarker = <int>[0x66, 0x74, 0x79, 0x70];

/// ISO-BMFF `uuid` box 类型与 vivoMediaExtInfo 16B usertype。
const List<int> _uuidType = <int>[0x75, 0x75, 0x69, 0x64];
const List<int> _vivoExtUserType = <int>[
  0x76,
  0x69,
  0x76,
  0x6F,
  0x4D,
  0x65,
  0x64,
  0x69,
  0x61,
  0x45,
  0x78,
  0x74,
  0x49,
  0x6E,
  0x66,
  0x6F,
];

/// 视频最小字节数(对齐 motion_photo.dart `minVideoBytes`)。
const int _minVideoBytes = 1024;

/// 检查 MP4 顶层 box 序列是否已包含 `uuid` (`vivoMediaExtInfo`)。
///
/// 仅遍历合法顶层 ISO-BMFF box(支持 32 位 size / size==1 的 64 位 largesize /
/// size==0 延伸至 EOF),绝不做全文子串误扫;遇畸形/越界 box 静默止步返回 false。
bool hasVivoMediaExtInfoBox(List<int> video) {
  var offset = 0;
  final len = video.length;
  while (offset + 8 <= len) {
    final size32 = _be32(video, offset);
    final int headerSize;
    final int boxSize;
    if (size32 == 0) {
      headerSize = 8;
      boxSize = len - offset;
    } else if (size32 == 1) {
      if (offset + 16 > len) return false;
      final hi = _be32(video, offset + 8);
      final lo = _be32(video, offset + 12);
      // 超过 2^52 / 有符号 63 位上限或小于 16 视为非法(Dart int 安全域防溢出)
      if (hi > 0x001F_FFFF) return false;
      headerSize = 16;
      boxSize = (hi << 32) | lo;
    } else if (size32 < 8) {
      return false;
    } else {
      headerSize = 8;
      boxSize = size32;
    }
    if (boxSize < headerSize || boxSize > len - offset) return false;
    if (_prefixAt(video, offset + 4, _uuidType) &&
        boxSize >= headerSize + 16 &&
        _prefixAt(video, offset + headerSize, _vivoExtUserType)) {
      return true;
    }
    offset += boxSize;
  }
  return false;
}

/// vivo 产物 XMP 字符串(纯 MotionPhoto 三件套 + VCamera 三件套 + Container 目录,
/// **全文不得出现 MicroVideo / MiCamera / OpCamera**)。
/// 布局铁律:`xmlns:rdf` 在 `<rdf:RDF>` 上,`GCamera`/`VCamera`/`Container`/`Item`
/// 四个 `xmlns` 在 `<rdf:Description>` 上;两个 `Container:Item` 均写 `Item:Padding="0"`
/// (规避 exiftool ≤13.50 单 Padding 标量解引用崩溃)。
String buildVivoMotionXmp({
  required int videoLength,
  required int presentationTimestampUs,
}) {
  return '''<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 5.1.0-jc003">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
    <rdf:Description rdf:about=""
        xmlns:GCamera="http://ns.google.com/photos/1.0/camera/"
        xmlns:VCamera="http://ns.vivo.com/photos/1.0/camera/"
        xmlns:Container="http://ns.google.com/photos/1.0/container/"
        xmlns:Item="http://ns.google.com/photos/1.0/container/item/"
      GCamera:MotionPhoto="1"
      GCamera:MotionPhotoVersion="1"
      GCamera:MotionPhotoPresentationTimestampUs="$presentationTimestampUs"
      VCamera:VMotionPhotoVersion="1"
      VCamera:VMotionPhotoSource="1"
      VCamera:VMediaKitVersion="1.0.0.5">
      <Container:Directory>
        <rdf:Seq>
          <rdf:li rdf:parseType="Resource">
            <Container:Item Item:Mime="image/jpeg" Item:Semantic="Primary" Item:Length="0" Item:Padding="0"/>
          </rdf:li>
          <rdf:li rdf:parseType="Resource">
            <Container:Item Item:Mime="video/mp4" Item:Semantic="MotionPhoto" Item:Length="$videoLength" Item:Padding="0"/>
          </rdf:li>
        </rdf:Seq>
      </Container:Directory>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>''';
}

/// 合成内核(纯字节零 IO;主 isolate 禁直调大数据,生产走 motion_photo_vivo.dart
/// 的 Isolate.run 封装):
/// 1. 断言 image 以 FF D8 开头、video[4..8)=='ftyp'、video>=1KB → 违者 throw;
/// 2. 遍历 image 头部段(SOI 后逐段推进,兼容 ITU-T.81 合法 FF 填充字节;遇 SOS
///    FF DA 或 EOI FF D9 即止,其后全作尾部块原样保留);
/// 3. 剔除全部旧 Adobe XMP APP1(同时清掉非 motion XMP 与残留 MicroVideo/OpCamera);
/// 4. 检测 video 顶层 box 是否已含 `vivoMediaExtInfo`:无则追加 92B 常量 box,
///    `finalVideoLen = video.length + (appendExt ? 92 : 0)`;
/// 5. 新 XMP APP1 插入位置:有 Exif APP1 → 紧随首个 Exif 之后(原 Exif 一字节不动);
///    无 Exif 但首段为 APP0(JFIF) → 紧随 APP0 之后;否则紧随 SOI;
/// 6. 尾部紧贴最终 video 字节(倒推法与累加法恒一致)。
({Uint8List bytes, bool appendedExtInfo}) composeVivoMotionPhotoBytes({
  required List<int> image,
  required List<int> video,
  required int presentationTimestampUs,
}) {
  if (image.length < 2 || image[0] != 0xFF || image[1] != 0xD8) {
    throw const FormatException('vivo 合成:image 非 JPEG(缺 SOI)');
  }
  if (video.length < _minVideoBytes) {
    throw FormatException('vivo 合成:video 过短(${video.length}B < 1KB)');
  }
  if (!_prefixAt(video, 4, _ftypMarker)) {
    throw const FormatException('vivo 合成:video 非 mp4(缺 ftyp)');
  }

  final segments = <_JpegSegment>[];
  var i = 2;
  var tailStart = -1;
  while (i < image.length) {
    if (image[i] != 0xFF) {
      throw FormatException('vivo 合成:段标记非法(偏移 $i 非 FF)');
    }
    final markerStart = i;
    // ITU-T.81 B.1.1.2:任意标记前可带连续 0xFF 填充字节
    while (i < image.length && image[i] == 0xFF) {
      i++;
    }
    if (i >= image.length) {
      throw const FormatException('vivo 合成:段标记截断');
    }
    final marker = image[i];
    if (marker == 0xDA || marker == 0xD9) {
      // SOS 或 EOI:连同该标记起始一并作为尾部块原样保留
      tailStart = markerStart;
      break;
    }
    if (marker == 0x00) {
      throw const FormatException('vivo 合成:段标记非法(0x00)');
    }
    if (marker == 0x01 || (marker >= 0xD0 && marker <= 0xD8)) {
      throw FormatException(
        'vivo 合成:头部出现非法独立标记(0x${marker.toRadixString(16)})',
      );
    }
    if (i + 3 > image.length) {
      throw const FormatException('vivo 合成:段长字段截断');
    }
    final segLen = (image[i + 1] << 8) | image[i + 2];
    if (segLen < 2) {
      throw FormatException('vivo 合成:段长非法($segLen < 2)');
    }
    final segEnd = i + 1 + segLen;
    if (segEnd > image.length) {
      throw FormatException('vivo 合成:段越界/截断(需 $segEnd > ${image.length})');
    }
    segments.add(_JpegSegment(marker, image.sublist(i + 3, segEnd)));
    i = segEnd;
  }
  if (tailStart < 0) tailStart = image.length;
  final tail = image.sublist(tailStart);

  final kept = segments
      .where((s) => !(s.marker == 0xE1 && _prefixAt(s.payload, 0, _xmpMarker)))
      .toList();

  final appendExt = !hasVivoMediaExtInfoBox(video);
  final finalVideoLen =
      video.length + (appendExt ? kVivoMediaExtInfoBox.length : 0);
  final xmpApp1 = _buildXmpApp1(
    buildVivoMotionXmp(
      videoLength: finalVideoLen,
      presentationTimestampUs: presentationTimestampUs,
    ),
  );

  final exifIdx = kept.indexWhere(
    (s) => s.marker == 0xE1 && _prefixAt(s.payload, 0, _exifMarker),
  );
  final insertAfter = exifIdx >= 0
      ? exifIdx
      : (kept.isNotEmpty && kept.first.marker == 0xE0 ? 0 : -1);

  final out = BytesBuilder(copy: false);
  out.addByte(0xFF);
  out.addByte(0xD8);
  for (var idx = 0; idx < kept.length; idx++) {
    if (insertAfter == -1 && idx == 0) out.add(xmpApp1);
    _addSegment(out, kept[idx]);
    if (idx == insertAfter) out.add(xmpApp1);
  }
  if (kept.isEmpty) out.add(xmpApp1);
  out.add(tail);
  out.add(video);
  if (appendExt) out.add(kVivoMediaExtInfoBox);
  return (bytes: out.toBytes(), appendedExtInfo: appendExt);
}

class _JpegSegment {
  final int marker;
  final List<int> payload;
  _JpegSegment(this.marker, this.payload);
}

Uint8List _buildXmpApp1(String xmp) {
  final payload = utf8.encode(xmp);
  final segLen = _xmpMarker.length + payload.length + 1 + 2;
  final out = BytesBuilder(copy: false);
  out.addByte(0xFF);
  out.addByte(0xE1);
  out.addByte((segLen >> 8) & 0xFF);
  out.addByte(segLen & 0xFF);
  out.add(_xmpMarker);
  out.add(payload);
  out.addByte(0x0A);
  return out.toBytes();
}

void _addSegment(BytesBuilder out, _JpegSegment s) {
  final len = s.payload.length + 2;
  out.addByte(0xFF);
  out.addByte(s.marker);
  out.addByte((len >> 8) & 0xFF);
  out.addByte(len & 0xFF);
  out.add(s.payload);
}

int _be32(List<int> b, int o) =>
    (b[o] << 24) | (b[o + 1] << 16) | (b[o + 2] << 8) | b[o + 3];

bool _prefixAt(List<int> b, int at, List<int> prefix) {
  if (at < 0 || b.length - at < prefix.length) return false;
  for (var i = 0; i < prefix.length; i++) {
    if (b[at + i] != prefix[i]) return false;
  }
  return true;
}
