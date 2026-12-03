/// MsApp — MaterialApp 装配:主题(§10 令牌)+ 命名路由 + Session 冷启动探活。
/// 路由仍为命名路由 + Navigator.push(不引 go_router)。
library;

import 'dart:io';

import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'core/maintenance/maintenance_overlay.dart';
import 'core/session.dart';
import 'core/update/update_flow.dart';
import 'features/admin/admin_audit_page.dart';
import 'features/admin/admin_baidu_tasks_page.dart';
import 'features/admin/admin_folder_templates_page.dart';
import 'features/admin/admin_grant_templates_page.dart';
import 'features/admin/admin_groups_page.dart';
import 'features/admin/admin_home.dart';
import 'features/admin/admin_risk_page.dart';
import 'features/admin/admin_usage_page.dart';
import 'features/admin/admin_users_page.dart';
import 'features/assets/assets_page.dart';
import 'features/assets/trash_page.dart';
import 'features/auth/change_password_page.dart';
import 'features/approvals/approvals_page.dart';
import 'features/auth/login_page.dart';
import 'features/auth/forgot_password_page.dart';
import 'features/baidu/baidu_new_task_page.dart';
import 'features/baidu/baidu_page.dart';
import 'features/baidu/bind_code_page.dart';
import 'features/baidu/task_detail_page.dart';
import 'features/error_report/error_report_page.dart';
import 'features/me/about_page.dart';
import 'features/me/account_phone_page.dart';
import 'features/notifications/notifications_page.dart';
import 'features/folders/folders_page.dart';
import 'features/preview/preview_page.dart';
import 'features/permissions/my_permissions_page.dart';
import 'features/settings/mcp_tokens_page.dart';
import 'features/settings/settings_page.dart';
import 'features/projects/deleted_projects_page.dart';
import 'features/shell/home_shell.dart';
import 'features/subscriptions/subscriptions_page.dart';
import 'theme/app_theme.dart';
import 'theme/context_tk.dart';
import 'theme/theme_controller.dart';
import 'widgets/toast.dart' show ToastRouteObserver;

class MsApp extends StatefulWidget {
  const MsApp({super.key});

  @override
  State<MsApp> createState() => _MsAppState();
}

class _MsAppState extends State<MsApp> {
  @override
  void initState() {
    super.initState();
    // 冷启动探活(§4):命中即用;登录页监听 Session 呈现 探测中/不可达·重试
    session.probe();
    // feat/app-qiniu-update F2-4(D9):首帧渲染完成后约 3s 自动静默检查更新,
    // 仅 Android(D6);每 session 一次,任何失败完全无感(3s 延时与静默、
    // 弹窗一次性闸门语义见 core/update/update_flow.dart)
    WidgetsBinding.instance.addPostFrameCallback((_) {
      appUpdate.autoCheckOnce(isAndroid: !kIsWeb && Platform.isAndroid);
    });
  }

