/// realme(ColorOS 系)专用 Motion Photo 纯格式合成层(2026-11-30 方案 §5.1,包 A)。
///
/// 产物 = **纯 Google MotionPhoto v1 标准形态**(零 MicroVideo、零 MiCamera):
/// Exif APP1 在前、XMP APP1 紧随其后、mp4 视频恒贴尾。根因(§2):flm 缺省模板
/// 写 GCamera:MicroVideo 四件套,ColorOS 相册见到 MicroVideo 即拒识 Container
/// 目录(当普通照片显示);且 XMP 前置于 Exif 违反 Adobe XMP Part 3 惯例。
///
/// 本件为**纯函数层(零 IO、零平台通道)**:字节常量预构建 + 字符串插值模板 +
/// 段遍历合成内核,PC 可字节级单测;生产入口走 motion_photo_oplus.dart 的
/// Isolate.run 封装(主 isolate 禁直调大数据)。自校验兼容性锚:产物头 256KB
/// 喂 motion_photo.dart `extractMotionXmp` 必命中 gcontainer 单标记形态。
library;

import 'dart:convert' show utf8;
import 'dart:typed_data';

/// 最小 Exif APP1 段(完整段含 FF E1 与长度字节,共 58B):SOI 后无 Exif 时插入。
/// 结构 = FF E1 <len:2B=56> "Exif\0\0" + TIFF 大端(IFD0 单条目:tag 0x9286
/// UserComment,type 7 UNDEFINED,count=22,值偏移 26=8+2+12+4,值=
/// "ASCII\0\0\0"(8B 字符码)+"oplus_8388608\0"(14B),payload 共 54B);
/// flashlab/motion-live-photo exifHex.oppo 同构(小红书→ColorOS 真机实证形态)。
const List<int> kOplusMinimalExifApp1 = <int>[
  0xFF, 0xE1, 0x00, 0x38, // FF E1 + 段长 56(0x38 = payload 54 + 长度字段自身 2)
  0x45, 0x78, 0x69, 0x66, 0x00, 0x00, // "Exif\0\0"
  0x4D,
  0x4D,
  0x00,
  0x2A,
  0x00,
  0x00,
  0x00,
  0x08, // TIFF 头:MM 大端/magic 42/IFD0 偏移 8
  0x00, 0x01, // IFD0:条目数 1
  0x92,
  0x86,
  0x00,
  0x07,
  0x00,
  0x00,
  0x00,
  0x16,
  0x00,
  0x00,
  0x00,
  0x1A, // UserComment 条目
  0x00, 0x00, 0x00, 0x00, // next IFD = 0
  0x41, 0x53, 0x43, 0x49, 0x49, 0x00, 0x00, 0x00, // "ASCII\0\0\0"(8B)
  0x6F, 0x70, 0x6C, 0x75, 0x73, 0x5F, // "oplus_"
  0x38, 0x33, 0x38, 0x38, 0x36, 0x30, 0x38, 0x00, // "8388608\0"(值共 22B)
];

/// Adobe 标准 XMP 段头(29B 含结尾 \0;XMP APP1 payload 起始特征,亦是剔除
/// 旧 XMP 段的识别特征)。
final Uint8List _xmpMarker = utf8.encode('http://ns.adobe.com/xap/1.0/\x00');

/// Exif APP1 payload 起始特征("Exif\0\0")。
const List<int> _exifMarker = <int>[0x45, 0x78, 0x69, 0x66, 0x00, 0x00];

/// mp4 ftyp box 特征(video[4..8)=='ftyp',与 motion_photo_verify.dart 同口径)。
const List<int> _ftypMarker = <int>[0x66, 0x74, 0x79, 0x70];

/// 视频最小字节数(对齐 motion_photo.dart `minVideoBytes` 口径,自校验内核同值)。
const int _minVideoBytes = 1024;

