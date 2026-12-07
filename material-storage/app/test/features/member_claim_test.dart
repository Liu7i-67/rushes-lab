/// 认领成员 + 管理员修改创建人 + 审计标签(docs/qdev/2026-12-07-member-claim-and-audit-search.md
/// §6.3 A1-A3)widget/纯逻辑测试:
/// - A1 认领入口与三态:被授权用户(me.isUserManager,弱门 `is_user_manager ??
///   is_system_admin`)用户页可见「认领成员」入口、普通成员不可见;认领弹层
///   未查询引导态 → 查询后三态卡片(claimable 可点弹二次确认并调 claimUser /
///   ineligible 置灰不可点「你无法认领该成员」/ alreadyClaimed 置灰「该成员
///   已被认领 + 创建人:xxx」);claimUser 抛 ApiException 时 toast 透传文案。
/// - A2 创建人字段:管理员编辑 sheet 展示「创建人」UserPickerField 且回显
///   detail.createdBy 姓名,仅选择变化时 updateUser 携带 created_by(未改不传);
///   非 admin 编辑 sheet 不渲染该字段。
/// - A3 审计标签:auditEventLabel('user_claimed')='成员认领'、kAuditEventTypes
///   含 user_claimed、kAuditDetailKeyLabels 补创建人相关键中文映射。
///
/// 假 API 族本文件自持(照 user_delegation_test.dart 记录式桩风格,继承
/// harness FakeMsApi 仅覆写 directory 域);ClaimableUser 等经 fromJson 构造
/// (锁 §4.1.4 线协议)。异步等待沿既有惯例 pumpAndSettle;toast 自动销毁
/// timer(2400ms)收尾 pump 固定时长排空(照 toast_polish2_test drain 正例)。
library;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/directory_api.dart' show DirectoryApi;
import 'package:ms_app/core/api/ms_api.dart' show ApiException;
import 'package:ms_app/core/session.dart';
import 'package:ms_app/features/admin/admin_users_page.dart';
import 'package:ms_app/features/admin/audit_labels.dart';
import 'package:ms_app/models/models.dart';

import '../helpers/api_harness.dart' show FakeMsApi;

// ── 假 API 族(记录式;directory 域含认领两端点与 updateUser.createdBy)──────

class FakeClaimDirectoryApi extends DirectoryApi {
  FakeClaimDirectoryApi(super.api);

  Object? usersStaged;
  Object? userDetailStaged;
  List<DirectoryGroup> groupResult = const [];
  List<ClaimableUser> claimableResult = const [];

  /// claimUser 结果编排:Exception(如 409)则抛,否则假成功。
  Object? claimStaged;

  final claimSearchCalls = <String>[];
  final claimCalls = <String>[];
  final updateCalls = <Map<String, dynamic>>[];

  @override
  Future<DirectoryUsersPage> listUsers({
    String q = '',
    bool? isActive,
    int limit = 20,
    int offset = 0,
  }) async {
    final staged = usersStaged;
    if (staged is Exception) throw staged;
    return staged as DirectoryUsersPage? ??
        DirectoryUsersPage(items: const [], total: 0);
  }

  @override
  Future<DirectoryUserDetail> getUser(String userId) async {
    final staged = userDetailStaged;
    if (staged is Exception) throw staged;
    return staged as DirectoryUserDetail? ?? _detailOf(userId);
  }

  @override
  Future<DirectoryUser> updateUser(
    String userId, {
    required String name,
    Object? email,
    required List<String> groupIds,
    String? createdBy,
  }) async {
    updateCalls.add({
      'id': userId,
      'name': name,
      'email': email,
      'group_ids': groupIds,
      'created_by': createdBy,
    });
    return _userOf(userId);
  }

  @override
  Future<List<DirectoryGroup>> listGroups({
    String q = '',
    int limit = 50,
    int offset = 0,
  }) async {
    return groupResult;
  }

  @override
  Future<ClaimableUsersResult> searchClaimableUsers(
    String q, {
    int limit = 20,
  }) async {
    claimSearchCalls.add(q);
    return ClaimableUsersResult(
      items: claimableResult,
      total: claimableResult.length,
    );
  }

  @override
  Future<DirectoryUser> claimUser(String userId) async {
    claimCalls.add(userId);
    if (claimStaged is Exception) throw claimStaged!;
    return _userOf(userId);
  }
}

class FakeClaimMsApi extends FakeMsApi {
  late final _directory = FakeClaimDirectoryApi(this);

  @override
  FakeClaimDirectoryApi get directory => _directory;
}

