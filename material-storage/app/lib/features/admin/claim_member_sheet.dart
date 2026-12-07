/// 认领成员弹层(2026-12-07 方案 §4.3.2;web ClaimMemberModal 移动版):
/// 顶部搜索行(回车/【查询】触发,空白禁用)+ 结果三态卡——claimable 整卡
/// 可点「认领」(二次确认 → claimUser → success toast → 重查刷新,便于连续
/// 认领)、ineligible / alreadyClaimed 降透明(Opacity 0.48)不可点,分别显示
/// 「你无法认领该成员」(不回显创建人,D7)与「该成员已被认领」+「创建人:…」;
/// total > items.length 提示精确关键词;ApiException(409 已被认领等)detail
/// 直接 toast 并重查。返回本次打开是否成功认领过至少 1 人,调用方据此刷新
/// 主列表。
library;

import 'dart:math' as math;

import 'package:flutter/material.dart' hide Badge;

import '../../core/api/ms_api.dart';
import '../../core/session.dart';
import '../../models/models.dart';
import '../../theme/context_tk.dart';
import '../../theme/tokens.dart';
import '../../widgets/app_card.dart';
import '../../widgets/app_confirm.dart';
import '../../widgets/badge.dart';
import '../../widgets/empty_state.dart';
import '../../widgets/error_view.dart';
import '../../widgets/toast.dart';

/// 打开认领成员弹层;返回本次是否成功认领过至少 1 人(调用方据此刷新列表)。
Future<bool> showClaimMemberSheet(BuildContext context) async {
  final claimed = await showModalBottomSheet<bool>(
    context: context,
    showDragHandle: true,
    // 拖拽直关绕过 PopScope(new_project_sheet D2 同坑):禁框架拖拽,关闭
    // 收口到关闭钮/遮罩/返回键,统一回报 claimedAny
    enableDrag: false,
    isScrollControlled: true,
    builder: (_) => const _ClaimMemberSheet(),
  );
  return claimed ?? false;
}

class _ClaimMemberSheet extends StatefulWidget {
  const _ClaimMemberSheet();

  @override
  State<_ClaimMemberSheet> createState() => _ClaimMemberSheetState();
}

class _ClaimMemberSheetState extends State<_ClaimMemberSheet> {
  final _query = TextEditingController();
  ClaimableUsersResult? _result;
  var _searched = false; // false = 引导态(未发起过查询)
  var _loading = false;
  String? _error;
  var _claiming = false; // 认领请求在途(防重复提交)
  var _claimedAny = false;
  var _tag = 0; // 搜索竞态守卫(与 admin_users_page _reloadTag 同款)

  @override
  void dispose() {
    _query.dispose();
    super.dispose();
  }

  /// 关闭统一收口(关闭钮/遮罩/返回键),回报 claimedAny。
  void _close() => Navigator.of(context).pop(_claimedAny);

  Future<void> _runSearch() async {
    final q = _query.text.trim();
    if (q.isEmpty || _loading) return;
    final tag = ++_tag;
    setState(() {
      _loading = true;
      _searched = true;
      _error = null;
    });
    try {
      final r = await session.api!.directory.searchClaimableUsers(q);
      if (tag != _tag || !mounted) return;
      setState(() {
        _result = r;
        _loading = false;
      });
    } on ApiException catch (e) {
      if (tag != _tag || !mounted) return;
      setState(() {
        _loading = false;
        _error = e.message;
      });
    } catch (e) {
      if (tag != _tag || !mounted) return;
      setState(() {
        _loading = false;
        _error = errorMessage(e, '搜索失败,请稍后重试');
      });
    }
  }

