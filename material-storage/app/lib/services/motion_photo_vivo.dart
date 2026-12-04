/// vivo / iQOO(OriginOS)Motion Photo 合成器 Dart 侧(2026-12-04 方案 A):
/// probe 分流 + Isolate.run 文件封装,绕开 flm(产物形态由
/// motion_photo_vivo_format.dart 决定,本件只管「何时启用/怎么落盘」)。
///
/// 分流语义(步骤 -1.6,失败安全方向——非 vivo 支路的意外异常≈现状):
/// - 非 Android / device_info 异常或字段缺失 / manufacturer 归一∉{'vivo','iqoo'}
///   → composer 返回 null(其余品牌零影响);
/// - 命中 → supported=true + generate=[composeVivoMotionPhotoFile] 适配闭包
///   (iQOO 的 Build.MANUFACTURER 实报 "vivo",额外兼容 'iqoo' 防异构 ROM)。
///
/// 依赖方向:motion_photo_save.dart → 本件单向;generate 字段用结构性函数类型
/// (MotionPhotoGenerator 展开形),不 import 回 save.dart 防成环;import
/// xiaomi/verify 只取公开助手,只 import 不改本体,无环。
library;

import 'dart:io';
import 'dart:isolate';

import 'package:flutter/foundation.dart' show kIsWeb, visibleForTesting;
import 'package:flutter/services.dart';

import 'app_log.dart';
import 'motion_photo_verify.dart' show deleteQuietly;
import 'motion_photo_vivo_format.dart' show composeVivoMotionPhotoBytes;
import 'motion_photo_xiaomi.dart' show extractPresentationTimestampUs;

/// 原生侧 `ms/device_info` channel(同 xiaomi/oplus 模块口径,独立无状态调用)。
const MethodChannel _deviceInfoChannel = MethodChannel('ms/device_info');

/// vivo composer(步骤 -1.6 分流点):null=非 vivo/非 Android/通道异常;
/// supported=true 时 generate 必非空。
typedef VivoComposer =
    Future<
      ({
        bool supported,
        Future<String> Function({
          required String imagePath,
          required String videoPath,
        })?
        generate,
      })?
    >
    Function();

typedef _VivoProbeResult = ({
  bool supported,
  Future<String> Function({
    required String imagePath,
    required String videoPath,
  })?
  generate,
});

Future<Map<Object?, Object?>?> _defaultFetchDeviceInfo() async {
  final Object? raw = await _deviceInfoChannel.invokeMethod<dynamic>('getInfo');
  return raw is Map<Object?, Object?> ? raw : null;
}

/// 生产缺省 composer(probe 五分支语义,整体兜底 null=fail-safe)。
/// 注入参仅供单测覆盖平台门/通道(零平台通道),生产调用一律缺省。
VivoComposer defaultVivoComposer({
  @visibleForTesting bool? isAndroidPlatform,
  @visibleForTesting Future<Map<Object?, Object?>?> Function()? fetchDeviceInfo,
}) {
  Future<_VivoProbeResult?> probe() async {
    try {
      final onAndroid = isAndroidPlatform ?? (!kIsWeb && Platform.isAndroid);
      if (!onAndroid) return null;
      final info = await (fetchDeviceInfo ?? _defaultFetchDeviceInfo)();
      final manufacturer = info?['manufacturer'];
      if (manufacturer is! String) return null;
      final norm = manufacturer.toLowerCase();
      if (norm != 'vivo' && norm != 'iqoo') return null;
      return (supported: true, generate: _vivoGenerate());
    } catch (_) {
      return null;
    }
  }

  return probe;
}

Future<String> Function({required String imagePath, required String videoPath})
_vivoGenerate() {
  return ({required imagePath, required String videoPath}) async {
    final stamp = DateTime.now().microsecondsSinceEpoch;
    final outPath = '${Directory.systemTemp.path}/${stamp}_motion.jpg';
    return composeVivoMotionPhotoFile(
      imagePath: imagePath,
      videoPath: videoPath,
      outPath: outPath,
    );
  };
}

/// generate 封装:`Isolate.run` 内读两文件 → 提取时间戳(MotionPhoto 优先 /
/// MicroVideo 次之 / 缺失兜 0)→ 纯格式内核合成(含 92B `vivoMediaExtInfo`
/// 幂等追加)→ 写 outPath → 返回。任何异常先幂等静默删半成品 → AppLog.error →
/// 抛带 vivo 前缀的 Exception(交编排层既有 catch 走 D1)。
Future<String> composeVivoMotionPhotoFile({
  required String imagePath,
  required String videoPath,
  required String outPath,
}) async {
  try {
    await Isolate.run(() async {
      final image = await File(imagePath).readAsBytes();
      final video = await File(videoPath).readAsBytes();
      final ts = await extractPresentationTimestampUs(File(imagePath)) ?? 0;
      final res = composeVivoMotionPhotoBytes(
        image: image,
        video: video,
        presentationTimestampUs: ts,
      );
      await File(outPath).writeAsBytes(res.bytes, flush: true);
    });
    return outPath;
  } catch (e) {
    await deleteQuietly(File(outPath));
    AppLog.error('motion', 'vivo 合成失败', e);
    throw Exception('vivo 合成失败:$e');
  }
}
