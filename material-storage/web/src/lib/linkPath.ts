/**
 * linkPath — notifications.link → React Router 站内路径收口
 * (2026-12-03 项目订阅 F13 打回修复;同修 #153 预埋的审批类通知跳转缺陷)。
 *
 * 背景:后端 notifications.link 是**完整 URL**(`_web_url` = web_app_base_url + 路径,
 * web_app_base_url 是冻结的内网地址,如 http://192.168.110.221:8090/ms-static/web)。
 * 前端此前只 `replace(/^\/ms-static\/web/, '')`,完整 URL 前缀剥不掉 → navigate
 * 带协议的完整 URL,在公网/HTTPS 入口(bucket.taoxiplan.com、47.108:8080)跳到内网地址。
 * 邮件侧引用 link 需要完整 URL,后端语义不动,前端统一收口。
 *
 * 消费方:NotificationsPage.open()(通知列表行点击)与
 * useUploadAlertDesktopNotify(桌面通知点击)。
 */

/** SPA basename(vite.config.ts base / App.tsx BrowserRouter basename,同源)。 */
const BASE_PREFIX = '/ms-static/web';

export const linkToRouterPath = (link: string): string => {
  let path = link;
  if (/^https?:\/\//i.test(link)) {
    try {
      // 完整 URL:取 pathname(丢弃冻结 host 与 query/hash;站内路由不消费 query)
      path = new URL(link).pathname;
    } catch {
      return '/';   // 解析失败兜底
    }
  }
  // 剥 basename 前缀(带尾斜杠或恰为裸前缀);其余站内路径原样
  const stripped = path.startsWith(`${BASE_PREFIX}/`)
    ? path.slice(BASE_PREFIX.length)
    : path === BASE_PREFIX
      ? '/'
      : path;
  // 恒返回以 / 开头(空串/相对写法一并兜底,防 navigate 相对路径漂移)
  return stripped.startsWith('/') ? stripped : `/${stripped}`;
};
