/**
 * 浏览器桌面通知封装(2026-12-03 项目订阅 F14/D11)。
 *
 * 只服务于 upload_alert 桌面提醒,不劫持其他通知类型。全仓零 service worker / PWA,
 * 走前台 Notification API(页面存活即可弹,标签页关闭即失效 —— 已知边界,方案已接受)。
 *
 * 原则:
 * - 不支持 / 权限非 granted 时所有入口静默 no-op,调用方无须自行判断;
 * - 用户开关记忆在 localStorage('ms.desktopNotify'),权限申请只由通知页开关触发
 *   (不在后台偷偷弹权限框,浏览器也会拒绝无手势的 requestPermission);
 * - onclick = window.focus() + 调用方回调(跳转 / 标已读在调用方组装)。
 */

const STORAGE_KEY = 'ms.desktopNotify';

/** Notification API 是否可用(不支持的环境一切静默降级为仅站内通知)。 */
export const isSupported = (): boolean =>
  typeof window !== 'undefined' && 'Notification' in window;

/** 当前权限;'default' = 尚未询问,'denied' = 被拒(含不支持环境的占位值)。 */
export const getPermission = (): NotificationPermission =>
  isSupported() ? Notification.permission : 'denied';

/** 请求权限(须由用户手势触发的调用链发起);不支持环境直接回 'denied'。 */
export const requestPermission = async (): Promise<NotificationPermission> => {
  if (!isSupported()) return 'denied';
  try {
    return await Notification.requestPermission();
  } catch {
    // 部分浏览器(旧 Safari 需回调式)或用户关闭弹窗时抛错 → 按拒绝处理
    return 'denied';
  }
};

/** 用户开关是否打开(localStorage 记忆;默认关)。与权限是两个独立维度。 */
export const isDesktopNotifyEnabled = (): boolean => {
  try {
    return localStorage.getItem(STORAGE_KEY) === '1';
  } catch {
    return false;   // 隐私模式等 localStorage 不可用:按关闭处理
  }
};

/** 记忆用户开关;关闭即移除 key(与 client.ts 的 dev user 同款 try/catch 容错)。 */
export const setDesktopNotifyEnabled = (on: boolean): void => {
  try {
    if (on) localStorage.setItem(STORAGE_KEY, '1');
    else localStorage.removeItem(STORAGE_KEY);
  } catch { /* ignore */ }
};

/**
 * 弹一条桌面通知。开关关闭 / 不支持 / 权限非 granted 一律静默 no-op
 * (D11:拒绝或降级环境仍保有站内通知中心)。页面隐藏时照常弹 ——
 * Document 隐藏恰是桌面通知最有意义的场景,不做 visibility 判断。
 */
export const showDesktopNotification = (
  title: string,
  body?: string,
  onClick?: () => void,
): void => {
  if (!isDesktopNotifyEnabled()) return;
  if (!isSupported() || Notification.permission !== 'granted') return;
  try {
    // icon 留空:public 下无独立通知图标资产,浏览器回落站点默认图标
    const n = new Notification(title, { body });
    n.onclick = () => {
      // 点击先聚焦窗口(桌面通知点击的浏览器默认行为是聚焦已打开 tab,
      // focus() 兜住「未聚焦也弹了通知」的分支),再走调用方跳转
      window.focus();
      try { onClick?.(); } catch { /* ignore */ }
      n.close();
    };
  } catch {
    // Android Chrome 等需要 SW 托管的环境构造函数抛错 → 静默降级
  }
};
