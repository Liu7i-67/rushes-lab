import './styles/tokens.css';
import { App as AntApp, ConfigProvider, Spin, message as antMessage, theme } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { Suspense, lazy, useEffect } from 'react';
import { useMe } from './api/hooks';
import { errorMessage } from './api/client';
import { AppHeader } from './components/AppHeader';
import { PersistentUploadDrawer } from './components/PersistentUploadDrawer';
import { UploadFloatingIndicator } from './components/UploadFloatingIndicator';
import { ErrorBoundary } from './components/ErrorBoundary';
import { MaintenanceBanner } from './components/MaintenanceBanner';
import { InAppBrowserTip } from './components/InAppBrowserTip';
import { UploadProvider } from './lib/upload-store';
import { DownloadProvider } from './lib/download-store';
import { useCompactViewport } from './lib/use-viewports';
import { MobileTabBar } from './components/MobileTabBar';
import { useUploadAlertDesktopNotify } from './hooks/useUploadAlertDesktopNotify';

const ProjectsPage = lazy(() => import('./pages/ProjectsPage'));
const ProjectDetailPage = lazy(() => import('./pages/ProjectDetailPage'));
const FolderDetailPage = lazy(() => import('./pages/FolderDetailPage'));
const ApprovalsPage = lazy(() => import('./pages/ApprovalsPage'));
const DevLoginPage = lazy(() => import('./pages/DevLoginPage'));
const LoginPage = lazy(() => import('./pages/LoginPage'));
const ChangePasswordPage = lazy(() => import('./pages/ChangePasswordPage'));
// 短信找回密码三态页(2026-11-20 方案 §6.2/§6.3):认证页,未登录可直达
const ForgotPasswordPage = lazy(() => import('./pages/ForgotPasswordPage'));
const ShareLandingPage = lazy(() => import('./pages/ShareLandingPage'));
const RequestLinkLandingPage = lazy(() => import('./pages/RequestLinkLandingPage'));
const AdminAuditPage = lazy(() => import('./pages/AdminAuditPage'));
const AdminUsersPage = lazy(() => import('./pages/AdminUsersPage'));
const AdminGroupsPage = lazy(() => import('./pages/AdminGroupsPage'));
const AdminGrantTemplatesPage = lazy(() => import('./pages/AdminGrantTemplatesPage'));
const AdminFolderTemplatesPage = lazy(() => import('./pages/AdminFolderTemplatesPage'));
const AdminBaiduTasksPage = lazy(() => import('./pages/AdminBaiduTasksPage'));
const AdminUsageStatsPage = lazy(() => import('./pages/AdminUsageStatsPage'));
// 统计面板(2026-11-06 方案 §5.1):模块卡片列表 + 文件上传数量统计页
// (入口三态门 is_stats_viewer ?? is_system_admin;子模块各自独立控权)
const AdminStatsPanelPage = lazy(() => import('./pages/AdminStatsPanelPage'));
const AdminUploadStatsPage = lazy(() => import('./pages/AdminUploadStatsPage'));
// 文件数量统计(2026-12-03):当前库存按项目分类计数,无时间条件(时间维度 = 全部历史)
const AdminAssetStatsPage = lazy(() => import('./pages/AdminAssetStatsPage'));
// 风控模块(2026-10-28):登录风控(被锁账号/被锁 IP + 解锁处置;仅系统管理员,后端 require_system_admin)
const AdminRiskPage = lazy(() => import('./pages/AdminRiskPage'));
// MCP 素材服务(2026-10-30):/settings 自助访问令牌 + /admin/mcp-settings 管理后台
// 设置页 MCP 收拢(2026-11-19 方案 F1/F2):/settings 改入口面板,/settings/mcp 承载令牌管理
const SettingsPage = lazy(() => import('./pages/SettingsPage'));
const SettingsMcpPage = lazy(() => import('./pages/SettingsMcpPage'));
const AdminMcpSettingsPage = lazy(() => import('./pages/AdminMcpSettingsPage'));
const MyPermissionsPage = lazy(() => import('./pages/MyPermissionsPage'));
const SearchPage = lazy(() => import('./pages/SearchPage'));
const NotificationsPage = lazy(() => import('./pages/NotificationsPage'));
// 项目订阅(2026-12-03 方案 F17):所有登录用户,UserMenu / 移动端更多抽屉入口
const SubscriptionsPage = lazy(() => import('./pages/SubscriptionsPage'));

