/**
 * useUploadAlertDesktopNotify — 项目订阅 upload_alert 桌面通知全局检测
 * (2026-12-03 方案 F14/D11)。
 *
 * 职责边界:仅负责「未读上涨 → 拉最新列表 → 筛 upload_alert 未读 → 弹桌面通知
 * (点击聚焦+跳转+标已读)」的检测与防重;开关 UI / 权限申请 / localStorage 记忆
 * 归通知页 Switch(NotificationsPage),本 hook 只在弹送时读开关与权限,
 * 关闭态静默不拉列表不弹。
 *
 * 挂载点:AppShell 单挂载、全局唯一(登录后 enabled 才为 true,未登录连
 * 未读轮询都不启用);通知页不得再挂同一逻辑(防重复弹)。
 * 模块级防重状态跨路由存续(AppShell 恒挂载,本 hook 实际不卸载)。
 */
import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { http } from '../api/client';
import { useMarkNotificationsRead, useNotificationsUnread } from '../api/hooks';
import {
  getPermission, isDesktopNotifyEnabled, isSupported, showDesktopNotification,
} from '../lib/desktopNotify';
import { linkToRouterPath } from '../lib/linkPath';
import type { NotificationsList } from '../api/types';

// 上次见到的未读数(模块级:路由切换/页面卸载重进不重置,防旧通知重弹);
// null = 尚未建立基线(首次取数只记录、不触发检测)
let lastSeenUnread: number | null = null;
// 已弹过的通知 id(防同批多次 effect 触发重弹;上限裁剪防无限增长)
const seenAlertIds = new Set<string>();
const SEEN_IDS_CAP = 200;

const pruneSeenIds = () => {
  if (seenAlertIds.size <= SEEN_IDS_CAP) return;
  // Set 保持插入序:裁掉最早的半数
  for (const id of [...seenAlertIds].slice(0, seenAlertIds.size - SEEN_IDS_CAP / 2)) {
    seenAlertIds.delete(id);
  }
};

/** 单批最多弹 3 条(提醒风暴兜底;其余留在通知中心)。 */
const MAX_BATCH = 3;

export function useUploadAlertDesktopNotify(enabled: boolean): void {
  const navigate = useNavigate();
  const markRead = useMarkNotificationsRead();
  // 未读计数:AppHeader 铃铛/移动 TabBar 同 queryKey,react-query 共享缓存,
  // 全局仍只有一份 30s 轮询;enabled=false(未登录)时不发请求
  const { data: unreadData } = useNotificationsUnread(enabled);
  const unread = unreadData ?? 0;

  useEffect(() => {
    if (!enabled || unreadData === undefined) return;
    const prev = lastSeenUnread;
    lastSeenUnread = unread;
    if (prev === null || unread <= prev) return; // 首帧基线 / 未涨 / 已读回落
    // 开关关闭 / 不支持 / 权限未授予:不拉列表、不弹(基线照记,重开后不补弹旧通知)
    if (!isDesktopNotifyEnabled() || !isSupported() || getPermission() !== 'granted') return;
    let cancelled = false;
    void (async () => {
      try {
        const resp = await http.get<NotificationsList>('/api/v1/notifications',
          { params: { limit: 20, offset: 0 } });
        if (cancelled) return;
        const fresh = resp.data.items
          .filter(n => !n.read_at && n.kind === 'upload_alert' && !seenAlertIds.has(n.id))
          .slice(0, MAX_BATCH);
        for (const n of fresh) {
          seenAlertIds.add(n.id);
          showDesktopNotification(n.title, n.body ?? undefined, () => {
            // 通知中心列表行同款:link 完整 URL 经 linkToRouterPath 收口成站内路径 + 标已读
            if (n.link) navigate(linkToRouterPath(n.link));
            if (!n.read_at) markRead.mutate({ ids: [n.id] });
          });
        }
        pruneSeenIds();
      } catch { /* 拉取失败静默;下一轮未读再涨会重试 */ }
    })();
    return () => { cancelled = true; };
  }, [enabled, unread, unreadData, navigate, markRead]);
}