  /// 认领单行:二次确认 → 接口 → toast → 重查刷新(该行同步转已认领态;
  /// 409 已被认领 detail 透传并重查,对齐 web 并发抢占提示 F6)。
  Future<void> _claim(ClaimableUser item) async {
    if (_claiming) return;
    final ok = await showAppConfirm(
      context,
      title: '确认认领 ${item.name}?',
      content: '认领成功后，该成员的创建人将变更为你。',
      confirmLabel: '确认认领',
    );
    if (ok != true || !mounted) return;
    setState(() => _claiming = true);
    try {
      await session.api!.directory.claimUser(item.id);
      if (!mounted) return;
      toast(context, '已成功认领 ${item.name}', tone: ToastTone.success);
      _claimedAny = true;
      await _runSearch();
    } on ApiException catch (e) {
      if (!mounted) return;
      toast(context, e.message, tone: ToastTone.error);
      await _runSearch();
    } catch (e) {
      if (!mounted) return;
      toast(context, errorMessage(e, '认领失败,请稍后重试'), tone: ToastTone.error);
    } finally {
      if (mounted) setState(() => _claiming = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final mq = MediaQuery.of(context);
    final insets = mq.viewInsets.bottom;
    return PopScope(
      canPop: false,
      // 拖拽直关已禁(enableDrag:false);遮罩点关/返回键在此收口回报
      onPopInvokedWithResult: (didPop, _) {
        if (didPop) return;
        _close();
      },
      child: Padding(
        // 软键盘避让(SheetScaffold 同口径):键盘顶起弹层
        padding: EdgeInsets.only(bottom: insets),
        child: SafeArea(
          top: false,
          child: ConstrainedBox(
            constraints: BoxConstraints(
              maxHeight: math.max(160.0, mq.size.height * 0.9 - insets),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                _titleRow(context),
                _searchRow(context),
                Flexible(
                  child: SingleChildScrollView(child: _resultsBody(context)),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  /// 标题行(SheetScaffold _TitleRow 同款口径:20/w600 + 关闭钮)。
  Widget _titleRow(BuildContext context) {
    final tk = context.tk;
    return Padding(
      padding: const EdgeInsets.fromLTRB(
        Tk.spacePage,
        0,
        Tk.spaceSm,
        Tk.spaceXs,
      ),
      child: Row(
        children: [
          Expanded(
            child: Text(
              '认领成员',
              style: TextStyle(
                fontSize: Tk.fzSection,
                fontWeight: FontWeight.w600,
                color: tk.ink,
              ),
            ),
          ),
          IconButton(
            padding: const EdgeInsets.all(Tk.spaceSm),
            icon: const Icon(Icons.close, size: 24),
            tooltip: '关闭',
            onPressed: _close,
          ),
        ],
      ),
    );
  }

  /// 搜索行:输入框(回车 = TextInputAction.search 触发)+【查询】键
  /// (关键词空白禁用,听 controller 即时启停)。
  Widget _searchRow(BuildContext context) {
    final tk = context.tk;
    return Padding(
      padding: const EdgeInsets.fromLTRB(
        Tk.spacePage,
        0,
        Tk.spacePage,
        Tk.spaceSm,
      ),
      child: Row(
        children: [
          Expanded(
            child: TextField(
              controller: _query,
              autofocus: true,
              textInputAction: TextInputAction.search,
              onSubmitted: (_) => _runSearch(),
              style: TextStyle(fontSize: Tk.fzBody, color: tk.ink),
              decoration: const InputDecoration(
                hintText: '输入登录名或姓名进行模糊搜索',
                border: OutlineInputBorder(),
                contentPadding: EdgeInsets.symmetric(
                  horizontal: Tk.spaceMd,
                  vertical: Tk.spaceMd,
                ),
              ),
            ),
          ),
          const SizedBox(width: Tk.spaceSm),
          ValueListenableBuilder<TextEditingValue>(
            valueListenable: _query,
            builder: (_, v, _) => FilledButton(
              onPressed: v.text.trim().isEmpty ? null : _runSearch,
              child: const Text('查询'),
            ),
          ),
        ],
      ),
    );
  }

  /// 结果区:引导态 / 加载态 / 错误态 / 空态 / 结果列表(越界提示 + 三态卡)。
  Widget _resultsBody(BuildContext context) {
    final tk = context.tk;
    if (!_searched) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: Tk.space2xl),
        child: EmptyState(
          icon: Icons.how_to_reg_outlined,
          message: '输入成员登录名或姓名，点击查询查找可认领账号',
        ),
      );
    }
    if (_loading) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: Tk.space2xl),
        child: Center(child: CircularProgressIndicator()),
      );
    }
    if (_error != null) {
      return ErrorView(message: _error!, onRetry: _runSearch);
    }
    final result = _result;
    if (result == null || result.items.isEmpty) {
      return const EmptyState(
        icon: Icons.person_search_outlined,
        message: '未找到匹配成员',
      );
    }
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (result.total > result.items.length)
          Padding(
            padding: const EdgeInsets.fromLTRB(
              Tk.spacePage,
              0,
              Tk.spacePage,
              Tk.spaceSm,
            ),
            child: Text(
              '共匹配 ${result.total} 人,当前展示前 ${result.items.length} 条,'
              '请输入更精确的关键词缩小范围',
              style: TextStyle(fontSize: Tk.fzMd, color: tk.ink3),
            ),
          ),
        for (final item in result.items)
          Padding(
            padding: const EdgeInsets.fromLTRB(
              Tk.spacePage,
              0,
              Tk.spacePage,
              Tk.spaceSm,
            ),
            child: _ClaimCard(
              item: item,
              claiming: _claiming,
              onClaim: () => _claim(item),
            ),
          ),
      ],
    );
  }
}

/// 结果卡(三态):claimable 整卡可点「认领」;ineligible / alreadyClaimed
/// 整卡降透明(Opacity 0.48)不可点,说明文案按态渲染(alreadyClaimed 回显
/// 当前创建人姓名)。
class _ClaimCard extends StatelessWidget {
  const _ClaimCard({
    required this.item,
    required this.claiming,
    required this.onClaim,
  });