/// realme 产物 XMP 字符串(§5.1/D3:纯 MotionPhoto 三件套 + OpCamera 五件套 +
/// Container 目录,**全文不得出现 MicroVideo/MiCamera 字样**;变量用 String 插值,
/// 禁止动态拼接破坏字面布局)。布局铁律:xmlns:rdf 在 <rdf:RDF> 上;GCamera/
/// OpCamera/Container/Item 四个 xmlns 在 <rdf:Description> 上(lucky0523 坑4:
/// 严格解析器按行找命名空间声明);Item:Length=视频字节数(与贴尾+倒推/累加定位恒一致)。
String buildOplusMotionXmp({
  required int videoLength,
  required int presentationTimestampUs,
}) {
  return '''<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 5.1.0-jc003">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
    <rdf:Description rdf:about=""
        xmlns:GCamera="http://ns.google.com/photos/1.0/camera/"
        xmlns:OpCamera="http://ns.oplus.com/photos/1.0/camera/"
        xmlns:Container="http://ns.google.com/photos/1.0/container/"
        xmlns:Item="http://ns.google.com/photos/1.0/container/item/"
      GCamera:MotionPhoto="1"
      GCamera:MotionPhotoVersion="1"
      GCamera:MotionPhotoPresentationTimestampUs="$presentationTimestampUs"
      OpCamera:MotionPhotoOwner="oplus"
      OpCamera:MotionPhotoPrimaryPresentationTimestampUs="$presentationTimestampUs"
      OpCamera:OLivePhotoVersion="2"
      OpCamera:VideoLength="$videoLength">
      <Container:Directory>
        <rdf:Seq>
          <rdf:li rdf:parseType="Resource">
            <Container:Item Item:Mime="image/jpeg" Item:Semantic="Primary" Item:Length="0" Item:Padding="0"/>
          </rdf:li>
          <rdf:li rdf:parseType="Resource">
            <Container:Item Item:Mime="video/mp4" Item:Semantic="MotionPhoto" Item:Length="$videoLength"/>
          </rdf:li>
        </rdf:Seq>
      </Container:Directory>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta>''';
}