FakeClaimMsApi _install() {
  final api = FakeClaimMsApi();
  session.api = api;
  addTearDown(() {
    session.api = null;
    session.me = null;
  });
  return api;
}

// ── 造数助手 ─────────────────────────────────────────────────────────────────

/// 被授权组长(弱门 is_user_manager=true;admin 恒 true 经回落)。
Me _delegatedMe() => Me.fromJson({
  'id': 'u9',
  'name': '组长小王',
  'is_system_admin': false,
  'is_user_manager': true,
  'user_create_groups': [
    {'id': 'ga', 'name': 'A组'},
  ],
});

Me _adminMe() =>
    Me.fromJson({'id': 'u1', 'name': '系统管理员', 'is_system_admin': true});

Me _plainMe() =>
    Me.fromJson({'id': 'u0', 'name': '普通成员', 'is_system_admin': false});

DirectoryUser _userOf(String id, {String? createdByName}) => DirectoryUser(
  id: id,
  username: 'u$id',
  name: '用户$id',
  email: '$id@x.com',
  isActive: true,
  mustChangePassword: false,
  createdAt: '2026-12-07T08:00:00Z',
  createdByName: createdByName,
);

DirectoryUserDetail _detailOf(
  String id, {
  String? createdBy,
  String? createdByName,
}) => DirectoryUserDetail(
  id: id,
  username: 'u$id',
  name: '用户$id',
  email: '$id@x.com',
  isActive: true,
  mustChangePassword: false,
  createdAt: '2026-12-07T08:00:00Z',
  groupIds: const [],
  groupNames: const [],
  createdBy: createdBy,
  createdByName: createdByName,
);

/// 认领搜索结果行(经 fromJson 锁线协议:claim_status 三态/created_by_name)。
ClaimableUser _claimOf(
  String id,
  String name,
  String status, {
  String? createdByName,
}) => ClaimableUser.fromJson({
  'id': id,
  'username': 'u$id',
  'name': name,
  'is_active': true,
  'group_names': const ['A组'],
  'claim_status': status,
  'created_by_name': createdByName,
});

/// 排空 toast 自动销毁 timer + 退场动画(toast_polish2_test drain 同款)。
Future<void> _drainToast(WidgetTester tester) async {
  await tester.pump(const Duration(seconds: 4));
  await tester.pumpAndSettle();
}

/// 行菜单「编辑」入口(scope 到 BottomSheet,页面 chip 轨无同名项)。
Finder get _editInMenu =>
    find.descendant(of: find.byType(BottomSheet), matching: find.text('编辑'));

/// 认领入口定位(doc §4.3.2 主形 IconButton+tooltip「认领成员」;兼容
/// 「带文字的轻按钮」变体——tooltip 缺席时回落同名文案)。
Finder _claimEntry() {
  final byTooltip = find.byTooltip('认领成员');
  return byTooltip.evaluate().isNotEmpty ? byTooltip : find.text('认领成员');
}

// ── 用例 ─────────────────────────────────────────────────────────────────────

