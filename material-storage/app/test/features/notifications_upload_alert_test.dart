/// upload_alert 通知单测(project-subscription-notify F13/F15):
/// 1. 通知中心:kind 中文徽标「上传提醒」+ 点击跳对应项目文件夹页(仿
///    folder_invite 先例)+ 标已读;link 缺失落通用详情不盲跳;
/// 2. UnreadPoller:未读上涨触发 upload_alert 本地横幅(可注入 fake 出口,
///    不动插件真身)——冷启动首拍只建基线不扫(登录/回前台历史未读不轰炸);
///    前台上涨即扫 limit=10 弹「未读+未记录过+晚于水位」的新增(开 App 后
///    首条上传即横幅=验收主路径);非 upload_alert/已读项过滤;未上涨拍
///    不追加请求;stop() 复位后重新冷启动;
/// 3. Notifier.sendUploadAlert:注入出口直通(不受传输通知「后台才发」门控)、
///    权限被拒静默跳过。
library;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:ms_app/core/api/ms_api.dart';
import 'package:ms_app/core/api/notifications_api.dart';
import 'package:ms_app/core/polling_controller.dart';
import 'package:ms_app/core/session.dart';
import 'package:ms_app/features/notifications/notifications_page.dart';
import 'package:ms_app/models/models.dart';
import 'package:ms_app/services/notifier.dart';

import '../helpers/api_harness.dart';

