/// 订阅页单测(project-subscription-notify §8 App 口径):列表渲染(项目名/
/// code/渠道徽标/webhook 打码/时间/计数)/空态/新建校验链(项目必选 → 渠道
/// 至少一项 → 企微必配官方域 webhook)→ 成功创建重拉/编辑(项目只读、channels
/// 预选、PATCH 入参)/删除(取消不动、确认后 DELETE 重拉)/加载失败 ErrorView 重试。
/// Fake 订阅 API 继承真实域类,staged 编排同 api_harness 惯例。
library;

import 'package:flutter/material.dart' hide Badge;
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/ms_api.dart';
import 'package:ms_app/core/api/subscriptions_api.dart';
import 'package:ms_app/core/session.dart';
import 'package:ms_app/features/subscriptions/subscriptions_page.dart';
import 'package:ms_app/models/models.dart';
import 'package:ms_app/models/subscription.dart';
import 'package:ms_app/widgets/buttons.dart';
import 'package:ms_app/widgets/error_view.dart';
import 'package:ms_app/widgets/form_text_field.dart';

import '../helpers/api_harness.dart';

const _kWebhook =
    'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abcd1234-1111-2222-3333-444444444444';

Subscription subOf(
  String id,
  String pid,
  String name, {
  List<String> channels = const ['app'],
  String? webhook,
}) =>
    Subscription(
      id: id,
      projectId: pid,
      projectName: name,
      projectCode: 'P-$pid',
      channels: channels,
      wecomWebhook: webhook,
      createdAt: '2026-12-01T10:00:00Z',
      updatedAt: '2026-12-02T09:30:00Z',
    );

/// 记录式假订阅 API(继承真实域类;staged 编排同 Fake 族惯例)。
class _FakeSubscriptionsApi extends SubscriptionsApi {
  _FakeSubscriptionsApi(super.api);

  int listCalls = 0;
  final createCalls =
      <({List<String> projectIds, List<String> channels, String? wecomWebhook})>[];
  final updateCalls =
      <({String id, List<String>? channels, String? wecomWebhook})>[];
  final deleteCalls = <String>[];

  Object? listStaged;
  Object? createStaged;
  Object? updateStaged;
  Object? deleteStaged;

  @override
  Future<List<Subscription>> list() async {
    listCalls++;
    if (listStaged is Exception) throw listStaged!;
    // List.from 拷贝:容忍 `const []`(List<dynamic>)直赋,免 as 泛型收窄抛错
    return List<Subscription>.from(listStaged as List? ?? const []);
  }

  @override
  Future<List<Subscription>> create({
    required List<String> projectIds,
    required List<String> channels,
    String? wecomWebhook,
  }) async {
    createCalls.add((
      projectIds: projectIds,
      channels: channels,
      wecomWebhook: wecomWebhook,
    ));
    return settleStaged(createStaged, const <Subscription>[]);
  }

  @override
  Future<Subscription> update({
    required String id,
    List<String>? channels,
    String? wecomWebhook,
  }) async {
    updateCalls.add((id: id, channels: channels, wecomWebhook: wecomWebhook));
    return settleStaged(
      updateStaged,
      subOf(id, 'p1', '项目甲'),
    );
  }

  @override
  Future<void> delete(String id) async {
    deleteCalls.add(id);
    if (deleteStaged is Exception) throw deleteStaged!;
  }
}

/// FakeMsApi 变体:订阅域注入假实现(其余域沿用 harness 既有假族)。
class _SubMsApi extends FakeMsApi {
  late final _subscriptions = _FakeSubscriptionsApi(this);

  @override
  _FakeSubscriptionsApi get subscriptions => _subscriptions;
}

