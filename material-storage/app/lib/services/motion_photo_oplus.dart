/// realme(ColorOS 系)Motion Photo 合成器 Dart 侧(2026-11-30 方案 §5.2,包 A):
/// probe 分流 + Isolate.run 文件封装,绕开 flm(产物形态由
/// motion_photo_oplus_format.dart 决定,本件只管「何时启用/怎么落盘」)。
///
/// 分流语义(§3 步骤 -1.5,失败安全方向——非 realme 支路的意外异常≈今日行为):
/// - 非 Android / device_info 异常或字段缺失 / manufacturer 归一 ≠ 'realme' →
///   composer 返回 null(一切照旧 flm,其他机型零影响;realme 无需小米式 SDK
///   探活,命中即 supported=true);
/// - 命中 → generate = [composeOplusMotionPhotoFile] 适配闭包(纯 Dart 合成)。
///
/// 测试注入缝(同构 motion_photo_xiaomi.dart 先例):isAndroidPlatform/
/// fetchDeviceInfo 注入参缺省=真实实现,测试宿主零平台通道;不缓存不记忆化
/// (D7:白名单机型每次 livp 下载多一次 ms/device_info 轻量 RPC,刻意不优化,
/// 避免动 capability 模块违反零改动清单)。依赖方向:motion_photo_save.dart →
/// 本件单向;generate 字段用**结构性函数类型**(MotionPhotoGenerator 的展开形),
/// 本件不 import 回 save.dart 防成环(xiaomi 模块同款钉子,2026-11-16 文档 §4.4);
/// import xiaomi/verify 两模块只取公开助手,只 import 不改本体,无环。
library;

import 'dart:io';
import 'dart:isolate';

import 'package:flutter/foundation.dart' show kIsWeb, visibleForTesting;
import 'package:flutter/services.dart';

import 'app_log.dart';
import 'motion_photo_oplus_format.dart' show composeOplusMotionPhotoBytes;
import 'motion_photo_verify.dart' show deleteQuietly;
import 'motion_photo_xiaomi.dart' show extractPresentationTimestampUs;

/// 原生侧 `ms/device_info` channel(机型判定自持一次调用,不复用 capability
/// 模块的私有记忆化——同 xiaomi 模块口径,零改动清单外不共享状态)。
const MethodChannel _deviceInfoChannel = MethodChannel('ms/device_info');

/// realme composer(§3 步骤 -1.5 的分流点):null=非 realme/非 Android/
/// device_info 通道异常(→ 一切照旧 flm);supported=true 时 generate 必非空。
/// generate 字段为**结构性函数类型**(与 save.dart 的 MotionPhotoGenerator 同形,
/// 可互相赋值)——防本件 import 回 save.dart 形成互指,依赖方向保持
/// save→oplus 单向。realme 无 SDK 探活语义,record 无 verifyProduct 字段
/// (产物自校验由编排层既有 verifyMotionProductWithInputs 三段字节校验承担)。
typedef OplusComposer =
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

/// composer 返回 record 的类型别名(与 [OplusComposer] 内联 record 同形,供
/// probe 实现显式标注返回类型,record 字面量类型推断免歧义)。
typedef _OplusProbeResult = ({
  bool supported,
  Future<String> Function({
    required String imagePath,
    required String videoPath,
  })?
  generate,
});

/// `ms/device_info` getInfo 缺省封装:字段缺失/类型不符 → null(与通道异常同走
/// 「null→照旧 flm」语义;不缓存不记忆化,每次重试)。
Future<Map<Object?, Object?>?> _defaultFetchDeviceInfo() async {
  final Object? raw = await _deviceInfoChannel.invokeMethod<dynamic>('getInfo');
  return raw is Map<Object?, Object?> ? raw : null;
}