/// 通知中心:中文徽标 + 跳转 + 标已读(与 folder_invite 同链路)。
void main() {
  group('通知中心 upload_alert(F13)', () {
    testWidgets('kind 徽标中文「上传提醒」;点击跳对应文件夹页并标已读', (tester) async {
      final api = installFakeApi();
      addTearDown(() => session.api = null);
      api.notifications.listStaged = NotificationsList(
        items: [
          notificationOf(
            'n1',
            kind: 'upload_alert',
            link:
                'https://bucket.taoxiplan.com/ms-static/web/projects/p1/folders/f1',
          ),
        ],
        total: 1,
        unreadCount: 1,
      );
      api.projects.listStaged = [
        Project(id: 'p1', name: '项目一', code: 'P1', myRoles: const ['viewer']),
      ];
      Object? foldersArgs;
      await tester.pumpWidget(
        MaterialApp(
          onGenerateRoute: (s) {
            if (s.name == '/folders') foldersArgs = s.arguments;
            return MaterialPageRoute(
              builder: (_) => const Scaffold(body: Text('FoldersT')),
            );
          },
          home: const NotificationsPage(),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('上传提醒'), findsOneWidget, reason: 'kind 中文映射');

      await tester.tap(find.text('标题n1'));
      await tester.pumpAndSettle();
      expect(foldersArgs, ('p1', '项目一', const <String>['viewer']),
          reason: 'upload_alert 与 folder_invite 同链路:link 解析+/projects 反查');
      expect(find.text('FoldersT'), findsOneWidget);
      expect(api.notifications.markReadCalls.single.ids, ['n1'],
          reason: '跳转同时标已读(与既有行为一致)');
    });

    testWidgets('link 缺失/项目不可见 → 通用详情,不盲跳', (tester) async {
      final api = installFakeApi();
      addTearDown(() => session.api = null);
      api.notifications.listStaged = NotificationsList(
        items: [notificationOf('n1', kind: 'upload_alert')],
        total: 1,
        unreadCount: 1,
      );
      Object? foldersArgs;
      await tester.pumpWidget(
        MaterialApp(
          onGenerateRoute: (s) {
            if (s.name == '/folders') foldersArgs = s.arguments;
            return MaterialPageRoute(
              builder: (_) => const Scaffold(body: Text('FoldersT')),
            );
          },
          home: const NotificationsPage(),
        ),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.text('标题n1'));
      await tester.pumpAndSettle();
      expect(foldersArgs, isNull, reason: '无可跳转字段不盲跳');
      expect(find.byType(AlertDialog), findsOneWidget);
    });
  });

  group('UnreadPoller upload_alert 横幅(F15)', () {
    // 通知条目构造(带 createdAt 供水位断言;notificationOf 无时间参)。
    NotificationItem itemOf(
      String id, {
      String kind = 'upload_alert',
      bool unread = true,
      required String createdAt,
    }) => NotificationItem(
      id: id,
      kind: kind,
      title: '标题$id',
      body: '正文$id',
      readAt: unread ? null : '2026-12-03T00:00:00Z',
      createdAt: createdAt,
    );

    testWidgets('前台上涨弹横幅:首拍轻量口径/只弹新增/非 upload_alert 过滤/'
        '未上涨不追加请求(验收主路径:开 App 后首条上传即横幅)', (tester) async {
      await tester.pumpWidget(const SizedBox.shrink());
      final api = _AlertApi();
      final sent = <(String, String)>[];
      final p = UnreadPoller(
        sessionOverride: Session()
          ..api = api
          ..me = Me(id: 'u0', name: '甲'),
        api: api,
        uploadAlertSink: (t, b) async => sent.add((t, b)),
      );
      void stage(int unread, List<NotificationItem> items) {
        api.notifications.listStaged = NotificationsList(
          items: items,
          total: items.length,
          unreadCount: unread,
        );
      }

      // 拍 1(冷启动,零未读):仅 limit=1 轻量口径,不扫描、零横幅
      stage(0, const []);
      p.syncGate();
      await tester.pump();
      expect(api.notifications.limits, [1], reason: '冷启动拍不追加扫描请求');
      expect(sent, isEmpty);

      // 拍 2:未读 0→1 → 验收主路径:首条 upload_alert 即横幅
      stage(1, [itemOf('a1', createdAt: '2026-12-03T10:01:00Z')]);
      await tester.pump(const Duration(seconds: 30));
      expect(api.notifications.limits, [1, 1, 10], reason: '上涨才追加 limit=10 扫描');
      expect(sent, [('标题a1', '正文a1')]);

      // 拍 3:未读 1→3(新 a2 + 非 upload_alert + 已弹 a1)→ 只弹 a2
      stage(3, [
        itemOf('a2', createdAt: '2026-12-03T10:02:00Z'),
        itemOf('f1', kind: 'folder_invite', createdAt: '2026-12-03T10:02:30Z'),
        itemOf('a1', createdAt: '2026-12-03T10:01:00Z'),
      ]);
      await tester.pump(const Duration(seconds: 30));
      expect(sent, [
        ('标题a1', '正文a1'),
        ('标题a2', '正文a2'),
      ], reason: '只弹新增 upload_alert;其余 kind/已弹 id 过滤');

      // 拍 4:未读不上涨 → 不追加请求,顺手吸收 top-1 建水位(10:02:30)
      stage(3, [
        itemOf('a2', createdAt: '2026-12-03T10:02:00Z'),
        itemOf('f1', kind: 'folder_invite', createdAt: '2026-12-03T10:02:30Z'),
        itemOf('a1', createdAt: '2026-12-03T10:01:00Z'),
      ]);
      await tester.pump(const Duration(seconds: 30));
      expect(api.notifications.limits, [1, 1, 10, 1, 10, 1]);
      expect(sent.length, 2);

      // 拍 5:再上涨 → 只弹晚于水位的新条目
      stage(4, [
        itemOf('a3', createdAt: '2026-12-03T10:03:00Z'),
        itemOf('a2', createdAt: '2026-12-03T10:02:00Z'),
        itemOf('a1', createdAt: '2026-12-03T10:01:00Z'),
      ]);
      await tester.pump(const Duration(seconds: 30));
      expect(sent.last, ('标题a3', '正文a3'));
      expect(sent.length, 3);
      expect(api.notifications.limits, [1, 1, 10, 1, 10, 1, 1, 10]);
      p.stop();
    });

    testWidgets('冷启动首拍带积压:只建基线不弹(登录/回前台历史未读不轰炸);'
        '水位前旧条目永不补弹;stop() 复位后重新冷启动', (tester) async {
      await tester.pumpWidget(const SizedBox.shrink());
      final api = _AlertApi();
      final sent = <(String, String)>[];
      final p = UnreadPoller(
        sessionOverride: Session()
          ..api = api
          ..me = Me(id: 'u0', name: '甲'),
        api: api,
        uploadAlertSink: (t, b) async => sent.add((t, b)),
      );
      void stage(int unread, List<NotificationItem> items) {
        api.notifications.listStaged = NotificationsList(
          items: items,
          total: items.length,
          unreadCount: unread,
        );
      }

      // 冷启动首拍即上涨(登录带积压):只吸收 top-1 建基线,不扫描不弹
      stage(3, [
        itemOf('old1', createdAt: '2026-12-03T09:00:00Z'),
        itemOf('old2', createdAt: '2026-12-03T08:59:00Z'),
      ]);
      p.syncGate();
      await tester.pump();
      expect(api.notifications.limits, [1], reason: '冷启动拍不追加扫描');
      expect(sent, isEmpty, reason: '历史积压不整批轰炸(badge 如实计数)');

      // 未读上涨(新条目 new1 + 水位前旧条目 old2 露出):只弹晚于水位的 new1
      stage(4, [
        itemOf('new1', createdAt: '2026-12-03T09:05:00Z'),
        itemOf('old1', createdAt: '2026-12-03T09:00:00Z'),
        itemOf('old2', createdAt: '2026-12-03T08:59:00Z'),
      ]);
      await tester.pump(const Duration(seconds: 30));
      expect(sent, [('标题new1', '正文new1')], reason: '水位前(09:00 前创建)的 old2 不补弹');

      // stop()(登出/401/进后台):id 集/水位/冷启动标记全部复位
      p.stop();
      stage(2, [itemOf('back', createdAt: '2026-12-03T09:06:00Z')]);
      p.syncGate(); // 重登立即刷:0→2 上涨 → 重新冷启动,只建基线不弹
      await tester.pump();
      expect(sent.length, 1, reason: '复位后冷启动拍不补弹');
      expect(api.notifications.limits.last, 1, reason: '冷启动拍不扫描');

      // 之后上涨照常横幅
      stage(3, [
        itemOf('back2', createdAt: '2026-12-03T09:07:00Z'),
        itemOf('back', createdAt: '2026-12-03T09:06:00Z'),
      ]);
      await tester.pump(const Duration(seconds: 30));
      expect(sent.last, ('标题back2', '正文back2'));
      expect(sent.length, 2);
      p.stop();
    });
  });

  group('Notifier.sendUploadAlert(F15 独立入口)', () {
    test('注入出口直通:不受传输通知「后台才发」门控影响', () async {
      final batchSent = <(String, String)>[];
      final notifier = Notifier.test(
        batcher: TransferNotifyBatcher(
          sink: (t, b) async => batchSent.add((t, b)),
          gate: () => false, // 前台:传输通知口径会丢弃
          schedule: (_, _) {},
        ),
      );
      final sinkSent = <(String, String)>[];
      notifier.uploadAlertSink = (t, b) async => sinkSent.add((t, b));
      await notifier.sendUploadAlert('上传提醒T', '正文B');
      expect(sinkSent.single, ('上传提醒T', '正文B'), reason: '横幅出口前台也发');
      expect(batchSent, isEmpty, reason: '不混入传输通知聚合批');
    });

    test('权限被拒静默跳过:查一次授权态,不请求不引导不发送', () async {
      var queries = 0;
      final notifier = Notifier.test(
        batcher: TransferNotifyBatcher(
          sink: (_, _) async {},
          gate: () => true,
          schedule: (_, _) {},
        ),
        queryPermission: () async {
          queries++;
          return false;
        },
      );
      await notifier.sendUploadAlert('T', 'B'); // 无 sink:真实路径止步权限闸
      expect(queries, 1, reason: '未请求过权限 → 查一次授权态');
    });

    test('已知被拒(permissionGranted=false)直接跳过,不再查询', () async {
      var queries = 0;
      final notifier = Notifier.test(
        batcher: TransferNotifyBatcher(
          sink: (_, _) async {},
          gate: () => true,
          schedule: (_, _) {},
        ),
        permission: () async => false,
        queryPermission: () async {
          queries++;
          return false;
        },
        guide: () async {},
      );
      await notifier.ensurePermission();
      expect(notifier.permissionGranted, isFalse);
      await notifier.sendUploadAlert('T', 'B');
      expect(queries, 0, reason: '已请求且被拒 → 短路跳过');
    });
  });
}

/// 轮询用假 API:仅 notifications 域,记录 limit 序列、staged 可编排。
class _AlertApi extends MsApi {
  _AlertApi() : super(baseUrl: 'http://alert.test.local');

  late final _notifications = _AlertNotificationsApi(this);

  @override
  _AlertNotificationsApi get notifications => _notifications;
}

class _AlertNotificationsApi extends NotificationsApi {
  _AlertNotificationsApi(super.api);

  final limits = <int>[];
  NotificationsList listStaged = NotificationsList(
    items: const [],
    total: 0,
    unreadCount: 0,
  );

  @override
  Future<NotificationsList> list({
    int limit = 50,
    int offset = 0,
    bool silent = false,
  }) async {
    limits.add(limit);
    return listStaged;
  }
}