/// 合成内核(§5.1 步骤 1-5,纯字节零 IO;主 isolate 禁直调大数据,生产走
/// motion_photo_oplus.dart 的 Isolate.run 封装):
/// 1. 断言 image 以 FF D8 开头、video[4..8)=='ftyp'、video>=1KB → 违者 throw
///    (fail-safe → 编排层 D1);
/// 2. 遍历 image 头部段(SOI 后逐段 FF En,按 2 字节大端段长推进;遇 FF DA(SOS)
///    或 FF D9(EOI 提前结束)即止,其后全部视为尾部块原样保留):段标记非法/
///    段长非法/越界/截断 → throw;EOI 即止保证主图全字节保留(含 Ultra HDR
///    GainMap trailer,R2 与 flm 同暴露);
/// 3. 剔除全部旧 XMP APP1(payload 以 Adobe XMP marker 开头)——源 jpg 残留
///    MicroVideo 的清理落点(根因 #1);
/// 4. 首个 Exif APP1:有 → 新 XMP APP1 紧随其后插在 Exif 之后(Adobe XMP Part 3
///    惯例,厂商相册按第一 APP1 找 Exif);无 → 先插 [kOplusMinimalExifApp1] 再插
///    新 XMP APP1;输入已有 Exif 时一字节不动(D4);
/// 5. video 恒为产物最后 N 字节(Item:Length 语义与倒推法/累加法恒一致)。
Uint8List composeOplusMotionPhotoBytes({
  required List<int> image,
  required List<int> video,
  required int presentationTimestampUs,
}) {
  // ── 步骤 1:输入断言 ──────────────────────────────────────────────────
  if (image.length < 2 || image[0] != 0xFF || image[1] != 0xD8) {
    throw const FormatException('oplus 合成:image 非 JPEG(缺 SOI)');
  }
  if (video.length < _minVideoBytes) {
    throw FormatException('oplus 合成:video 过短(${video.length}B < 1KB)');
  }
  if (!_prefixAt(video, 4, _ftypMarker)) {
    throw const FormatException('oplus 合成:video 非 mp4(缺 ftyp)');
  }
  // ── 步骤 2:头部段遍历(防越界:每步先验标记字节,段长字段/边界逐项校验)──
  final segments = <_JpegSegment>[];
  var i = 2; // SOI 后
  var tailStart = -1;
  while (i < image.length) {
    if (image[i] != 0xFF) {
      throw FormatException('oplus 合成:段标记非法(偏移 $i 非 FF)');
    }
    if (i + 1 >= image.length) {
      throw const FormatException('oplus 合成:段标记截断');
    }
    final marker = image[i + 1];
    if (marker == 0xDA || marker == 0xD9) {
      // SOS(正常图像)或 EOI 提前结束(无熵数据形态):其后全部为尾部块
      // 原样保留(含该标记自身,主图全字节保留,R2)。
      tailStart = i;
      break;
    }
    if (marker == 0x00 || marker == 0xFF) {
      throw FormatException('oplus 合成:段标记非法(0x${marker.toRadixString(16)})');
    }
    if (marker == 0x01 || (marker >= 0xD0 && marker <= 0xD8)) {
      i += 2; // 无长度独立标记(RSTn/TEM/SOI 重现,防御性跳过)
      continue;
    }
    if (i + 4 > image.length) {
      throw const FormatException('oplus 合成:段长字段截断');
    }
    final segLen = (image[i + 2] << 8) | image[i + 3]; // 含长度字段自身 2B
    if (segLen < 2) {
      throw FormatException('oplus 合成:段长非法($segLen < 2)');
    }
    final segEnd = i + 2 + segLen;
    if (segEnd > image.length) {
      throw FormatException('oplus 合成:段越界/截断(需 $segEnd > ${image.length})');
    }
    segments.add(_JpegSegment(marker, image.sublist(i + 4, segEnd)));
    i = segEnd;
  }
  if (tailStart < 0) tailStart = image.length; // 无 SOS/EOI:全头部,尾块为空
  final tail = image.sublist(tailStart);
  // ── 步骤 3:剔除全部旧 XMP APP1(残留 MicroVideo 清理落点)─────────────
  final kept = segments
      .where((s) => !(s.marker == 0xE1 && _prefixAt(s.payload, 0, _xmpMarker)))
      .toList();
  // ── 步骤 4:定位首个 Exif APP1,新 XMP APP1 按序插入 ────────────────────
  final exifIdx = kept.indexWhere(
    (s) => s.marker == 0xE1 && _prefixAt(s.payload, 0, _exifMarker),
  );
  final xmpApp1 = _buildXmpApp1(
    buildOplusMotionXmp(
      videoLength: video.length,
      presentationTimestampUs: presentationTimestampUs,
    ),
  );
  // ── 步骤 5:拼装(video 恒贴尾)────────────────────────────────────────
  final out = BytesBuilder(copy: false);
  out.addByte(0xFF);
  out.addByte(0xD8); // SOI
  if (exifIdx >= 0) {
    for (final s in kept.sublist(0, exifIdx + 1)) {
      _addSegment(out, s); // SOI 后各段至 Exif APP1 止(不含被剔除段)
    }
    out.add(xmpApp1); // 新 XMP APP1 紧随 Exif 之后
    for (final s in kept.sublist(exifIdx + 1)) {
      _addSegment(out, s); // 其余段(不含被剔除段)
    }
  } else {
    out.add(kOplusMinimalExifApp1); // 无 Exif → 先插最小 Exif APP1
    out.add(xmpApp1); // 新 XMP APP1 紧随其后
    for (final s in kept) {
      _addSegment(out, s);
    }
  }
  out.add(tail); // SOS+熵数据+EOI 尾部块原样
  out.add(video); // video 恒为最后 N 字节
  return out.toBytes();
}

/// JPEG 头部段(SOI 后;payload 不含 FF En 标记与 2 字节段长)。
class _JpegSegment {
  final int marker;
  final List<int> payload;
  _JpegSegment(this.marker, this.payload);
}

/// 新 XMP APP1 段 = FF E1 `<len:2B 大端>` + Adobe XMP marker(29B)+ XMP UTF-8
/// 字节 + '\n'(对齐 flm/Adobe 惯例);len = 29 + payload + '\n' + 2(长度字段自身)。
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

/// 单段写回:FF `<marker>` `<len:2B 大端>` `<payload>`。
void _addSegment(BytesBuilder out, _JpegSegment s) {
  final len = s.payload.length + 2;
  out.addByte(0xFF);
  out.addByte(s.marker);
  out.addByte((len >> 8) & 0xFF);
  out.addByte(len & 0xFF);
  out.add(s.payload);
}

/// [b] 从 [at] 起是否以 [prefix] 开头(不越界:长度不足即 false)。
bool _prefixAt(List<int> b, int at, List<int> prefix) {
  if (at < 0 || b.length - at < prefix.length) return false;
  for (var i = 0; i < prefix.length; i++) {
    if (b[at + i] != prefix[i]) return false;
  }
  return true;
}