void main() {
  // A1-入口:弱门 is_user_manager ?? is_system_admin(D4:admin 也展示)。
  testWidgets('A1:认领入口 — 被授权组长/admin 可见「认领成员」,普通成员不可见', (tester) async {
    final api = _install();
    api.directory.usersStaged = DirectoryUsersPage(items: const [], total: 0);

    session.me = _plainMe();
    await tester.pumpWidget(const MaterialApp(home: AdminUsersPage()));
    await tester.pumpAndSettle();
    expect(_claimEntry(), findsNothing);

    session.me = _delegatedMe();
    await tester.pumpWidget(const MaterialApp(home: AdminUsersPage()));
    await tester.pumpAndSettle();
    expect(_claimEntry(), findsOneWidget);

    session.me = _adminMe();
    await tester.pumpWidget(const MaterialApp(home: AdminUsersPage()));
    await tester.pumpAndSettle();
    expect(_claimEntry(), findsOneWidget);
  });

  // A1-三态:未查询引导态无结果;查询后 claimable 可点弹二次确认并触发
  // claimUser;ineligible/alreadyClaimed 置灰不可点,文案按 D7(越权不回显
  // 创建人;已认领回显创建人姓名)。
  testWidgets('A1:认领弹层三态 — claimable 确认后调 claimUser;两置灰态文案与不可点', (
    tester,
  ) async {
    final api = _install();
    session.me = _delegatedMe();
    api.directory.claimableResult = [
      _claimOf('m1', '王组长', 'claimable'),
      _claimOf('m2', '李越权', 'ineligible'),
      _claimOf('m3', '赵已认领', 'already_claimed', createdByName: 'Evan'),
    ];
    await tester.pumpWidget(const MaterialApp(home: AdminUsersPage()));
    await tester.pumpAndSettle();

    // 打开始末态:无结果行,查询按钮在场
    await tester.tap(_claimEntry());
    await tester.pumpAndSettle();
    expect(find.text('王组长'), findsNothing);
    expect(find.widgetWithText(FilledButton, '查询'), findsOneWidget);
    expect(api.directory.claimSearchCalls, isEmpty);

    // 输入关键词 → 点击「查询」→ 三态卡片渲染(查询钮空白禁用,enterText
    // 后需 pump 一帧让按钮听 controller 重建启用,再点才触发)
    final sheetField = find.descendant(
      of: find.byType(BottomSheet),
      matching: find.byType(TextField),
    );
    await tester.enterText(sheetField.first, '王');
    await tester.pump();
    await tester.tap(find.widgetWithText(FilledButton, '查询'));
    await tester.pumpAndSettle();

    expect(api.directory.claimSearchCalls.last, '王');
    expect(find.text('王组长'), findsOneWidget);
    expect(find.text('你无法认领该成员'), findsOneWidget);
    expect(find.text('该成员已被认领'), findsOneWidget);
    expect(find.text('创建人：Evan'), findsOneWidget, reason: '已认领回显创建人姓名');

    // ineligible:降透明度置灰,点击不弹确认、不触发认领
    final grey = tester.widget<Opacity>(
      find.ancestor(of: find.text('李越权'), matching: find.byType(Opacity)).first,
    );
    expect(grey.opacity, lessThan(1.0));
    await tester.ensureVisible(find.text('李越权'));
    await tester.pump();
    await tester.tap(find.text('李越权'));
    await tester.pumpAndSettle();
    expect(find.textContaining('确认认领'), findsNothing);
    expect(api.directory.claimCalls, isEmpty);

    // alreadyClaimed:同样不可点
    await tester.ensureVisible(find.text('赵已认领'));
    await tester.pump();
    await tester.tap(find.text('赵已认领'));
    await tester.pumpAndSettle();
    expect(find.textContaining('确认认领'), findsNothing);
    expect(api.directory.claimCalls, isEmpty);

    // claimable:点击 → 二次确认弹窗 → 确认 → claimUser('m1')
    await tester.ensureVisible(find.text('王组长'));
    await tester.pump();
    await tester.tap(find.text('王组长'));
    await tester.pumpAndSettle();
    expect(find.text('确认认领 王组长?'), findsOneWidget);
    expect(find.textContaining('创建人将变更为你'), findsOneWidget);
    await tester.tap(find.widgetWithText(FilledButton, '确认认领'));
    await tester.pumpAndSettle();
    expect(api.directory.claimCalls, ['m1']);

    await _drainToast(tester);
  });

  // A1-失败:claimUser 抛 ApiException(409 并发抢占)→ toast 透传错误文案。
  testWidgets('A1:认领失败 — claimUser 抛 ApiException,toast 显示错误文案', (
    tester,
  ) async {
    final api = _install();
    session.me = _delegatedMe();
    api.directory.claimableResult = [_claimOf('m1', '王组长', 'claimable')];
    api.directory.claimStaged = ApiException(409, '该成员已被 张三 认领');
    await tester.pumpWidget(const MaterialApp(home: AdminUsersPage()));
    await tester.pumpAndSettle();

    await tester.tap(_claimEntry());
    await tester.pumpAndSettle();
    await tester.enterText(
      find
          .descendant(
            of: find.byType(BottomSheet),
            matching: find.byType(TextField),
          )
          .first,
      '王',
    );
    await tester.pump(); // 查询钮空白禁用,重建启用后再点
    await tester.tap(find.widgetWithText(FilledButton, '查询'));
    await tester.pumpAndSettle();

    await tester.tap(find.text('王组长'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, '确认认领'));
    await tester.pumpAndSettle();

    expect(api.directory.claimCalls, ['m1']);
    expect(find.textContaining('该成员已被 张三 认领'), findsOneWidget);

    await _drainToast(tester);
  });

  // A2:admin 编辑 sheet「创建人」UserPickerField — 回显 detail.createdBy 姓名;
  // 不动不携带(tri-state,防 null/停用误触发校验);仅变更时 PATCH 带 created_by。
  testWidgets('A2:admin 编辑 — 创建人回显姓名;未改保存不携带 created_by;改选后才携带', (
    tester,
  ) async {
    final api = _install();
    session.me = _adminMe();
    api.directory.usersStaged = DirectoryUsersPage(
      items: [_userOf('1', createdByName: 'Evan')],
      total: 1,
    );
    api.directory.userDetailStaged = _detailOf(
      '1',
      createdBy: 'evan-id',
      createdByName: 'Evan',
    );
    api.users.userResult = [UserBrief(id: 'u2', name: '李四')];
    await tester.pumpWidget(const MaterialApp(home: AdminUsersPage()));
    await tester.pumpAndSettle();

    // 打开编辑 sheet:创建人字段在场且回显创建人姓名
    await tester.tap(find.text('用户1'));
    await tester.pumpAndSettle();
    await tester.tap(_editInMenu);
    await tester.pumpAndSettle();
    expect(find.text('创建人'), findsOneWidget);
    expect(find.text('Evan'), findsOneWidget);

    // ① 未动创建人直接保存 → updateUser 不携带 created_by
    await tester.ensureVisible(find.text('保存'));
    await tester.pump();
    await tester.tap(find.text('保存'));
    await tester.pumpAndSettle();
    expect(api.directory.updateCalls.single['id'], '1');
    expect(api.directory.updateCalls.single['created_by'], isNull);

    // ② 重开编辑 → 点创建人字段弹远程搜索弹层 → 单选「点选即关」改选李四
    await tester.tap(find.text('用户1'));
    await tester.pumpAndSettle();
    await tester.tap(_editInMenu);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Evan'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('李四'));
    await tester.pumpAndSettle();
    expect(find.text('李四'), findsOneWidget, reason: '改选后字段回显新创建人');

    // 保存 → 仅本次携带 created_by = 新创建人 id
    await tester.ensureVisible(find.text('保存'));
    await tester.pump();
    await tester.tap(find.text('保存'));
    await tester.pumpAndSettle();
    expect(api.directory.updateCalls, hasLength(2));
    expect(api.directory.updateCalls.last['created_by'], 'u2');
  });

  // A2:非 admin 编辑 sheet 完全不渲染「创建人」字段(F7;后端 403 强拦截兜底)。
  testWidgets('A2:非 admin 编辑 — 不渲染创建人字段,提交体不带 created_by', (tester) async {
    final api = _install();
    session.me = _delegatedMe();
    api.directory.usersStaged = DirectoryUsersPage(
      items: [_userOf('1', createdByName: 'Evan')],
      total: 1,
    );
    api.directory.userDetailStaged = _detailOf(
      '1',
      createdBy: 'evan-id',
      createdByName: 'Evan',
    );
    await tester.pumpWidget(const MaterialApp(home: AdminUsersPage()));
    await tester.pumpAndSettle();

    await tester.tap(find.text('用户1'));
    await tester.pumpAndSettle();
    await tester.tap(_editInMenu);
    await tester.pumpAndSettle();

    // 页面行卡「创建人：Evan」为整串文案,exact 匹配不误命中;字段标签/hint 均不在场
    expect(find.text('创建人'), findsNothing);
    expect(find.text('选择创建人'), findsNothing);
    expect(find.text('Evan'), findsNothing);

    await tester.ensureVisible(find.text('保存'));
    await tester.pump();
    await tester.tap(find.text('保存'));
    await tester.pumpAndSettle();
    expect(api.directory.updateCalls.single['created_by'], isNull);
  });

  // A3:审计标签(纯映射断言;web labels.ts 同文案对齐)。
  group('A3:审计标签', () {
    test('user_claimed 事件中文映射 = 成员认领(auditEventLabel 缺 key 回落兜底不误报)', () {
      expect(auditEventLabel('user_claimed'), '成员认领');
    });

    test('kAuditEventTypes 含 user_claimed(事件类型筛选全集回补)', () {
      expect(kAuditEventTypes, contains('user_claimed'));
    });

    test('kAuditDetailKeyLabels 补创建人相关键中文映射(认领/改创建人 details 键)', () {
      expect(kAuditDetailKeyLabels['created_by'], '创建人');
      expect(kAuditDetailKeyLabels['old_created_by'], '原创建人');
      expect(kAuditDetailKeyLabels['new_created_by'], '新创建人');
      expect(kAuditDetailKeyLabels['old_created_by_name'], '原创建人姓名');
      expect(kAuditDetailKeyLabels['new_created_by_name'], '新创建人姓名');
    });
  });
}
