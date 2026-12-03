/// SubscriptionsApi — /api/v1/subscriptions 族薄封装(project-subscription-notify
/// F1-F7;契约 api/app/routers/subscriptions.py §5):GET 本人全部订阅
/// (创建时间倒序)、POST 批量建(1..50 项目逐行落库,重复 409 / 超限 409 /
/// 不可见项目 404)、PATCH 仅 channels/webhook(项目不可改)、DELETE 204。
/// 错误处理仿 notifications_api:全状态码放行下按期望码判别,`_api.err`
/// 透传后端中文 detail(422 校验错经 extractDetail 逐条渲染)。
library;

import '../../models/subscription.dart';
import 'ms_api.dart';

class SubscriptionsApi {
  SubscriptionsApi(this._api);

  final MsApi _api;

  /// 本人订阅列表(F1;含项目名/code/channels/webhook,创建时间倒序)。
  Future<List<Subscription>> list() async {
    final r = await _api.http.get('/api/v1/subscriptions');
    if (r.statusCode != 200) throw _api.err(r, '订阅列表加载失败');
    return ((r.data as List? ?? const []))
        .map((e) => Subscription.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  /// 新建订阅(F2;[projectIds] 1..50 个可见项目,批量拆成一行/项目)。
  /// 201 返回逐项目 SubscriptionOut;409 重复订阅/超 100 条上限、404 项目
  /// 不存在/不可见、422 渠道或 webhook 校验失败——detail 中文透传。
  Future<List<Subscription>> create({
    required List<String> projectIds,
    required List<String> channels,
    String? wecomWebhook,
  }) async {
    final r = await _api.http.post(
      '/api/v1/subscriptions',
      data: {
        'project_ids': projectIds,
        'channels': channels,
        'wecom_webhook': ?wecomWebhook,
      },
    );
    if (r.statusCode != 201) throw _api.err(r, '创建订阅失败');
    return ((r.data as List? ?? const []))
        .map((e) => Subscription.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  /// 修改订阅(F4;仅本人,项目不可改):channels 与 [wecomWebhook] 至少一项。
  /// 422 规则同 POST(改后含 wecom 且无 webhook 则拒)。
  Future<Subscription> update({
    required String id,
    List<String>? channels,
    String? wecomWebhook,
  }) async {
    final r = await _api.http.patch(
      '/api/v1/subscriptions/$id',
      data: {
        'channels': ?channels,
        'wecom_webhook': ?wecomWebhook,
      },
    );
    if (r.statusCode != 200) throw _api.err(r, '修改订阅失败');
    return Subscription.fromJson(r.data as Map<String, dynamic>);
  }

  /// 删除订阅(F5;仅本人,204)。
  Future<void> delete(String id) async {
    final r = await _api.http.delete('/api/v1/subscriptions/$id');
    if (r.statusCode != 204) throw _api.err(r, '删除订阅失败');
  }
}
