# 需求文档:项目订阅 + 新素材上传提醒(订阅模块)

- 日期:2026-12-03
- 分支:`feat/project-subscription-notify`(基于 liuqi)
- worktree:`E:\qbb\github_not_me\rushes-lab-feat-subscription-notify`(下文相对路径均以此仓根为基准)
- 需求来源:用户口头需求(2026-12-03):所有用户可订阅项目,项目有新素材上传时通过 App 提醒/企业微信机器人提醒;1 分钟内同项目去重;PC 浏览器系统级通知;通知中心可查看并可跳转素材所在文件夹。
- 用户约束:全程不提问,模糊点 PM 自行拍板;iOS 免真机(用户自测);安卓测试包用 MuMu 模拟器;企微测试 webhook 由用户提供。

## 1. 背景与目标

素材库以项目为单位协作,用户(尤其非直接参与者)希望「关注」若干项目,有新素材上传时被动获知,而不必反复手动进项目翻看。本期交付:

1. 新增「订阅」模块:所有登录用户可对**自己可见(can_view)的项目**增删改订阅;
2. 上传触发提醒:项目内新素材落库后,按订阅的通知方式(App 站内通知 / 企业微信机器人 webhook)推送;同项目 60 秒窗口内只提醒一次;
3. PC 端支持浏览器系统级通知(Notification API,点击聚焦并跳转);
4. 通知中心(双端已有)新增 `upload_alert` 类型,点击可跳到新素材所在文件夹;
5. 企微文案首行为 `你关注的「XXX」有新素材上传`(XXX=项目名)。

**红线评估**:可行,成本中等。1 张新表 + 5 个端点 + 2 个新后端服务 + 2 处上传 hook + 双端 UI。无架构推翻、无 FGA model 变更、无依赖新增(后端 httpx 已有;web/App 零新依赖)。不需要问询用户。

## 2. 功能点明细(逐条可验收)

| # | 功能点 | 验收标准 |
|---|---|---|
| F1 | 订阅列表 | `GET /api/v1/subscriptions` 返回本人全部订阅(含项目名/code/channels/webhook),按创建时间倒序 |
| F2 | 新建订阅 | 选 1..50 个可见项目 + 1..2 种通知方式;批量项目拆成一行/项目落库;重复订阅 409 |
| F3 | 通知方式校验 | channels ⊆ {app, wecom} 非空;含 wecom 时 webhook 必填且必须匹配 `https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=<UUID>` |
| F4 | 修改订阅 | `PATCH /{id}` 仅本人;可改 channels 与 webhook;不可改项目(改项目=删了重订) |
| F5 | 删除订阅 | `DELETE /{id}` 仅本人,204 |
| F6 | 订阅上限 | 每用户最多 100 条,超出 409 |
| F7 | 权限边界 | 仅可订阅 can_view 的项目(系统 admin 直通);不可见/不存在/已删项目一律 404 反探测 |
| F8 | 上传触发 | Web/App/MCP multipart 上传 complete 与百度网盘导入落库后触发;livp 解包、缩略图衍生**不**触发 |
| F9 | 去重 | 同项目 60s 窗口内只提醒一次(Redis SETNX `sub:alert:{project_id}` EX 60);Redis 不可用降级为不去重(放行) |
| F10 | 站内通知 | 为每个订阅者写一条 `notifications` 记录,kind=`upload_alert`,title=`你关注的「{项目名}」有新素材上传`,body=`{文件名} 已上传至「{文件夹名}」`,link=项目文件夹页;**不发邮件** |
| F11 | 企微推送 | 对配置了 wecom 渠道的订阅,POST 其 webhook,text 消息首行 `你关注的「XXX」有新素材上传`,次行 `{文件名} · {文件夹名}`;5s 超时;失败仅 log 不影响其他订阅者 |
| F12 | 通知时权限复核 | 提醒落库前对每个订阅者重验 can_view(防失去访问权后继续收到动态);失败/无权跳过该订阅者 |
| F13 | 通知中心跳转 | 双端通知中心点击 upload_alert 通知 → 跳到该项目对应文件夹页(Web 走 link;App 走 `/folders` 命名路由)并标已读 |
| F14 | PC 桌面通知 | 前台轮询发现新 upload_alert 未读时弹浏览器系统通知;点击聚焦窗口并跳转;通知页提供开关(权限申请+localStorage 记忆);权限被拒/不支持时静默降级为仅站内 |
| F15 | App 前台横幅 | App 前台轮询发现新 upload_alert 未读时经 flutter_local_notifications 弹本地横幅(复用 Notifier;无推送通道,后台不弹=已知边界);横幅点击仅打开 App |
| F16 | 审计 | 订阅增/改/删写审计事件 `subscription_changed`(details.action=created/updated/deleted);提醒扇出写既有 `notification_sent`;**全局新增 event_type 仅此 1 个** |
| F17 | 入口 | Web:「我的订阅」进 UserMenu 下拉 + 移动端「更多」抽屉 + 路由 `/subscriptions`;App:「我的」页协作组新增「我的订阅」行 + 命名路由 |

