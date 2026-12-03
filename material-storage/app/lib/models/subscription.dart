/// Subscription — /api/v1/subscriptions 契约(project-subscription-notify
/// 方案 §5 SubscriptionOut 实码):一行 = (user, project),channels ∈
/// {app, wecom},含 wecom 时 wecom_webhook 必有值(后端 422 校验)。
/// 编辑不可改项目(改项目 = 删了重订),模型不带编辑语义仅承载数据。
library;

class Subscription {
  Subscription({
    required this.id,
    required this.projectId,
    required this.projectName,
    required this.projectCode,
    required this.channels,
    this.wecomWebhook,
    required this.createdAt,
    required this.updatedAt,
  });

  factory Subscription.fromJson(Map<String, dynamic> j) => Subscription(
    id: j['id'] as String,
    projectId: j['project_id'] as String,
    projectName: (j['project_name'] ?? '') as String,
    projectCode: (j['project_code'] ?? '') as String,
    channels: ((j['channels'] ?? const []) as List)
        .map((e) => e as String)
        .toList(),
    wecomWebhook: j['wecom_webhook'] as String?,
    createdAt: (j['created_at'] ?? '') as String,
    updatedAt: (j['updated_at'] ?? '') as String,
  );

  final String id;
  final String projectId;

  /// GET/POST 响应由后端 join projects 带出(列表/行卡展示)。
  final String projectName;
  final String projectCode;

  /// ['app'] / ['wecom'] / ['app', 'wecom'](后端校验非空子集)。
  final List<String> channels;

  /// channels 含 wecom 时非空(qyapi.weixin.qq.com webhook URL)。
  final String? wecomWebhook;

  final String createdAt;
  final String updatedAt;

  bool get hasAppChannel => channels.contains('app');
  bool get hasWecomChannel => channels.contains('wecom');

  /// 渠道中文标签行内展示(订阅行卡/表单共用,勿散落)。
  static const kChannelLabels = <String, String>{
    'app': 'App 提醒',
    'wecom': '企业微信机器人',
  };

  /// 企微 webhook 官方域正则(F3/D4:锁死 qyapi 官方域 + UUID key;与后端
  /// 422 校验同一表达式,前端预检只为省一次往返,后端仍是权威)。
  static final RegExp wecomWebhookPattern = RegExp(
    r'^https://qyapi\.weixin\.qq\.com/cgi-bin/webhook/send\?'
    r'key=[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
    r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$',
  );

  /// webhook 打码展示(订阅行卡):只露 key 前 4 位,防旁人瞥屏泄漏。
  static String maskWebhook(String webhook) {
    final m =
        RegExp(r'key=([0-9a-fA-F]{8})').firstMatch(webhook);
    final head = m?.group(1);
    return head == null ? '企业微信 Webhook' : '企微 Webhook · key=$head••••';
  }
}