void main() {
  testWidgets('列表渲染:项目名/code/渠道徽标/webhook 打码/时间/计数', (tester) async {
    final _SubMsApi api = _SubMsApi();
    installFakeApi(api);
    addTearDown(() => session.api = null);
    api.subscriptions.listStaged = [
      subOf('s1', 'p1', '项目甲',
          channels: const ['app', 'wecom'], webhook: _kWebhook),
      subOf('s2', 'p2', '项目乙'),
    ];

    await tester.pumpWidget(const MaterialApp(home: SubscriptionsPage()));
    await tester.pumpAndSettle();

    expect(find.text('项目甲'), findsOneWidget);
    expect(find.text('项目乙'), findsOneWidget);
    expect(find.text('P-p1'), findsOneWidget, reason: '项目编号随行展示');
    expect(find.text('2 条订阅'), findsOneWidget, reason: '页头计数副标题');
    expect(find.text('App 提醒'), findsNWidgets(2), reason: '两行均含 app 渠道徽标');
    expect(find.text('企业微信机器人'), findsOneWidget, reason: '仅 s1 含 wecom 徽标');
    expect(find.textContaining('key=abcd1234'), findsOneWidget,
        reason: 'webhook 打码只露 key 前 8 位');
    expect(find.textContaining('更新于'), findsNWidgets(2));
  });

  testWidgets('空态:暂无订阅 + 新建入口(页头/空态各一)', (tester) async {
    final _SubMsApi api = _SubMsApi();
    installFakeApi(api);
    addTearDown(() => session.api = null);
    api.subscriptions.listStaged = const [];

    await tester.pumpWidget(const MaterialApp(home: SubscriptionsPage()));
    await tester.pumpAndSettle();

    expect(find.text('暂无订阅'), findsOneWidget);
    expect(find.text('新建订阅'), findsNWidgets(2));
  });

  testWidgets('加载失败 → ErrorView,重试成功恢复列表', (tester) async {
    final _SubMsApi api = _SubMsApi();
    installFakeApi(api);
    addTearDown(() => session.api = null);
    api.subscriptions.listStaged = ApiException(500, 'boom');

    await tester.pumpWidget(const MaterialApp(home: SubscriptionsPage()));
    await tester.pumpAndSettle();
    expect(find.byType(ErrorView), findsOneWidget);
    expect(find.textContaining('boom'), findsOneWidget, reason: '5xx detail 透出');

    api.subscriptions.listStaged = [subOf('s1', 'p1', '项目甲')];
    await tester.tap(find.text('重试'));
    await tester.pumpAndSettle();
    expect(find.text('项目甲'), findsOneWidget);
  });

  testWidgets('新建:校验链(项目→渠道→webhook)→ 成功创建并重拉', (tester) async {
    final _SubMsApi api = _SubMsApi();
    installFakeApi(api);
    addTearDown(() => session.api = null);
    api.subscriptions.listStaged = [
      subOf('s1', 'p1', '项目甲'),
    ];
    api.projects.listStaged = [
      Project(id: 'p1', name: '项目甲', code: 'PA'),
      Project(id: 'p2', name: '项目乙', code: 'PB'),
      Project(id: 'p3', name: '项目丙', code: 'PC'),
    ];

    await tester.pumpWidget(const MaterialApp(home: SubscriptionsPage()));
    await tester.pumpAndSettle();

    await tester.tap(find.text('新建订阅'));
    await tester.pumpAndSettle();
    // 项目多选列表:已订阅项目置灰标「已订阅」,其余可勾
    // (「项目甲」在列表与身后行卡各一份,共 2)
    expect(find.text('项目甲'), findsNWidgets(2));
    expect(find.text('已订阅'), findsOneWidget);
    expect(find.text('项目乙'), findsOneWidget);
    expect(find.text('项目丙'), findsOneWidget);

    Future<void> tapSubmit() async {
      final btn = find.textContaining('创建订阅');
      await tester.ensureVisible(btn);
      await tester.pumpAndSettle();
      await tester.tap(btn);
      await tester.pumpAndSettle();
    }

    // ① 什么都没选:项目必选
    await tapSubmit();
    expect(find.text('至少选择 1 个项目'), findsOneWidget);

    Future<void> tapVisible(Finder f) async {
      await tester.ensureVisible(f.first);
      await tester.pumpAndSettle();
      await tester.tap(f.first);
      await tester.pumpAndSettle();
    }

    // ② 勾项目乙、去掉默认 App 渠道:渠道至少一项
    await tapVisible(find.text('项目乙'));
    await tapVisible(find.widgetWithText(CheckboxListTile, 'App 提醒'));
    await tapSubmit();
    expect(find.text('至少选择一种通知方式'), findsOneWidget);

    // ③ 勾企微但缺 webhook:必填校验
    await tapVisible(find.widgetWithText(CheckboxListTile, '企业微信机器人'));
    await tapSubmit();
    expect(find.textContaining('官方域名'), findsOneWidget);

    // ④ webhook 格式错(非官方域):正则拦截
    await tester.enterText(find.byType(AppTextField), 'https://evil.example/x');
    await tester.pumpAndSettle();
    await tapSubmit();
    expect(find.textContaining('官方域名'), findsOneWidget);

    // ⑤ 合法 webhook:创建成功(pop + 重拉)
    await tester.enterText(find.byType(AppTextField), _kWebhook);
    await tester.pumpAndSettle();
    await tapSubmit();
    await tester.pumpAndSettle();
    expect(find.textContaining('创建订阅'), findsNothing,
        reason: '成功后表单弹层关闭');
    expect(api.subscriptions.createCalls.single.projectIds, ['p2']);
    expect(api.subscriptions.createCalls.single.channels, ['wecom']);
    expect(api.subscriptions.createCalls.single.wecomWebhook, _kWebhook);
    expect(api.subscriptions.listCalls, 2, reason: '初始 + 创建成功后重拉');
  });

  testWidgets('编辑:项目只读、渠道/webhook 预选预填,保存调 PATCH', (tester) async {
    final _SubMsApi api = _SubMsApi();
    installFakeApi(api);
    addTearDown(() => session.api = null);
    api.subscriptions.listStaged = [
      subOf('s1', 'p1', '项目甲',
          channels: const ['app', 'wecom'], webhook: _kWebhook),
    ];

    await tester.pumpWidget(const MaterialApp(home: SubscriptionsPage()));
    await tester.pumpAndSettle();

    await tester.tap(find.text('项目甲'));
    await tester.pumpAndSettle();
    expect(find.text('项目不可改'), findsOneWidget, reason: '编辑态项目只读');
    expect(find.text('选择项目(可多选)'), findsNothing, reason: '编辑态无项目多选列表');
    expect(find.text(_kWebhook), findsOneWidget, reason: 'webhook 预填');

    // 去掉企微渠道 → 保存:PATCH 只带 channels,webhook 不随传(后端保留库内值)
    await tester.ensureVisible(
      find.widgetWithText(CheckboxListTile, '企业微信机器人'),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(CheckboxListTile, '企业微信机器人'));
    await tester.pumpAndSettle();
    final save = find.text('保存修改');
    await tester.ensureVisible(save);
    await tester.pumpAndSettle();
    await tester.tap(save);
    await tester.pumpAndSettle();

    expect(api.subscriptions.updateCalls.single.id, 's1');
    expect(api.subscriptions.updateCalls.single.channels, ['app']);
    expect(api.subscriptions.updateCalls.single.wecomWebhook, isNull);
    expect(find.text('保存修改'), findsNothing, reason: '保存成功弹层关闭');
    expect(api.subscriptions.listCalls, 2, reason: '初始 + 保存成功后重拉');
  });

  testWidgets('删除:取消不动;确认后 DELETE + 重拉', (tester) async {
    final _SubMsApi api = _SubMsApi();
    installFakeApi(api);
    addTearDown(() => session.api = null);
    api.subscriptions.listStaged = [
      subOf('s1', 'p1', '项目甲'),
      subOf('s2', 'p2', '项目乙'),
    ];

    await tester.pumpWidget(const MaterialApp(home: SubscriptionsPage()));
    await tester.pumpAndSettle();

    // 取消:不调用
    await tester.tap(find.byKey(const ValueKey('sub-del-s1')));
    await tester.pumpAndSettle();
    expect(find.textContaining('删除订阅「项目甲」'), findsOneWidget);
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
    expect(api.subscriptions.deleteCalls, isEmpty);

    // 确认:DELETE + toast + 重拉
    await tester.tap(find.byKey(const ValueKey('sub-del-s1')));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(DangerButton, '删除'));
    await tester.pumpAndSettle();
    expect(api.subscriptions.deleteCalls, ['s1']);
    expect(api.subscriptions.listCalls, 2, reason: '删除成功后重拉');
    // 清 toast 自动销毁 timer(2.4s + 退场动画),防用例收尾 pending timer
    await tester.pump(const Duration(milliseconds: 2500));
    await tester.pumpAndSettle();
  });

  testWidgets('删除失败:toast 报错,列表保留', (tester) async {
    final _SubMsApi api = _SubMsApi();
    installFakeApi(api);
    addTearDown(() => session.api = null);
    api.subscriptions.listStaged = [subOf('s1', 'p1', '项目甲')];
    api.subscriptions.deleteStaged = ApiException(500, 'boom');

    await tester.pumpWidget(const MaterialApp(home: SubscriptionsPage()));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('sub-del-s1')));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(DangerButton, '删除'));
    await tester.pumpAndSettle();
    expect(find.textContaining('boom'), findsOneWidget, reason: '失败 detail 透出');
    expect(find.text('项目甲'), findsOneWidget, reason: '失败不删行');
    await tester.pump(const Duration(milliseconds: 2500));
    await tester.pumpAndSettle();
  });
}
