/// 相册入库缺省实现(补偿拆件 2026-11-30:原 motion_photo_save.dart 的
/// defaultEnsureGalleryPermission/defaultSaveMotionImage 两函数原样迁入,
/// 函数体逐字零变化——为编排文件接 oplus 分流(步骤 -1.5)腾 300 行硬顶空间;
/// 迁前已核实两函数仅 motion_photo_save.dart 自身引用,import 迁移无外部波及)。
library;

import 'package:photo_manager/photo_manager.dart';

import 'app_log.dart';

/// 相册权限前置(_ensureGalleryPermission 同款显式复刻——成功路径不走 runSavePlan/gallerySaver,权限链不会自动继承);查询异常按未授权 → D1。
Future<bool> defaultEnsureGalleryPermission() async {
  try {
    final state = await PhotoManager.requestPermissionExtend();
    AppLog.info('motion', '相册权限 state=$state');
    return state.isAuth;
  } catch (e) {
    AppLog.error('motion', '相册权限查询失败,按未授权处理', e);
    return false;
  }
}

/// 入相册(photo_manager saveImageWithPath,与 D1 静图路同一 API)。
Future<AssetEntity?> defaultSaveMotionImage(String path, String title) =>
    PhotoManager.editor.saveImageWithPath(path, title: title);
