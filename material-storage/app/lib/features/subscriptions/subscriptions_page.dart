/// SubscriptionsPage — 我的订阅列表(project-subscription-notify F17 入口 +
/// F1/F4/F5):PageHeader(返回 + 计数副标题 + 新建入口)+ SectionCard 行卡
/// (项目名/code、渠道徽标、企微 webhook 打码、更新时间;行点击进编辑,
/// 行尾删除钮确认后调 DELETE)。空态 EmptyState / 首载 ListSkeleton /
/// 下拉刷新 / 错误 ErrorView,口径同 mcp_tokens_page;_reload 挂请求代际
/// 守卫(慢响应不覆盖新值)。
library;

import 'package:flutter/material.dart' hide Badge;

import '../../core/api/ms_api.dart';
import '../../core/fmt.dart' show fmtIsoLong;
import '../../core/session.dart';
import '../../models/subscription.dart';
import '../../theme/context_tk.dart';
import '../../theme/tokens.dart';
import '../../widgets/app_card.dart';
import '../../widgets/app_confirm.dart';
import '../../widgets/badge.dart';
import '../../widgets/empty_state.dart';
import '../../widgets/error_view.dart';
import '../../widgets/list_skeleton.dart';
import '../../widgets/page_header.dart';
import '../../widgets/toast.dart';
import 'subscription_form_sheet.dart';

class SubscriptionsPage extends StatefulWidget {
  const SubscriptionsPage({super.key});

  @override
  State<SubscriptionsPage> createState() => _SubscriptionsPageState();
}

class _SubscriptionsPageState extends State<SubscriptionsPage> {
  List<Subscription>? _data;
  String? _error;
  String? _deletingId;

  /// 单调递增请求代际(慢响应不落态,防旧列表覆盖新查询)。
  int _reqGen = 0;

  @override
  void initState() {
    super.initState();
    _reload();
  }

  /// 拉列表落态(下拉刷新/重试/增删改后同路);返回真 future 供 RefreshIndicator。
  Future<void> _reload() async {
    final gen = ++_reqGen;
    try {
      final rows = await session.api!.subscriptions.list();
      if (!mounted || gen != _reqGen) return;
      setState(() {
        _data = rows;
        _error = null;
      });
    } catch (e) {
      if (!mounted || gen != _reqGen) return;
      setState(() => _error = errorMessage(e, '订阅列表加载失败'));
    }
  }

  /// 新建/编辑弹层;返回 true(保存成功)才重拉(取消不刷)。
  Future<void> _openForm([Subscription? editing]) async {
    final saved = await showSubscriptionFormSheet(
      context,
      editing: editing,
      subscribedProjectIds: {
        for (final s in _data ?? const <Subscription>[]) s.projectId,
      },
    );
    if (saved == true && mounted) await _reload();
  }

  Future<void> _delete(Subscription s) async {
    final ok = await showAppConfirm(
      context,
      title: '删除订阅「${s.projectName}」?',
      content: '删除后将不再收到该项目的素材上传提醒。',
      confirmLabel: '删除',
      danger: true,
    );
    if (ok != true || !mounted) return;
    setState(() => _deletingId = s.id);
    try {
      await session.api!.subscriptions.delete(s.id);
      if (!mounted) return;
      toast(context, '已删除「${s.projectName}」的订阅', tone: ToastTone.success);
      await _reload();
    } catch (e) {
      if (!mounted) return;
      toast(context, errorMessage(e, '删除订阅失败'), tone: ToastTone.error);
    } finally {
      if (mounted) setState(() => _deletingId = null);
    }
  }

  @override
  Widget build(BuildContext context) {
    final data = _data;
    return Scaffold(
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          PageHeader(
            back: true,
            title: '我的订阅',
            // 首载未落态前不显示计数(避免闪 0)
            subtitle: data == null || data.isEmpty
                ? null
                : '${data.length} 条订阅',
            actions: [
              TextButton(
                onPressed: _openForm,
                child: const Text('新建订阅'),
              ),
            ],
          ),
          Expanded(
            child: RefreshIndicator(
              onRefresh: _reload,
              child: _buildBody(data),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildBody(List<Subscription>? data) {
    if (_error != null && data == null) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        children: [
          const SizedBox(height: 120),
          ErrorView(message: _error!, onRetry: _reload),
        ],
      );
    }
    if (data == null) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        children: const [
          SizedBox(height: Tk.spaceMd),
          ListSkeleton(rows: 4),
        ],
      );
    }
    return ListView(
      physics: const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.fromLTRB(
        Tk.spacePage,
        Tk.spaceMd,
        Tk.spacePage,
        Tk.space2xl,
      ),
      children: [
        if (data.isEmpty)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: Tk.spaceXl),
            child: EmptyState(
              icon: Icons.notifications_active_outlined,
              title: '暂无订阅',
              message:
                  '订阅关注的项目后,项目有新素材上传时会通过 App 提醒或企业微信'
                  '机器人通知你。',
              actionLabel: '新建订阅',
              onAction: _openForm,
            ),
          )
        else
          SectionCard(
            children: [
              for (final s in data)
                _SubscriptionRow(
                  key: ValueKey('sub-row-${s.id}'),
                  subscription: s,
                  deleting: _deletingId == s.id,
                  onEdit: () => _openForm(s),
                  onDelete: () => _delete(s),
                ),
            ],
          ),
      ],
    );
  }
}

/// 单条订阅行卡:项目名+code / 渠道徽标 / webhook 打码 / 更新时间;
/// 行点击进编辑,行尾删除钮(删除确认在页面侧统一处理)。
class _SubscriptionRow extends StatelessWidget {
  const _SubscriptionRow({
    super.key,
    required this.subscription,
    required this.deleting,
    required this.onEdit,
    required this.onDelete,
  });

  final Subscription subscription;
  final bool deleting;
  final VoidCallback onEdit;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) {
    final tk = context.tk;
    final s = subscription;
    final webhook = s.wecomWebhook;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: InkWell(
              onTap: onEdit,
              borderRadius: BorderRadius.circular(Tk.rSm),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          s.projectName,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: Tk.fzRowTitle,
                            fontWeight: FontWeight.w500,
                            color: tk.ink,
                          ),
                        ),
                      ),
                      if (s.projectCode.isNotEmpty) ...[
                        const SizedBox(width: Tk.spaceSm),
                        Text(
                          s.projectCode,
                          style: TextStyle(fontSize: Tk.fzMd, color: tk.ink3),
                        ),
                      ],
                    ],
                  ),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 6,
                    runSpacing: 4,
                    children: [
                      for (final c in s.channels)
                        Badge(
                          label: Subscription.kChannelLabels[c] ?? c,
                          tone: c == 'app' ? BadgeTone.gold : BadgeTone.neutral,
                        ),
                    ],
                  ),
                  if (webhook != null && webhook.isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Text(
                      Subscription.maskWebhook(webhook),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontFamily: 'monospace',
                        fontSize: 12,
                        color: tk.ink2,
                      ),
                    ),
                  ],
                  const SizedBox(height: 2),
                  Text(
                    '更新于 ${fmtIsoLong(s.updatedAt)}',
                    style: TextStyle(fontSize: Tk.fzMd, color: tk.ink3),
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(width: Tk.spaceSm),
          IconButton(
            key: ValueKey('sub-del-${s.id}'),
            tooltip: deleting ? '删除中…' : '删除订阅',
            onPressed: deleting ? null : onDelete,
            icon: deleting
                ? const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : Icon(Icons.delete_outline, size: 20, color: tk.danger),
          ),
        ],
      ),
    );
  }
}
