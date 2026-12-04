/// DevicesApi — /api/v1/devices 族薄封装(feat/app-push-notification;契约
/// api/app/routers/devices.py 实码):POST /push-token 幂等 upsert(重复上报
/// 同 token 归属跟随当前用户,200 {ok:true});DELETE /push-token 删本人该
/// token(204;不存在/非本人统一 404 反探测——登出清理按幂等目标达成容忍 404)。
/// 鉴权 get_current_user(cookie 会话),错误处理仿 notifications_api:
/// 全状态码放行下按期望码判别,`_api.err` 透传后端中文 detail。
library;

import 'ms_api.dart';

class DevicesApi {
  DevicesApi(this._api);

  final MsApi _api;

  /// 上报推送令牌(iOS APNs;[platform] 本期仅 'ios',[token] 为 hex 小写)。
  /// 幂等:重复上报返回同样 200;APNs 凭证未配置也照常收(服务端 token 先攒)。
  Future<void> registerPushToken({
    required String platform,
    required String token,
  }) async {
    final r = await _api.http.post(
      '/api/v1/devices/push-token',
      data: {'platform': platform, 'token': token},
    );
    if (r.statusCode != 200) throw _api.err(r, '推送令牌注册失败');
  }

  /// 注销推送令牌(登出 best-effort):本人该 token 不存在/非本人统一 404
  /// 反探测——注销目标是「token 不再归属本人」,404 即已达成,按成功容忍。
  Future<void> deletePushToken({
    required String platform,
    required String token,
  }) async {
    final r = await _api.http.delete(
      '/api/v1/devices/push-token',
      data: {'platform': platform, 'token': token},
    );
    if (r.statusCode != 204 && r.statusCode != 404) {
      throw _api.err(r, '推送令牌注销失败');
    }
  }
}