## 3. 组件拆分方案

### 3.1 后端(API,单工作包——表类被多文件依赖,不拆并行)

| 文件 | 动作 | 内容 | 预估行数 |
|---|---|---|---|
| `material-storage/api/app/db/tables.py` | 改 | 追加 `ProjectSubscription` 表类 | +30 |
| `material-storage/api/app/db/migrations/versions/2026_12_03_0025_project_subscriptions.py` | 新 | 建表迁移(revision `20261203_0025`,down `20261120_0024`) | ~60 |
| `material-storage/api/app/models/__init__.py` | 改 | 末尾追加 4 个 schema | +70 |
| `material-storage/api/app/routers/subscriptions.py` | 新 | CRUD 5 端点 | ~330 |
| `material-storage/api/app/services/wecom_webhook.py` | 新 | 企微 webhook text 推送 | ~70 |
| `material-storage/api/app/services/subscription_notify.py` | 新 | 去重+扇出+权限复核 | ~230 |
| `material-storage/api/app/services/notifications.py` | 改 | VALID_KINDS 加 `upload_alert`;`create_notification` 加 `send_email: bool = True` 参数(默认行为不变) | +15 |
| `material-storage/api/app/routers/assets.py` | 改 | complete_upload 落库后 BackgroundTask 挂 `run_upload_alert_bg` | +10 |
| `material-storage/api/app/workers/baidu_backup.py` | 改 | asset 落库 commit 后 try/except 内联 await | +10 |
| `material-storage/api/app/main.py` | 改 | 注册 router(prefix `/api/v1/subscriptions`,带 mcp gate) | +3 |
| `rushes-spec/material-storage/ops-manual.md` | 改 | §12 审计事件清单/附录 A +`subscription_changed`(计数注释同步 +1) | +3 |
| `material-storage/api/tests/test_subscriptions.py` | 新 | CRUD 测试 | ~400 |
| `material-storage/api/tests/test_subscription_notify.py` | 新 | 去重/扇出/企微 mock 测试 | ~350 |

### 3.2 Web(单工作包)

| 文件 | 动作 | 内容 | 预估行数 |
|---|---|---|---|
| `material-storage/web/src/lib/desktopNotify.ts` | 新 | 浏览器通知封装(支持性/权限/弹送/点击回调) | ~90 |
| `material-storage/web/src/pages/SubscriptionsPage.tsx` | 新 | 订阅列表页 | ~280 |
| `material-storage/web/src/components/SubscriptionFormModal.tsx` | 新 | 新建/编辑弹窗(项目多选+渠道+联动 webhook) | ~230 |
| `material-storage/web/src/api/hooks.ts` | 改 | +4 hooks(list/create/update/delete) | +60 |
| `material-storage/web/src/api/types.ts` | 改 | +Subscription 类型;NotificationKind 联合 +`upload_alert` | +15 |
| `material-storage/web/src/App.tsx` | 改 | 路由 `/subscriptions`(lazy) | +3 |
| `material-storage/web/src/components/UserMenu.tsx` | 改 | 「我的订阅」入口 | +6 |
| `material-storage/web/src/components/MobileTabBar.tsx` | 改 | 更多抽屉入口 | +5 |
| `material-storage/web/src/lib/labels.ts` | 改 | EVENT_TYPE_LABEL +`subscription_changed`;NOTIFICATION_KIND_LABEL +`upload_alert` | +2 |
| `material-storage/web/src/pages/NotificationsPage.tsx` | 改 | KIND_COLOR +upload_alert;头部浏览器通知开关;新通知到达弹桌面通知 | +60 |
| `material-storage/web/src/pages/AdminAuditPage.tsx` | 改 | EVENT_TYPES 过滤清单 +`subscription_changed` | +1 |