const qc = new QueryClient({
  defaultOptions: { queries: { staleTime: 30_000, refetchOnWindowFocus: false, retry: false } },
  queryCache: new QueryCache({
    onError: (err) => {
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 401 || status === 403) return;
      antMessage.error(errorMessage(err, '数据加载失败'));
    },
  }),
  mutationCache: new MutationCache({
    onError: (err) => {
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 401) return;
      antMessage.error(errorMessage(err, '操作失败'));
    },
  }),
});

const RouterRoutes = () => (
  <Suspense fallback={
    <div style={{ padding: 120, textAlign: 'center', color: 'var(--ms-ink-muted)' }}>
      <Spin />
    </div>
  }>
    <Routes>
      <Route path="/" element={<ProjectsPage />} />
      <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
      <Route path="/projects/:projectId/folders/:folderId" element={<ProjectDetailPage />} />
      <Route path="/folders/:folderId" element={<FolderDetailPage />} />
      <Route path="/approvals" element={<ApprovalsPage />} />
      <Route path="/notifications" element={<NotificationsPage />} />
      {/* 项目订阅(2026-12-03):列表 + 新建/编辑/删除,登录即可 */}
      <Route path="/subscriptions" element={<SubscriptionsPage />} />
      <Route path="/my-permissions" element={<MyPermissionsPage />} />
      <Route path="/admin/audit" element={<AdminAuditPage />} />
      <Route path="/admin/users" element={<AdminUsersPage />} />
      <Route path="/admin/groups" element={<AdminGroupsPage />} />
      <Route path="/admin/grant-templates" element={<AdminGrantTemplatesPage />} />
      <Route path="/admin/folder-templates" element={<AdminFolderTemplatesPage />} />
      {/* W3: 管理员备份任务观测(仅系统管理员;后端 require_system_admin 拦 403) */}
      <Route path="/admin/baidu-tasks" element={<AdminBaiduTasksPage />} />
      {/* F5: 客户端使用统计(三端占比 + 内外网占比;2026-11-06 起守门放宽为
          require_usage_stats_viewer = org admin ∨ (stats_viewer ∧ usage_stats_viewer) */}
      <Route path="/admin/usage" element={<AdminUsageStatsPage />} />
      {/* 统计面板(2026-11-06 方案 §5.1):模块卡片页,入口 chip 三态门
          is_stats_viewer ?? is_system_admin;子模块卡片按各自子 flag 显隐 */}
      <Route path="/admin/stats" element={<AdminStatsPanelPage />} />
      {/* 文件上传数量统计(2026-11-06 方案 §5.2;按项目分类计数,后端
          require_upload_stats_viewer,同上合取口径) */}
      <Route path="/admin/upload-stats" element={<AdminUploadStatsPage />} />
      {/* 文件数量统计(2026-12-03):当前库存按项目分类计数,守门 require_upload_stats_viewer
          同款合取口径(org admin ∨ stats_viewer ∧ upload_stats_viewer,系统 admin 直通;
          D1 与上传统计同 flag,页面另有 me 层 Alert 守卫 + 后端 403 兜底双层) */}
      <Route path="/admin/asset-stats" element={<AdminAssetStatsPage />} />
      {/* 风控模块: 登录风控(被锁账号/被锁 IP 视图 + 解锁处置;仅系统管理员,后端 require_system_admin) */}
      <Route path="/admin/risk" element={<AdminRiskPage />} />
      {/* MCP 素材服务(2026-10-30):管理后台 MCP 通道设置 + 全部用户令牌(仅系统管理员) */}
      <Route path="/admin/mcp-settings" element={<AdminMcpSettingsPage />} />
      <Route path="/search" element={<SearchPage />} />
      <Route path="/s/:token" element={<ShareLandingPage />} />
      <Route path="/r/:token" element={<RequestLinkLandingPage />} />
      <Route path="/dev-login" element={<DevLoginPage />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/change-password" element={<ChangePasswordPage />} />
      {/* 短信找回密码(2026-11-20 方案 §6.3):已登录也可访问,不回跳首页 */}
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      {/* 账号设置(MCP 素材服务 D15:Web 端自助创建/吊销个人访问令牌) */}
      <Route path="/settings" element={<SettingsPage />} />
      {/* MCP 二级页(2026-11-19 设置页收拢 F2):令牌管理本体,/settings 只留入口 */}
      <Route path="/settings/mcp" element={<SettingsMcpPage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  </Suspense>
);

function AppShell() {
  const { data: me, isLoading, isError } = useMe();
  const location = useLocation();
  // hooks 置顶(compact 判定唯一源,见 use-viewports 模块注释)
  const compact = useCompactViewport();
  // 项目订阅桌面通知(2026-12-03 F14):全局唯一检测挂载点 —— 用户停在任意页面,
  // 30s 未读轮询上涨即弹系统通知;enabled=登录态才启用(未登录连未读轮询都不发,
  // 防登录页 401 空转)。开关 UI/权限申请在通知页;此处仅检测,无 UI
  useUploadAlertDesktopNotify(!!me);

  // compact 态挂 body class:tokens.css 的 body.ms-compact 选择器(box-sizing
  // border-box 等)借此覆盖 portal 到 body 的 Drawer/Modal/message。
  // effect 只做 DOM classList 操作,不 setState
  useEffect(() => {
    document.body.classList.toggle('ms-compact', compact);
    return () => document.body.classList.remove('ms-compact');
  }, [compact]);

  // #149: 本地登录 / 改密是独立页(无 AppShell),未登录时也放行(useLocation 为 basename 相对路径)
  // 2026-11-20: /forgot-password(短信找回密码)同列,未登录不套外壳、可直达
  const onAuthPage = location.pathname === '/login' || location.pathname === '/change-password'
    || location.pathname === '/forgot-password';

  if (location.pathname === '/dev-login') return <RouterRoutes />;

  if (isLoading) {
    return (
      <div style={{ minHeight: '100vh', display: 'grid', placeItems: 'center',
                    background: 'var(--ms-canvas)' }}>
        <div style={{ textAlign: 'center', color: 'var(--ms-ink-muted)' }}>
          <Spin />
          <div style={{ marginTop: 12, fontSize: 13 }}>正在准备工作台</div>
        </div>
      </div>
    );
  }

  if (isError || !me) {
    // 登录/改密页自身放行(必须在弹回判断之前,否则 /login 上无限自跳重载)
    if (onAuthPage) return <RouterRoutes />;
    // #149: 未登录 → 本地登录页,带完整路径(next)登录后回跳原页
    const next = encodeURIComponent(window.location.pathname + window.location.search + window.location.hash);
    // assign() 与 `href =` 完全等价(整页跳转 + 新历史条目),只是方法调用形式以满足 react-hooks/immutability
    window.location.assign(`/ms-static/web/login?next=${next}`);
    return null;
  }

  // #149: 已登录访问 /login → 回首页(首登强制改密则先去改密页)
  if (location.pathname === '/login') {
    return <Navigate to={me.must_change_password ? '/change-password' : '/'} replace />;
  }

  // #149: must_change_password 路由守卫 — 只放行改密页,其余一律强制跳转
  if (me.must_change_password && !onAuthPage) {
    return <Navigate to="/change-password" replace />;
  }

  return (
    <div
      className={compact ? 'ms-app-shell' : undefined}
      style={{
        // PC 分支不变(minHeight 100vh + window 滚动);compact 固定视口高
        // 由 tokens.css 的 .ms-app-shell(100dvh,旧浏览器回退 100vh)承担
        minHeight: compact ? undefined : '100vh',
        background: 'var(--ms-canvas)',
        color: 'var(--ms-ink)',
        display: 'flex',
        flexDirection: 'column',
      }}>
      <AppHeader me={me} />
      <main
        data-ms-main={compact || undefined}
        style={{
          flex: 1,
          ...(compact
            ? {
                // compact:壳层固定 100dvh,main 即滚动容器(滚动定位用 [data-ms-main]);
                // TabBar 是文档流 flex 项,不再叠压内容,无需预留底 padding
                overflowY: 'auto',
                overflowX: 'hidden',
                WebkitOverflowScrolling: 'touch',
                padding: '16px 12px 24px',
              }
            : {
                padding: '32px 24px 80px',
              }),
          maxWidth: 1480,
          margin: '0 auto',
          width: '100%',
        }}>
        <RouterRoutes />
      </main>
      <PersistentUploadDrawer />
      <UploadFloatingIndicator />
      {/* 内部自判 compact,PC 渲染 null */}
      <MobileTabBar />
    </div>
  );
}

export default function App() {
  return (
    <ConfigProvider
      locale={zhCN}
      theme={{
        algorithm: theme.defaultAlgorithm,
        token: {
          // typography
          fontFamily:
            "'Geist Sans', 'OPPO Sans', 'HarmonyOS Sans', system-ui, sans-serif",
          fontFamilyCode: "'JetBrains Mono', ui-monospace, 'SF Mono', monospace",
          fontSize: 14,
          fontSizeHeading1: 32,
          fontSizeHeading2: 24,

          // palette
          colorPrimary: '#C2410C',
          colorSuccess: '#047857',
          colorWarning: '#B45309',
          colorError: '#9F1239',
          colorInfo: '#475569',
          colorBgBase: '#FAFAF7',
          colorBgContainer: '#FFFFFF',
          colorBgElevated: '#FFFFFF',
          colorBgLayout: '#FAFAF7',
          colorTextBase: '#1A1A1A',
          colorTextSecondary: '#6B6B68',
          colorBorder: '#E8E6E1',
          colorBorderSecondary: '#F0EEE9',

          // shape
          borderRadius: 8,
          borderRadiusLG: 12,
          borderRadiusSM: 6,
          borderRadiusXS: 4,

          // padding(antd 内部 size)
          paddingSM: 12,
          padding: 20,
          paddingLG: 32,

          // motion
          motionDurationFast: '120ms',
          motionDurationMid: '180ms',
          motionEaseInOut: 'cubic-bezier(0.2, 0, 0, 1)',

          // shadow — 抑制默认重阴影 + hairline 描边
          boxShadow:
            '0 1px 2px rgba(26,26,26,0.04), 0 0 0 1px rgba(232,230,225,1)',
          boxShadowSecondary:
            '0 2px 8px rgba(26,26,26,0.06), 0 0 0 1px rgba(232,230,225,1)',
          boxShadowTertiary: 'none',
        },
        components: {
          Button: {
            controlHeight: 36,
            controlHeightLG: 44,
            controlHeightSM: 28,
            fontWeight: 500,
            primaryShadow: 'none',
            defaultShadow: 'none',
            dangerShadow: 'none',
          },
          Card: {
            paddingLG: 32,
            headerHeight: 56,
            headerHeightSM: 48,
            boxShadowTertiary: 'none',
          },
          Table: {
            headerBg: 'transparent',
            headerColor: '#6B6B68',
            headerSplitColor: 'transparent',
            rowHoverBg: '#FAFAF7',
            cellPaddingBlock: 14,
            borderColor: '#F0EEE9',
          },
          Layout: {
            headerBg: '#FFFFFF',
            headerHeight: 56,
            headerPadding: '0 24px',
            bodyBg: '#FAFAF7',
            siderBg: '#FFFFFF',
          },
          Menu: {
            itemBg: 'transparent',
            itemSelectedBg: '#FEE4D0',
            itemSelectedColor: '#C2410C',
            itemHoverBg: '#F5F3EE',
            itemPaddingInline: 16,
            itemHeight: 36,
            iconSize: 16,
            horizontalItemSelectedBg: 'transparent',
          },
          Tree: {
            directoryNodeSelectedBg: '#FEE4D0',
            directoryNodeSelectedColor: '#C2410C',
            nodeHoverBg: '#F5F3EE',
            nodeSelectedBg: '#FEE4D0',
            titleHeight: 32,
          },
          Tag: {
            defaultBg: '#F5F3EE',
            defaultColor: '#6B6B68',
          },
          Drawer: {
            paddingLG: 32,
          },
          Input: {
            controlHeight: 36,
            paddingInline: 12,
            activeShadow: '0 0 0 3px rgba(194,65,12,0.18)',
          },
          Modal: {
            paddingContentHorizontalLG: 32,
            paddingMD: 24,
          },
          Tabs: {
            inkBarColor: '#C2410C',
            itemSelectedColor: '#1A1A1A',
            itemColor: '#6B6B68',
            itemHoverColor: '#1A1A1A',
            titleFontSize: 14,
          },
        },
      }}>
      <AntApp>
        <ErrorBoundary>
          <QueryClientProvider client={qc}>
            <UploadProvider>
              <DownloadProvider>
                <BrowserRouter basename="/ms-static/web">
                  <MaintenanceBanner />
                  <InAppBrowserTip />
                  <AppShell />
                </BrowserRouter>
              </DownloadProvider>
            </UploadProvider>
          </QueryClientProvider>
        </ErrorBoundary>
      </AntApp>
    </ConfigProvider>
  );
}