  @override
  Widget build(BuildContext context) {
    // 外观偏好变化(设置面板 setPref)→ 重建 MaterialApp,themeMode 即时生效。
    // P2-7:系统「移除动画」开着时主题切换不做 220ms 交叉淡入。
    final reduceMotion = WidgetsBinding
        .instance
        .platformDispatcher
        .accessibilityFeatures
        .disableAnimations;
    return AnimatedBuilder(
      animation: themeController,
      builder: (context, _) => MaterialApp(
        title: '浣花视界',
        debugShowCheckedModeBanner: false,
        theme: buildAppTheme(Brightness.light),
        darkTheme: buildAppTheme(Brightness.dark),
        themeMode: themeController.mode,
        themeAnimationDuration: reduceMotion
            ? Duration.zero
            : const Duration(milliseconds: 220),
        navigatorKey: session.navigatorKey,
        // P1-2(J1 探针实证缺陷修复):路由 push/pop/replace 即销毁当前 toast
        // ——页面切走旧页提示对新页无意义,兼修隐形 toast 盖新页顶部吞首击。
        navigatorObservers: [ToastRouteObserver()],
        locale: const Locale('zh', 'CN'),
        // B9 §8.12 维护横幅:挂 builder 覆盖登录页与主界面全部路由(不分登录态)。
        // WP0:外层 AnnotatedRegion 按当前主题设置状态栏/导航栏图标明暗;
        // 预览页可在页面内嵌套 AnnotatedRegion 覆盖(退出自动恢复)。
        builder: (context, child) {
          final tk = context.tk;
          final dark = Theme.of(context).brightness == Brightness.dark;
          return AnnotatedRegion<SystemUiOverlayStyle>(
            value: SystemUiOverlayStyle(
              statusBarColor: tk.bg,
              statusBarIconBrightness: dark
                  ? Brightness.light
                  : Brightness.dark,
              // iOS 语义相反:浅色背景配深色图标。
              statusBarBrightness: dark ? Brightness.dark : Brightness.light,
              systemNavigationBarColor: tk.barBg,
              systemNavigationBarIconBrightness: dark
                  ? Brightness.light
                  : Brightness.dark,
            ),
            child: Stack(
              children: [
                child ?? const SizedBox.shrink(),
                const MaintenanceOverlay(),
              ],
            ),
          );
        },
        onGenerateRoute: (s) {
          switch (s.name) {
            case '/':
              return MaterialPageRoute(builder: (_) => const LoginPage());
            case '/home':
              return MaterialPageRoute(builder: (_) => const HomeShell());
            case '/about':
              // feat/app-about-icp §2.2:关于我们(logo/版本/备案号展示)
              return MaterialPageRoute(builder: (_) => const AboutPage());
            case '/change-password':
              // arguments=true 强制流(must_change_password;无返回,成功进 HomeShell)
              final forced = (s.arguments as bool?) ?? false;
              return MaterialPageRoute(
                builder: (_) => ChangePasswordPage(forced: forced),
              );
            case '/forgot-password':
              // phone-bind 批 §7.2:忘记密码三态页(公开路由,未登录可达;
              // 已登录改密场景同样允许,照 web 口径)
              return MaterialPageRoute(
                builder: (_) => const ForgotPasswordPage(),
              );
            case '/account-phone':
              // phone-bind 批 §7.3:手机号绑定/换绑(我的→账号与安全入口)
              return MaterialPageRoute(
                builder: (_) => const AccountPhonePage(),
              );
            case '/folders':
              // B3:附带项目名(上传任务 where 显示路径「项目/文件夹」用);
              // B6:附带 my_roles(「新建一级文件夹」闸门=admin/uploader)
              final a = s.arguments as (String, String, List<String>);
              return MaterialPageRoute(
                builder: (_) => FoldersPage(
                  projectId: a.$1,
                  projectName: a.$2,
                  myRoles: a.$3,
                ),
              );
            case '/assets':
              // B3:附带 where 显示路径(传输任务归属展示)
              final a = s.arguments as (String, String, String);
              return MaterialPageRoute(
                builder: (_) =>
                    AssetsPage(folderId: a.$1, folderName: a.$2, where: a.$3),
              );
            case '/trash':
              // B5:文件夹回收站(软删列表+恢复)
              final a =
                  s.arguments as (String, String); // (folderId, folderName)
              return MaterialPageRoute(
                builder: (_) => TrashPage(folderId: a.$1, folderName: a.$2),
              );
            case '/approvals':
              // B7:审批中心(scope=all&pending / scope=self 双段)
              return MaterialPageRoute(builder: (_) => const ApprovalsPage());
            case '/notifications':
              // B7:通知中心(kind 白名单跳转)
              return MaterialPageRoute(
                builder: (_) => const NotificationsPage(),
              );
            case '/my-permissions':
              // B7:我的权限(项目角色 + 已批准临时授权)
              return MaterialPageRoute(
                builder: (_) => const MyPermissionsPage(),
              );
            case '/subscriptions':
              // project-subscription-notify F17:我的订阅(关注项目的素材
              // 上传提醒;增删改+渠道/webhook 配置,入口=我的页协作组)
              return MaterialPageRoute(
                builder: (_) => const SubscriptionsPage(),
              );
            case '/settings':
              // 2026-11-19 settings-mcp-collapse F7:App 设置页
              // (偏好开关【默认收拢全部文件夹】+ MCP / AI 接入入口)
              return MaterialPageRoute(builder: (_) => const SettingsPage());
            case '/mcp-tokens':
              // 同批 F8:MCP 访问令牌管理页(创建/列表/吊销/端点说明;
              // 页面归并行包,契约 = McpTokensPage 无参构造)
              return MaterialPageRoute(builder: (_) => const McpTokensPage());
            case '/deleted-projects':
              // B6:已删除项目回收站(列表+恢复;入口闸门 is_project_deleter)
              return MaterialPageRoute(
                builder: (_) => const DeletedProjectsPage(),
              );
            case '/preview':
              // B2 §8.2 预览:列表序列+起点+单夹详情下载权
              final args = s.arguments as PreviewArgs;
              return MaterialPageRoute(builder: (_) => PreviewPage(args: args));
            case '/baidu':
              // B9 §8.10 网盘备份用户侧完整页(绑定状态+任务列表)
              return MaterialPageRoute(builder: (_) => const BaiduPage());
            case '/baidu-new-task':
              // B9 §8.10 新建备份任务向导(源目录/项目/承接夹)
              return MaterialPageRoute(
                builder: (_) => const BaiduNewTaskPage(),
              );
            case '/baidu-task':
              // B9 §8.10 任务详情(进度+文件明细+文件级三操作)
              final id = s.arguments as String;
              return MaterialPageRoute(
                builder: (_) => BaiduTaskDetailPage(taskId: id),
              );
            case '/baidu-bind':
              // B0① 百度绑定 oob 复制码流程(§8.10;从网盘备份页进入)
              return MaterialPageRoute(builder: (_) => const BindCodePage());
            case '/admin':
              // B8:管理后台入口页(页内深链兜底二次闸 is_system_admin)
              return MaterialPageRoute(builder: (_) => const AdminHomePage());
            case '/admin/users':
              return MaterialPageRoute(builder: (_) => const AdminUsersPage());
            case '/admin/groups':
              return MaterialPageRoute(builder: (_) => const AdminGroupsPage());
            case '/admin/audit':
              return MaterialPageRoute(builder: (_) => const AdminAuditPage());
            case '/admin/grant-templates':
              return MaterialPageRoute(
                builder: (_) => const AdminGrantTemplatesPage(),
              );
            case '/admin/folder-templates':
              // 目录模板例外闸门(持 flag 非 admin 直达;页内 403 提示兜底)
              return MaterialPageRoute(
                builder: (_) => const AdminFolderTemplatesPage(),
              );
            case '/admin/baidu-tasks':
              return MaterialPageRoute(
                builder: (_) => const AdminBaiduTasksPage(),
              );
            case '/admin/risk':
              // 风控(§5.1 深链;页面级 EmptyState 闸,非 admin 直接锁定态)
              return MaterialPageRoute(builder: (_) => const AdminRiskPage());
            case '/admin/usage':
              // 使用统计(§5.1 深链;同款页面级闸)
              return MaterialPageRoute(builder: (_) => const AdminUsagePage());
            case '/error-report':
              // feat/app-error-page F1-F3:全局报错提醒页;无构造参数,
              // 页面自行从 errorReporter.currentError 取首条错误详情(D2)。
              return MaterialPageRoute(builder: (_) => const ErrorReportPage());
          }
          return null;
        },
      ),
    );
  }
}