### 3.3 App(Flutter,单工作包)

| 文件 | 动作 | 内容 | 预估行数 |
|---|---|---|---|
| `material-storage/app/lib/core/api/subscriptions_api.dart` | 新 | 订阅 API 域封装 | ~70 |
| `material-storage/app/lib/models/subscription.dart` | 新 | Subscription 模型 | ~60 |
| `material-storage/app/lib/core/api/ms_api.dart` | 改 | 注册 `subscriptions` 域 | +3 |
| `material-storage/app/lib/features/subscriptions/subscriptions_page.dart` | 新 | 订阅列表页 | ~260 |
| `material-storage/app/lib/features/subscriptions/subscription_form_sheet.dart` | 新 | 新建/编辑表单弹层 | ~280 |
| `material-storage/app/lib/features/me/me_page.dart` | 改 | 协作组「我的订阅」入口 | +8 |
| `material-storage/app/lib/app.dart` | 改 | 路由 `/subscriptions` | +8 |
| `material-storage/app/lib/models/notification.dart` | 改 | kind 中文映射 +`upload_alert` | +2 |
| `material-storage/app/lib/features/notifications/notifications_page.dart` | 改 | upload_alert 跳转分支(仿 folder_invite 先例) | +25 |
| `material-storage/app/lib/core/polling_controller.dart` | 改 | UnreadPoller:未读上涨时拉最新列表,新 upload_alert 经 Notifier 弹横幅(前台、权限已授、去重记录已见 id) | +55 |
| `material-storage/app/lib/...`(实现时 grep 审计事件清单定位) | 改 | App 审计筛选清单 +`subscription_changed`(计数注释 +1) | +2 |
| `material-storage/app/test/features/subscriptions_page_test.dart` | 新 | 页面测试(fake API harness) | ~250 |
| `material-storage/app/test/features/notifications_upload_alert_test.dart` | 新 | upload_alert 跳转+横幅触发测试 | ~150 |

### 3.4 组件依赖与数据流

```
上传完成(assets.complete_upload / workers.baidu_backup)
   └→ run_upload_alert_bg(asset_id)   [services/subscription_notify.py]
        ├→ Redis SETNX 去重(60s/项目)
        ├→ 读订阅(subscriptions 表 by project_id)
        ├→ 逐订阅者 FGA can_view 复核
        ├→ app 渠道 → create_notification(kind=upload_alert, link=文件夹页)  ──→ Web/App 通知中心(30s 轮询未读)
        │                                       └→ Web 桌面通知 / App 本地横幅(前台检测到新未读)
        └→ wecom 渠道 → services/wecom_webhook.send_wecom_text(webhook, 文案)
订阅 CRUD(web/app UI) → /api/v1/subscriptions → subscriptions 表 + audit(subscription_changed)
```

### 3.5 可复用资产映射(直接复用,禁止重写)

- 后端:`services/notifications.py` 的 `create_notification` + `_web_url` + `run_*_bg` 自开 session 模式;`audit.write()`;`app.state.redis` SETNX 先例(assets.py:122-133);`user_preferences.py` router 样板;0019 迁移建表样板;PAT 409 限额先例。
- Web:`useProjects`/`useAllProjects`;`Select mode="multiple"`(AdminUsersPage:408);`shouldUpdate` 条件挂载表单项(RequestAccessModal:157);hooks invalidate 模式;`NotificationsPage` 已读/跳转;`tlabel`。
- App:`PollingController`/`UnreadPoller`;`Notifier.I`(flutter_local_notifications 22.3.2,已配 Android 渠道+iOS banner);`AppTextField`/`AppRow`/`PageHeader`/`EmptyState` 组件族;`remote_picker_sheet` 多选范式;`me_page` AppRow 入口;`api_harness.dart` 假 API 测试基建;通知页 folder_invite 跳转先例(notifications_page.dart:149-186)。
- 企微协议参照:`app/lib/services/wecom_push.dart`(Dart 实现,webhook 两步流程注释;API 侧只做 text 推送,不需要 upload_media)。

## 4. 数据库修改方案

新表 `project_subscriptions`(迁移 `2026_12_03_0025_project_subscriptions.py`,revision=`20261203_0025`,down_revision=`20261120_0024`,纯增量):