/// 生产缺省 composer(§5.2 probe 五分支语义;实现体整体再兜一层 try/catch(_)→
/// null——分支枚举外的意外异常≈今日行为,对齐 capability/xiaomi 件 catch 全兜
/// 先例;realme 命中即成功,无 isSupported 二段通道)。注入参仅供单测覆盖平台
/// 门/通道(测试宿主零平台通道),生产调用一律缺省走真实实现。
OplusComposer defaultOplusComposer({
  @visibleForTesting bool? isAndroidPlatform,
  @visibleForTesting Future<Map<Object?, Object?>?> Function()? fetchDeviceInfo,
}) {
  Future<_OplusProbeResult?> probe() async {
    try {
      // 显式平台门(web/桌面/测试宿主 → null,不靠通道异常兜;iOS 上 flm 本就
      // 不被调用)
      final onAndroid = isAndroidPlatform ?? (!kIsWeb && Platform.isAndroid);
      if (!onAndroid) return null;
      // device_info 一次无状态调用(异常/字段缺失 → null,每次重试)
      final info = await (fetchDeviceInfo ?? _defaultFetchDeviceInfo)();
      // manufacturer 归一后 ≠ realme → null(白名单其余机型照旧 flm,零影响;
      // D1 机型门=仅 'realme',oppo/oneplus/vivo/iqoo 不在本周期行为变化面)
      final manufacturer = info?['manufacturer'];
      if (manufacturer is! String || manufacturer.toLowerCase() != 'realme') {
        return null;
      }
      return (supported: true, generate: _oplusGenerate());
    } catch (_) {
      // 只兜分支枚举外意外异常 ≈ 今日行为(全兜 null=fail-safe)
      return null;
    }
  }

  return probe;
}

/// 生成器适配闭包(签名对齐 save.dart 的 MotionPhotoGenerator 展开形):系统
/// 临时目录生成 out 路径(钉 `<时间戳>_motion.jpg` 后缀,同 xiaomi :149-161
/// ——入相册 MIME 由 title 的 .jpg 决定不受影响,钉后缀只为真机排障时容器
/// 语义零歧义)→ Isolate.run 合成 → 返回 outPath。成功路径产物由编排层既有
/// flmProduct + cleanIntermediates 登记清理(符号名沿用不重命名);失败路径
/// 编排层拿不到路径,删除责任在 [composeOplusMotionPhotoFile] 内部。
Future<String> Function({required String imagePath, required String videoPath})
_oplusGenerate() {
  return ({required imagePath, required videoPath}) async {
    final stamp = DateTime.now().microsecondsSinceEpoch;
    final outPath = '${Directory.systemTemp.path}/${stamp}_motion.jpg';
    return composeOplusMotionPhotoFile(
      imagePath: imagePath,
      videoPath: videoPath,
      outPath: outPath,
    );
  };
}

/// generate 封装(§5.2):`Isolate.run`(dart:isolate,Dart 3;勿用
/// flutter/foundation 的 compute,免测试宿主 binding 顾虑)内读两文件 → 提取
/// 时间戳(`extractPresentationTimestampUs` 复用 xiaomi 公开助手,定点读头
/// 256KB,MotionPhoto 优先/MicroVideo 次之;null 兜 0,D3:iOS 补抓 unpacked
/// 的 jpg 无 motion XMP → 0 仍可识别)→ 纯格式内核合成 → 写 outPath → 返回。
/// **任何异常:先幂等静默删 [outPath] 半成品(防孤儿占盘)→ AppLog.error →
/// 抛带 oplus 前缀的 Exception**(交编排层既有 catch 走 D1;既有 catch 文案
/// 不改=最小化 diff,reason 带 oplus 前缀+前条日志可分诊,xiaomi 周期先例)。
Future<String> composeOplusMotionPhotoFile({
  required String imagePath,
  required String videoPath,
  required String outPath,
}) async {
  try {
    await Isolate.run(() async {
      final image = await File(imagePath).readAsBytes();
      final video = await File(videoPath).readAsBytes();
      final ts = await extractPresentationTimestampUs(File(imagePath)) ?? 0;
      final out = composeOplusMotionPhotoBytes(
        image: image,
        video: video,
        presentationTimestampUs: ts,
      );
      await File(outPath).writeAsBytes(out, flush: true);
    });
    return outPath;
  } catch (e) {
    await deleteQuietly(File(outPath));
    AppLog.error('motion', 'oplus 合成失败', e);
    throw Exception('oplus 合成失败:$e');
  }
}