  final ClaimableUser item;
  final bool claiming;
  final VoidCallback onClaim;

  @override
  Widget build(BuildContext context) {
    final tk = context.tk;
    final claimable = item.claimStatus == ClaimStatus.claimable;
    final already = item.claimStatus == ClaimStatus.alreadyClaimed;
    return Opacity(
      opacity: claimable ? 1.0 : 0.48,
      child: AppCard(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        onTap: claimable && !claiming ? onClaim : null,
        child: Row(
          children: [
            _Avatar(name: item.name),
            const SizedBox(width: Tk.spaceMd),
            Expanded(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          item.name,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 14.5,
                            height: 1.4,
                            fontWeight: FontWeight.w600,
                            color: tk.ink,
                          ),
                        ),
                      ),
                      const SizedBox(width: Tk.spaceSm),
                      item.isActive
                          ? const Badge(label: '正常', tone: BadgeTone.ok)
                          : const Badge(label: '停用', tone: BadgeTone.warn),
                    ],
                  ),
                  const SizedBox(height: 2),
                  Text(
                    item.username ?? '—',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontSize: Tk.fzMd, color: tk.ink3),
                  ),
                  if (item.groupNames.isNotEmpty) ...[
                    const SizedBox(height: Tk.spaceXs),
                    Wrap(
                      spacing: Tk.spaceXs,
                      runSpacing: Tk.spaceXs,
                      children: [
                        for (final g in item.groupNames) _GroupPill(label: g),
                      ],
                    ),
                  ],
                  if (!claimable) ...[
                    const SizedBox(height: Tk.spaceXs),
                    if (already) ...[
                      Text(
                        '该成员已被认领',
                        style: TextStyle(fontSize: Tk.fzMd, color: tk.danger),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        '创建人：${item.createdByName ?? '—'}',
                        style: TextStyle(fontSize: Tk.fzMd, color: tk.ink3),
                      ),
                    ] else
                      Text(
                        '你无法认领该成员',
                        style: TextStyle(fontSize: Tk.fzMd, color: tk.danger),
                      ),
                  ],
                ],
              ),
            ),
            if (claimable) ...[
              const SizedBox(width: Tk.spaceSm),
              // 右侧操作标签:金底金字「认领」pill + chevron(主操作语言)
              Container(
                height: 26,
                padding: const EdgeInsets.symmetric(horizontal: Tk.spaceMd),
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: tk.goldSoft,
                  borderRadius: BorderRadius.circular(Tk.rPill),
                ),
                child: Text(
                  '认领',
                  style: TextStyle(
                    fontSize: Tk.fzSm,
                    fontWeight: FontWeight.w600,
                    color: tk.goldInk,
                  ),
                ),
              ),
              Icon(Icons.chevron_right, size: 18, color: tk.ink3),
            ],
          ],
        ),
      ),
    );
  }
}

/// 34 金浅底头像(取姓名首字;admin_user_row 同款)。
class _Avatar extends StatelessWidget {
  const _Avatar({required this.name});

  final String name;

  @override
  Widget build(BuildContext context) {
    final tk = context.tk;
    final trimmed = name.trim();
    return Container(
      width: 34,
      height: 34,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: tk.goldSoft,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Text(
        trimmed.isEmpty ? '?' : trimmed.characters.first,
        style: TextStyle(
          fontSize: 13,
          fontWeight: FontWeight.w600,
          color: tk.goldInk,
        ),
      ),
    );
  }
}

/// 用户组胶囊(surface3 底 + ink2 小字)。
class _GroupPill extends StatelessWidget {
  const _GroupPill({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    final tk = context.tk;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: Tk.spaceSm, vertical: 2),
      decoration: BoxDecoration(
        color: tk.surface3,
        borderRadius: BorderRadius.circular(Tk.rPill),
      ),
      child: Text(
        label,
        style: TextStyle(fontSize: Tk.fzXs, height: 1.4, color: tk.ink2),
      ),
    );
  }
}
