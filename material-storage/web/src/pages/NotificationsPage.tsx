/**
 * 通知中心页(#153)— 应用内通知列表。
 * 每行:kind chip + 标题/正文 + 时间;点击跳对应资源(link)并标已读。
 * 顶部:全部已读;浏览器通知开关(2026-12-03 项目订阅 F14)+ 空态引导。
 * 桌面通知的「新通知检测+弹送」在 AppShell 全局单挂载(hooks/useUploadAlertDesktopNotify.ts,
 * 任意页面生效);本页只管开关 UI / 权限申请 / localStorage 记忆,不挂检测(防双弹)。
 */
import { useState } from 'react';
import { App as AntApp, Button, Empty, Skeleton, Switch, Tag, Typography } from 'antd';
import { Bell, BellRing, CheckCheck } from 'lucide-react';
import dayjs from 'dayjs';
import 'dayjs/locale/zh-cn';
import relativeTime from 'dayjs/plugin/relativeTime';
import { useNavigate } from 'react-router-dom';
import { useNotifications, useMarkNotificationsRead } from '../api/hooks';
import {
  isDesktopNotifyEnabled, isSupported, requestPermission, setDesktopNotifyEnabled,
} from '../lib/desktopNotify';
import { linkToRouterPath } from '../lib/linkPath';
import { NOTIFICATION_KIND_LABEL, tlabel } from '../lib/labels';
import type { NotificationItem } from '../api/types';

dayjs.extend(relativeTime);
dayjs.locale('zh-cn');

const KIND_COLOR: Record<string, string> = {
  approval_pending: 'orange',
  approval_decided: 'green',
  folder_invite: 'blue',
  share: 'purple',
  upload_alert: 'cyan',
};

function NotificationRow({
  n, onClick,
}: {
  n: NotificationItem; onClick: () => void;
}) {
  return (
    <div
      onClick={onClick}
      style={{
        display: 'flex',
        alignItems: 'flex-start',
        gap: 12,
        padding: '14px 16px',
        cursor: n.link ? 'pointer' : 'default',
        background: n.read_at ? 'transparent' : 'var(--ms-hairline-soft)',
        borderRadius: 'var(--ms-radius-md)',
        transition: 'background var(--ms-dur-fast) var(--ms-ease)',
      }}
      onMouseEnter={e => { e.currentTarget.style.background = 'var(--ms-hairline-soft)'; }}
      onMouseLeave={e => {
        e.currentTarget.style.background = n.read_at ? 'transparent' : 'var(--ms-hairline-soft)';
      }}
    >
      {/* 未读指示点 */}
      <span style={{
        width: 8, height: 8, borderRadius: '50%', marginTop: 6, flexShrink: 0,
        background: n.read_at ? 'var(--ms-hairline)' : 'var(--ms-accent)',
      }} />
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <Tag color={KIND_COLOR[n.kind] || 'default'} style={{ margin: 0 }}>
            {tlabel(n.kind, NOTIFICATION_KIND_LABEL)}
          </Tag>
          <Typography.Text strong style={{ fontSize: 13.5, color: 'var(--ms-ink)' }}>
            {n.title}
          </Typography.Text>
        </div>
        {n.body && (
          <div style={{
            marginTop: 4, fontSize: 12.5, lineHeight: 1.6,
            color: 'var(--ms-ink-muted)', whiteSpace: 'pre-line',
          }}>
            {n.body}
          </div>
        )}
        <div style={{ marginTop: 4, fontSize: 11.5, color: 'var(--ms-ink-subtle)' }}>
          {dayjs(n.created_at).fromNow()}
        </div>
      </div>
    </div>
  );
}

export default function NotificationsPage() {
  const navigate = useNavigate();
  const { message } = AntApp.useApp();
  const { data, isLoading } = useNotifications(100, 0);
  const markRead = useMarkNotificationsRead();
  // 浏览器通知开关(localStorage 记忆;默认关。初始值同步读,首屏即正确)
  const [notifyOn, setNotifyOn] = useState(() => isDesktopNotifyEnabled());

  const items = data?.items ?? [];
  const unreadCount = data?.unread_count ?? 0;

  // 开关:开启 = requestPermission()(denied → 提示去浏览器设置,不记忆开启态);
  // 关闭 = 清 localStorage。检测 effect 读同一开关(AppShell 全局挂载),
  // 关闭态不拉列表不弹;权限在弹送时双重校验(desktopNotify 内静默 no-op)
  const toggleDesktopNotify = async (on: boolean) => {
    if (!on) {
      setDesktopNotifyEnabled(false);
      setNotifyOn(false);
      return;
    }
    if (!isSupported()) {
      message.warning('当前浏览器不支持桌面通知');
      return;
    }
    const perm = await requestPermission();
    if (perm === 'denied') {
      message.warning('通知权限已被浏览器拒绝,请到浏览器地址栏锁图标/站点设置中允许通知后重试');
      return;
    }
    setDesktopNotifyEnabled(true);
    setNotifyOn(true);
    message.success(perm === 'granted' ? '桌面通知已开启' : '已记录开启,请在浏览器弹窗中选择「允许」');
  };

  const open = (n: NotificationItem) => {
    // 点击跳对应资源;link 是完整 URL(后端 _web_url = 冻结内网 base + 路径),
    // 统一经 linkToRouterPath 收口成站内路径(完整 URL 在公网/HTTPS 入口会跳错内网地址)
    if (n.link) {
      navigate(linkToRouterPath(n.link));
    }
    if (!n.read_at) markRead.mutate({ ids: [n.id] });
  };

  return (
    <div style={{ maxWidth: 860, margin: '0 auto' }}>
      <div style={{
        display: 'flex', alignItems: 'center', gap: 12, marginBottom: 20,
      }}>
        <Bell size={18} strokeWidth={1.8} color="var(--ms-ink-muted)" />
        <h1 style={{
          fontFamily: 'var(--ms-font-display)', fontWeight: 500,
          fontSize: 22, margin: 0, color: 'var(--ms-ink)',
        }}>
          通知中心
        </h1>
        <span style={{ fontSize: 12.5, color: 'var(--ms-ink-subtle)' }}>
          {unreadCount > 0 ? `${unreadCount} 条未读` : '没有未读'}
        </span>
        <div style={{ flex: 1 }} />
        {/* 浏览器桌面通知开关(2026-12-03 项目订阅 F14):权限申请 + localStorage 记忆;
            权限被拒/不支持时仅站内降级,开关不置开 */}
        <span style={{
          display: 'inline-flex', alignItems: 'center', gap: 6,
          fontSize: 12.5, color: 'var(--ms-ink-subtle)',
        }}>
          <BellRing size={13} strokeWidth={1.8} />
          浏览器通知
          <Switch
            size="small"
            checked={notifyOn}
            onChange={on => void toggleDesktopNotify(on)}
          />
        </span>
        {unreadCount > 0 && (
          <Button
            size="small"
            icon={<CheckCheck size={14} />}
            loading={markRead.isPending}
            onClick={() => markRead.mutate({ all: true })}
          >
            全部已读
          </Button>
        )}
      </div>

      {isLoading ? (
        <Skeleton active paragraph={{ rows: 6 }} />
      ) : items.length === 0 ? (
        <Empty
          description="暂无通知"
          style={{ marginTop: 80, color: 'var(--ms-ink-subtle)' }}
        />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {items.map(n => (
            <NotificationRow key={n.id} n={n} onClick={() => open(n)} />
          ))}
        </div>
      )}
    </div>
  );
}