| 列 | 类型 | 约束 |
|---|---|---|
| id | UUID PK | server_default 按仓内既有 UUID PK 先例(如 0020 PAT 表写法) |
| user_id | UUID | FK users.id ON DELETE CASCADE, NOT NULL |
| project_id | UUID | FK projects.id ON DELETE CASCADE, NOT NULL |
| channels | ARRAY(String(16)) | NOT NULL,server_default `'{}'`(枚举 app/wecom,应用层校验) |
| wecom_webhook | Text | NULLABLE |
| created_at / updated_at | TimestampMixin | server_default now() |

- UniqueConstraint `(user_id, project_id)` 命名 `uq_project_subscriptions_user_project`;
- Index `ix_project_subscriptions_project_id`(project_id)——上传触发按 project_id 查询是热路径;
- 存量数据迁移:无(新表);downgrade=drop table。
- 既有表零改动;notifications 表零改动(kind 是 String(32) 动态值);audit 零改动。

## 5. 接口定义(prefix `/api/v1/subscriptions`,全部 `get_current_user` 认证 + mcp gate)

### GET `` → 200 `SubscriptionOut[]`
```json
[{ "id": "uuid", "project_id": "uuid", "project_name": "str", "project_code": "str",
   "channels": ["app","wecom"], "wecom_webhook": "str|null",
   "created_at": "iso", "updated_at": "iso" }]
```

### POST `` → 201 `SubscriptionOut[]`(按 project_ids 逐条返回)
入参:`{ "project_ids": UUID[1..50], "channels": ["app"|"wecom"][1..2], "wecom_webhook": "str|" }`
- 404 `project not found` —— 任一项目不存在/已删/不可见(系统 admin 直通)
- 409 `subscription already exists: <项目名>`(列首个冲突项目)
- 409 `subscription limit exceeded`(existing + 新增 > 100)
- 422:channels 空/含非法值;含 wecom 而 webhook 缺失;webhook 不匹配 `^https://qyapi\.weixin\.qq\.com/cgi-bin/webhook/send\?key=[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$`;提供了 webhook 但 channels 不含 wecom

### PATCH `/{id}` → 200 `SubscriptionOut`
入参:`{ "channels"?: [...], "wecom_webhook"?: "str|" }`(至少一项;校验规则同 POST)
- 404 `subscription not found`(不存在或非本人)
- 422 同上(channels 改后若含 wecom 且(库内无 webhook 且请求未带)→ 422)

### DELETE `/{id}` → 204
- 404 `subscription not found`

错误响应沿用仓内裸 `HTTPException(status, "message")`(detail 字符串),无结构化 code。

## 6. 前端改动点

- Web:订阅页(列表+新建/编辑弹窗+删除确认)、路由、UserMenu/移动端入口、通知页 kind 色与桌面通知开关、桌面通知模块、labels/types 同步、审计过滤清单同步。
- App:订阅页+表单弹层、API 域+模型+注册、「我的」入口、路由、通知页跳转分支、kind 中文映射、UnreadPoller 前台横幅增强。

## 7. 后端改动点

见 §3.1。要点:hook 只挂两处 asset 落库 commit 后;`run_upload_alert_bg(asset_id)` 自含加载(asset→folder→project),任一环缺失静默返回;企微推送 httpx 5s 超时 best-effort;去重键 `sub:alert:{project_id}` EX 60,Redis 异常降级放行;`create_notification` 新增 `send_email` 参数且本场景传 False(默认 True 保持既有调用行为不变);FGA 复核按 services/permissions.py 的 client 构造方式在服务内自建(api 与 worker 进程均可用;FGA 调用异常时跳过该订阅者=fail-closed)。

## 8. 测试功能点

后端(容器内 pytest):
1. POST 双项目建 2 行、返回含项目名;重复(含同批重复/与库内重复)409;第 101 条 409;
2. 404:不可见项目(非 admin 无 can_view)、不存在 UUID、已软删项目;系统 admin 可订阅任意存在项目;
3. 422 全分支(channels 空/非法值/wecom 缺 webhook/webhook 格式错/webhook 无 wecom);
4. PATCH:本人改成功;他人订阅 404;channels 去掉 wecom 后 webhook 保留;补 webhook 通过校验;
5. DELETE 本人 204+行消失;他人 404;
6. GET 只含本人订阅、倒序、含项目名/code;
7. 去重:同项目第二次触发 60s 内无新通知;不同项目互不影响;Redis 降级仍发;
8. 扇出:app 渠道落通知(title/body/link/kind 断言);wecom 渠道 httpx mock 断言 URL+payload+首行文案;双渠道并存;订阅者无 can_view 被跳过;项目已删静默;通知不带邮件;
9. wecom_webhook 服务:errcode=0→True;errcode≠0/网络异常→False 不抛;
10. 迁移冒烟:upgrade 建表+唯一约束存在。

