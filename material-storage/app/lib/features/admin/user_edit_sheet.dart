/// 编辑用户表单(B8 功能点 2;web EditUserModal 移动版):详情回显后才可保存
/// (防空 group_ids 全量同步清光所属组——web 双保险同款);email 留空提交=
/// 显式 null 清空(D6),group_ids 全量同步(D3);登录名只读。
/// §13 增量(2026-11-16):非 admin(被授权组成员,仅可编辑自建用户)组字段
/// 数据源切换——仅 me.userCreateGroups 范围内本地选择(groups 接口 admin-only,
/// 非 admin 403),预填=当前所属 ∩ 授权范围,提交体不变(后端 422
/// invalid_group_ids / 403 归属兜底);admin 走 GroupMultiSelect 远程搜索不变。
/// 创建人增量(2026-12-07):admin 编辑态增「创建人」UserPickerField 单选
/// (回显 detail.createdBy,仅实际变更时携带 created_by 提交;非 admin 不渲染,
/// 后端 403 强拦截)。
library;

import 'package:flutter/material.dart';

import '../../core/api/ms_api.dart';
import '../../core/session.dart';
import '../../models/models.dart';
import '../../theme/context_tk.dart';
import '../../theme/tokens.dart';
import '../../widgets/form_text_field.dart';
import '../../widgets/pickers/user_picker_field.dart';
import 'admin_form_skeleton.dart';
import 'group_multi_select.dart';
import 'user_form_sheets.dart' show RestrictedGroupSelectField;

/// 打开编辑表单;返回是否成功提交(调用方据此刷新列表)。
Future<bool> showEditUserSheet(BuildContext context, DirectoryUser user) async {
  final ok = await showModalBottomSheet<bool>(
    context: context,
    showDragHandle: true,
    isScrollControlled: true,
    builder: (_) => _EditUserSheet(user: user),
  );
  return ok ?? false;
}

class _EditUserSheet extends StatefulWidget {
  const _EditUserSheet({required this.user});

  final DirectoryUser user;

  @override
  State<_EditUserSheet> createState() => _EditUserSheetState();
}

class _EditUserSheetState extends State<_EditUserSheet> {
  late final TextEditingController _name = TextEditingController(
    text: widget.user.name,
  );
  late final TextEditingController _email = TextEditingController(
    text: widget.user.email ?? '',
  );
  // §13 增量:非 admin 组字段受限本地多选(数据源 me.userCreateGroups),
  // admin 仍 GroupMultiSelect 远程搜索(建号 sheet 同款双轨)。
  late final _restricted = !(session.me?.isSystemAdmin ?? false);
  late final _allowedGroups =
      session.me?.userCreateGroups ?? const <GroupBrief>[];
  List<DirectoryGroup> _groups = const []; // admin 选择值(GroupMultiSelect)
  List<GroupBrief> _picked = const []; // 非 admin 选择值(受限本地多选)
  // 创建人选择值(2026-12-07 F7):仅 admin 渲染 UserPickerField 单选;
  // _load 回显 detail.createdBy(不在 /users 前 20 条或已停用也显姓名不裸 UUID)。
  List<UserBrief> _creator = const [];
  DirectoryUserDetail? _detail;
  String? _error;
  var _submitting = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final d = await session.api!.directory.getUser(widget.user.id);
      if (!mounted) return;
      // 非 admin 不打 groups 接口(admin-only 403):预填=当前所属组 ∩
      // 授权目标组(越界组无名称可显,保存全量同步时按提交终态移除)。
      if (_restricted) {
        setState(() {
          _detail = d;
          _picked = [
            for (final g in _allowedGroups)
              if (d.groupIds.contains(g.id)) g,
          ];
        });
        return;
      }
      final all = await session.api!.directory.listGroups(limit: 200);
      if (!mounted) return;
      setState(() {
        _detail = d;
        _groups = all.where((g) => d.groupIds.contains(g.id)).toList();
        // 创建人回显(2026-12-07 F7):preset 只带 {id, name},姓名缺失显「—」
        _creator = d.createdBy == null
            ? const []
            : [UserBrief(id: d.createdBy!, name: d.createdByName ?? '—')];
      });
    } catch (_) {
      if (!mounted) return;
      setState(() => _error = '详情加载失败,请关闭后重试(未回显前不可保存)');
    }
  }

  Future<void> _submit() async {
    final name = _name.text.trim();
    final err = requiredValidator(name);
    if (err != null || _submitting) {
      if (err != null) setState(() => _error = err);
      return;
    }
    setState(() {
      _submitting = true;
      _error = null;
    });
    // 改创建人(2026-12-07 F7/F9):仅 admin 且实际变更时携带(未改不传,
    // 防误触发后端 422/冗余审计 diff);非 admin 恒 null(手拼 403 后端兜底)。
    final nextCreatorId = (!_restricted && _creator.isNotEmpty)
        ? _creator.first.id
        : null;
    final changedCreatorId =
        (nextCreatorId != null && nextCreatorId != _detail?.createdBy)
        ? nextCreatorId
        : null;
    try {
      await session.api!.directory.updateUser(
        widget.user.id,
        name: name,
        email: _email.text.trim().isEmpty ? null : _email.text.trim(),
        // 全量同步终态不变(D3);非 admin 提交=受限多选勾选集合
        // (⊆ 授权目标组,越界组随之移除,后端 422 invalid_group_ids 兜底)。
        groupIds: _restricted
            ? [for (final g in _picked) g.id]
            : [for (final g in _groups) g.id],
        createdBy: changedCreatorId,
      );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _submitting = false;
        _error = e.message; // 422 invalid_group_ids 透传
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _submitting = false;
        _error = errorMessage(e, '保存失败,请稍后重试');
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final tk = context.tk;
    final detail = _detail;
    return FormSkeleton(
      title: '编辑用户 — ${widget.user.name}',
      submitLabel: '保存',
      submitting: _submitting,
      onSubmit: _submit,
      error: _error,
      submitEnabled: detail != null,
      children: [
        if (detail == null)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 24),
            child: Center(child: CircularProgressIndicator()),
          )
        else ...[
          Text(
            '登录名:${detail.username ?? '—'}(创建后不可改)',
            style: TextStyle(fontSize: Tk.fzMd, color: tk.ink3),
          ),
          const SizedBox(height: 10),
          AppTextField(controller: _name, label: '姓名'),
          const SizedBox(height: 10),
          AppTextField(
            controller: _email,
            label: '邮箱',
            hint: '留空提交 = 清空邮箱',
            keyboardType: TextInputType.emailAddress,
          ),
          const SizedBox(height: 10),
          // 创建人字段(2026-12-07 F7):仅 admin 渲染;allowClear=false
          // (后端 D5 不允许清空创建人)
          if (!_restricted) ...[
            UserPickerField(
              value: _creator,
              multiple: false,
              label: '创建人',
              hint: '选择创建人',
              allowClear: false,
              onChanged: (v) => setState(() => _creator = v),
            ),
            const SizedBox(height: 10),
          ],
          if (_restricted)
            RestrictedGroupSelectField(
              allowed: _allowedGroups,
              value: _picked,
              onChanged: (v) => setState(() => _picked = v),
            )
          else
            GroupMultiSelect(
              value: _groups,
              onChanged: (v) => setState(() => _groups = v),
            ),
          const SizedBox(height: 6),
          Text(
            '保存按此处勾选全量同步;移出组将立即失去该组授予的全部权限',
            style: TextStyle(fontSize: Tk.fzMd, color: tk.ink3),
          ),
        ],
      ],
    );
  }
}
