/// SubscriptionFormSheet — 新建/编辑订阅表单弹层(project-subscription-notify
/// F2/F3/F4):新建 = 项目多选(projects.list() 全量拉取后本地过滤,已订阅
/// 项目标「已订阅」且不可再选,防 409)+ 渠道多选(App 提醒/企业微信机器人,
/// 至少一项)+ 勾企微联动必填 webhook(AppTextField,官方域+UUID key 正则,
/// 与后端 422 同式);编辑 = 项目只读(改项目 = 删了重订,后端不接受),
/// 仅渠道与 webhook 可改。校验失败行内红字;提交成功 pop(true) 由页面重拉。
library;

import 'package:flutter/material.dart' hide Badge;

import '../../core/api/ms_api.dart';
import '../../core/session.dart';
import '../../models/models.dart';
import '../../models/subscription.dart';
import '../../theme/context_tk.dart';
import '../../theme/tokens.dart';
import '../../widgets/badge.dart';
import '../../widgets/buttons.dart';
import '../../widgets/form_text_field.dart';
import '../../widgets/search_field.dart';
import '../../widgets/sheet_scaffold.dart';

/// 弹订阅表单;[editing] null=新建(项目多选),非 null=编辑(项目只读)。
/// [subscribedProjectIds] 新建时用于标「已订阅」(不可重复勾选)。返回
/// true=保存成功(调用方重拉列表),null/false=取消或未提交。
Future<bool?> showSubscriptionFormSheet(
  BuildContext context, {
  Subscription? editing,
  Set<String> subscribedProjectIds = const {},
}) {
  return showAppSheet<bool>(
    context: context,
    title: editing == null ? '新建订阅' : '编辑订阅',
    maxHeightFactor: 0.9,
    child: _SubscriptionFormSheet(
      editing: editing,
      subscribedProjectIds: subscribedProjectIds,
    ),
  );
}

/// 表单本体(提交钮置于表单尾部:label/启用态随勾选与提交态联动)。
class _SubscriptionFormSheet extends StatefulWidget {
  const _SubscriptionFormSheet({
    required this.editing,
    required this.subscribedProjectIds,
  });

  final Subscription? editing;
  final Set<String> subscribedProjectIds;

  @override
  State<_SubscriptionFormSheet> createState() => _SubscriptionFormSheetState();
}

class _SubscriptionFormSheetState extends State<_SubscriptionFormSheet> {
  Subscription? get _editing => widget.editing;

  /// 可订阅项目(新建态拉取一次;本地过滤,不联服务端搜索)。
  List<Project>? _projects;
  String? _projectsError;
  var _loadingProjects = false;
  final _selected = <String>{};

  final _query = TextEditingController();
  final _webhook = TextEditingController();