App(flutter test):订阅页列表/新建校验(勾企微必填 webhook)/编辑/删除;通知页 upload_alert 中文徽标+跳转 /folders;UnreadPoller 新 upload_alert 触发 Notifier(假插件断言)。

Web:无测试设施——验收口径 `pnpm build`(tsc+ vite)与 `pnpm lint` 双绿 + 人工抽测(第 4 步后由我在 dev 环境人工验证)。

## 9. 模糊点与决策记录(用户授权 PM 自行拍板,「不提问」)

| # | 模糊点 | 决策 | 理由 |
|---|---|---|---|
| D1 | 「App 提醒」的实现形态 | 站内通知中心+未读红点(已有)**加**前台轮询本地横幅;不做 FCM/APNs 后台推送 | 项目无任何推送通道基建(无极光/FCM;iOS unlisted 分发),自建推送天价成本触红线;前台横幅+通知中心已满足「获知新素材」,iOS 用户自测明示接受 |
| D2 | 订阅数据粒度 | 一行=(user, project),批量创建拆多行;唯一约束防重 | 编辑/删除/去重语义最简,避免 M2M 与 webhook 冗余 |
| D3 | 去重口径 | 项目级全局 60s(所有订阅者共享窗口);首个上传事件触发,窗口内后续吞掉 | 按需求原文「1分钟内同一项目只提醒一次」;SETNX EX 60 惯例现成 |
| D4 | webhook 安全校验 | 强制 qyapi.weixin.qq.com 官方域名前缀+UUID key | 用户可填任意 URL 是 SSRF 注入面,锁死官方域 |
| D5 | 触发点 | 仅 2 处 asset 落库后;衍生/缩略图不算 | 调研实证全仓 Asset 创建仅此 2 处 |
| D6 | 通知时权限复核 | 每次提醒前重验 can_view,异常 fail-closed 跳过 | 失去访问权后不应继续获知项目动态(隐私);FGA client 可在 worker 上下文自建 |
| D7 | 邮件 | upload_alert 不发邮件 | 上传高频,邮件即骚扰;create_notification 加参数默认不变 |
| D8 | 上限 | 每用户 100 条;单次创建 ≤50 项目 | 对齐 PAT/授权模板既有上限惯例 |
| D9 | 企微消息格式 | text 类型;首行需求原文文案,次行 `{文件名} · {文件夹名}` | 满足文案要求且带定位信息;text 最稳(markdown 转义坑) |
| D10 | 审计 | 仅新增 1 个 event_type `subscription_changed`(action 三态);扇出复用既有 notification_sent | 审计 event 新增须四处同步计数(labels/审计页/App/ops-manual 附录),压到 1 个 |
| D11 | 桌面通知范围 | 仅 upload_alert 类型触发;通知页开关+localStorage;拒绝/不支持静默降级 | 不劫持其他类型通知;浏览器 Notification 无 SW 也能用(前台页面存活即可) |
| D12 | 入口 | Web=UserMenu+移动端更多抽屉+路由;App=我的页协作组行+命名路由 | 双端既有惯例位置 |
| D13 | 横幅点击行为 | App 系统横幅点击仅打开 App;跳文件夹由通知中心承接 | 需求只要求「通知中心」可点击跳转;横幅深链是超范围增强 |
| D14 | 标题长度保护 | 项目名截 100 字符再拼 title | notifications.title 列 String(255) 防溢出 |

## 10. 部署与发版预告(本周期收尾,不在开发包内)

- dev:分片通道增量部署;**有新迁移 0025 → restart 前必跑 `alembic upgrade head`**;restart 后连带 poc-nginx;SPA 单独 tar。
- prod:deploy-hh2 §0 SOP 逐项打勾(对账→代码→alembic→restart→poc-nginx→双入口验证)。
- 安卓:dev 阶段 dart-define 指向 dev 入口出测试包装 MuMu;终局 release.mjs 发七牛正式版。
- 企微实测:在 dev 建含 wecom 渠道订阅,webhook 用用户给定 key(a72450dd-0be0-4fe5-848c-052cdf1b4d28),上传素材验证群消息。