  var _appChannel = true;
  var _wecomChannel = false;
  var _submitting = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final e = _editing;
    if (e != null) {
      _appChannel = e.hasAppChannel;
      _wecomChannel = e.hasWecomChannel;
      _webhook.text = e.wecomWebhook ?? '';
    } else {
      _loadProjects();
    }
  }

  @override
  void dispose() {
    _query.dispose();
    _webhook.dispose();
    super.dispose();
  }

  Future<void> _loadProjects() async {
    setState(() {
      _loadingProjects = true;
      _projectsError = null;
    });
    try {
      final rows = await session.api!.projects.list();
      if (!mounted) return;
      setState(() {
        _projects = rows;
        _loadingProjects = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _projectsError = errorMessage(e, '项目列表加载失败');
        _loadingProjects = false;
      });
    }
  }

  List<Project> get _filtered {
    final rows = _projects ?? const <Project>[];
    final q = _query.text.trim().toLowerCase();
    if (q.isEmpty) return rows;
    return rows
        .where((p) =>
            p.name.toLowerCase().contains(q) ||
            p.code.toLowerCase().contains(q))
        .toList();
  }

  void _toggleProject(Project p) {
    if (widget.subscribedProjectIds.contains(p.id)) return; // 已订阅不可再选
    setState(() {
      if (_selected.contains(p.id)) {
        _selected.remove(p.id);
      } else {
        _selected.add(p.id);
      }
    });
  }

  List<String> get _channels => [
    if (_appChannel) 'app',
    if (_wecomChannel) 'wecom',
  ];

  /// 表单本地校验(F3 同口径):≥1 项目(新建)/ ≥1 渠道 / 勾企微必配
  /// 官方域 webhook;返回 null=通过,否则为错误文案。
  String? _validate() {
    if (_editing == null && _selected.isEmpty) return '至少选择 1 个项目';
    if (_channels.isEmpty) return '至少选择一种通知方式';
    if (_wecomChannel &&
        !Subscription.wecomWebhookPattern.hasMatch(_webhook.text.trim())) {
      return '企业微信 Webhook 需为 qyapi.weixin.qq.com 官方域名并包含有效的 key';
    }
    return null;
  }

  Future<void> _submit() async {
    if (_submitting) return;
    final err = _validate();
    if (err != null) {
      setState(() => _error = err);
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
    });
    final webhook = _webhook.text.trim();
    try {
      final e = _editing;
      if (e != null) {
        // 编辑:仅渠道与 webhook;去掉 wecom 时不带 webhook 字段
        //(后端语义=保留库内值,F4 验收口径)
        await session.api!.subscriptions.update(
          id: e.id,
          channels: _channels,
          wecomWebhook: _wecomChannel ? webhook : null,
        );
      } else {
        await session.api!.subscriptions.create(
          projectIds: _selected.toList(),
          channels: _channels,
          wecomWebhook: _wecomChannel ? webhook : null,
        );
      }
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } catch (err) {
      if (!mounted) return;
      setState(() {
        _submitting = false;
        _error = errorMessage(err, _editing == null ? '创建订阅失败' : '保存修改失败');
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final tk = context.tk;
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _SectionLabel(text: _editing == null ? '选择项目(可多选)' : '订阅项目'),
        if (_editing != null)
          Padding(
            padding: const EdgeInsets.only(bottom: Tk.spaceMd),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    _editing!.projectName,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: Tk.fzBody,
                      fontWeight: FontWeight.w500,
                      color: tk.ink,
                    ),
                  ),
                ),
                const SizedBox(width: Tk.spaceSm),
                const Badge(label: '项目不可改', tone: BadgeTone.outline),
              ],
            ),
          )
        else ...[
          Padding(
            padding: const EdgeInsets.only(bottom: Tk.spaceSm),
            child: SearchField(
              controller: _query,
              hintText: '搜索项目名称 / 编号…',
              onChanged: (_) => setState(() {}),
            ),
          ),
          _projectList(),
        ],
        const SizedBox(height: Tk.spaceMd),
        _SectionLabel(text: '通知方式(至少一项)'),
        CheckboxListTile(
          dense: true,
          value: _appChannel,
          onChanged: (v) => setState(() {
            _appChannel = v ?? false;
            _error = null;
          }),
          controlAffinity: ListTileControlAffinity.leading,
          contentPadding: EdgeInsets.zero,
          title: Text(
            Subscription.kChannelLabels['app']!,
            style: TextStyle(fontSize: Tk.fzBody, color: tk.ink),
          ),
          subtitle: Text(
            '应用内通知中心提醒(前台另弹系统横幅)',
            style: TextStyle(fontSize: Tk.fzMd, color: tk.ink3),
          ),
        ),
        CheckboxListTile(
          dense: true,
          value: _wecomChannel,
          onChanged: (v) => setState(() {
            _wecomChannel = v ?? false;
            _error = null;
          }),
          controlAffinity: ListTileControlAffinity.leading,
          contentPadding: EdgeInsets.zero,
          title: Text(
            Subscription.kChannelLabels['wecom']!,
            style: TextStyle(fontSize: Tk.fzBody, color: tk.ink),
          ),
          subtitle: Text(
            '推送到企业微信群机器人(需群机器人 Webhook)',
            style: TextStyle(fontSize: Tk.fzMd, color: tk.ink3),
          ),
        ),
        if (_wecomChannel) ...[
          const SizedBox(height: Tk.spaceSm),
          AppTextField(
            controller: _webhook,
            label: '企业微信机器人 Webhook(必填)',
            hint: 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…',
            keyboardType: TextInputType.url,
            onChanged: (_) => setState(() => _error = null),
          ),
        ],
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: Tk.spaceMd),
            child: Text(
              _error!,
              style: TextStyle(fontSize: Tk.fzMd, color: tk.danger),
            ),
          ),
        const SizedBox(height: Tk.spaceMd),
        PrimaryXl(
          label: _submitting
              ? '提交中…'
              : (_editing == null
                    ? '创建订阅${_selected.isEmpty ? '' : '(${_selected.length} 个项目)'}'
                    : '保存修改'),
          onPressed: _submitting ? null : _submit,
        ),
      ],
    );
  }

  /// 新建态项目多选列表(本地过滤;已订阅行置灰并挂「已订阅」徽标)。
  Widget _projectList() {
    final tk = context.tk;
    if (_loadingProjects) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: Tk.spaceLg),
        child: Center(child: CircularProgressIndicator(strokeWidth: 2)),
      );
    }
    if (_projectsError != null) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: Tk.spaceMd),
        child: Column(
          children: [
            Text(
              _projectsError!,
              style: TextStyle(fontSize: Tk.fzMd, color: tk.danger),
            ),
            const SizedBox(height: Tk.spaceSm),
            OutlinedButton(onPressed: _loadProjects, child: const Text('重试')),
          ],
        ),
      );
    }
    final rows = _filtered;
    if (rows.isEmpty) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: Tk.spaceLg),
        child: Center(
          child: Text(
            (_projects ?? const []).isEmpty ? '暂无可订阅的项目' : '无匹配项目',
            style: TextStyle(fontSize: Tk.fzMd, color: tk.ink3),
          ),
        ),
      );
    }
    return Container(
      constraints: const BoxConstraints(maxHeight: 300),
      decoration: BoxDecoration(
        border: Border.all(color: tk.line),
        borderRadius: BorderRadius.circular(Tk.rSm),
      ),
      child: ListView.builder(
        shrinkWrap: true,
        itemCount: rows.length,
        itemBuilder: (context, i) {
          final p = rows[i];
          final subscribed = widget.subscribedProjectIds.contains(p.id);
          final checked = _selected.contains(p.id);
          return ListTile(
            dense: true,
            enabled: !subscribed,
            selected: checked,
            selectedTileColor: tk.goldSoft,
            leading: Icon(
              checked ? Icons.check_box : Icons.check_box_outline_blank,
              size: 20,
              color: checked ? tk.gold : tk.ink3,
            ),
            title: Text(
              p.name,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: Tk.fzRowTitle,
                color: subscribed ? tk.ink3 : (checked ? tk.goldInk : tk.ink),
                fontWeight: checked ? FontWeight.w600 : FontWeight.w500,
              ),
            ),
            subtitle: p.code.isEmpty
                ? null
                : Text(
                    p.code,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontSize: Tk.fzMd, color: tk.ink3),
                  ),
            trailing: subscribed
                ? const Badge(label: '已订阅', tone: BadgeTone.outline)
                : null,
            onTap: () => _toggleProject(p),
          );
        },
      ),
    );
  }
}

/// 小节标签(表单分区):widgets/section_label.dart 带 spacePage 横向边距
/// 且面向整页分组,弹层内不合用——此处独立无横距版本,样式同族(灰 600)。
class _SectionLabel extends StatelessWidget {
  const _SectionLabel({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: Tk.spaceSm),
      child: Text(
        text,
        style: TextStyle(
          fontSize: Tk.fzSm,
          fontWeight: FontWeight.w600,
          letterSpacing: 1.1,
          color: context.tk.ink3,
        ),
      ),
    );
  }
}
