# 测试用例清单:项目订阅 + 新素材上传提醒(订阅模块)

- 日期:2026-12-03
- 依据:`docs/qdev/2026-12-03-project-subscription-notify.md`(§2 功能点 F1–F17、§5 接口、§8 测试功能点、§9 决策 D1–D14)
- worktree:`E:\qbb\github_not_me\rushes-lab-feat-subscription-notify`
- 用途:供专职测试子智能体逐条执行。本文档只是清单,不改产品代码。
- 编号规则:`TC-B-xx` 后端(容器内 pytest)/ `TC-W-xx` Web(dev 人工抽测)/ `TC-A-xx` App(MuMu)/ `TC-R-xx` 回归 / `TC-X-xx` 专项(企微实测)与边界异常。
- 优先级:P0=主链路必过;P1=校验与常规边界;P2=降级/极端/可选。

## 重要现状说明(执行前必读)

截至本清单生成时(2026-12-03),开发包**尚未落盘**:

- `material-storage/api/tests/` 下**无** `test_subscriptions.py` / `test_subscription_notify.py`;
- `app/routers/subscriptions.py`、`app/services/subscription_notify.py`、`app/services/wecom_webhook.py`、迁移 `0025`、Web/App 订阅页均不存在(仓库为需求基线)。

因此:

1. **后端全部用例按需求 §5/§8/§9 推导**,表中「开发包覆盖(预期)」列为按 §3.1 预估归属。**执行口径一律以开发包测试文件为准**:开发包已覆盖的用例=运行并核对断言;未覆盖的用例=由执行子智能体按本表自行编写并执行。
2. Web 无测试设施,验收口径 = `pnpm build` + `pnpm lint` 双绿 + 本清单人工抽测。
3. App 计划中的 `test/features/subscriptions_page_test.dart`、`notifications_upload_alert_test.dart` 也未落盘,flutter test 部分同样以开发包为准。

## §0 全局前置与环境准备(一次性)

| # | 前置项 | 内容 | 验证方式 |
|---|---|---|---|
| E0-1 | dev 部署就绪 | dev 通道已部署含迁移 0025(restart 前已跑 `alembic upgrade head`),ms-api restart,poc-nginx 连带 | `GET http://47.108.196.211:8080` 可打开;`/api/v1/subscriptions` 未带认证返回 401(路由已注册而非 404) |
| E0-2 | 容器 pytest 可跑 | 仓内惯例:`docker exec ms-api pytest tests/<file> -v`;无 conftest,测试文件自带 `app_with_lifespan`/`client` fixture;dev 环境 `X-User-Id` header 模拟身份;已知 seed ID:`EVAN_ID=3f1b659e-9ef1-4e65-aa03-4407ad7bcfc4`(org+system admin)、`OUTSIDER_ID=00000000-0000-0000-0000-0000000000aa`(零权限);`tests/helpers/fake_redis.py` 可仿用于 Redis 降级 | 任跑一个既有文件(如 test_user_preferences.py)通过 |
| E0-3 | Web dev | Chrome/Edge 桌面浏览器,登录 evan(管理员) | 登录成功进项目列表 |
| E0-4 | App dev | MuMu 模拟器安装 dev APK(flutter build 以 dart-define 指向 dev 入口 `http://47.108.196.211:8080`,dart-define 键名以开发包/仓内既有惯例为准);系统通知权限已授 | App 登录后「我的」页可见 |
| E0-5 | 企微机器人 | 测试群机器人存活,webhook = `https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=a72450dd-0be0-4fe5-848c-052cdf1b4d28`,可人工查看群消息 | 群内发条测试消息确认机器人在线(或直接由 TC-X-02 验证) |
| E0-6 | 测试数据 | 测试项目 P1、P2(evan 建或可见);可登录 UI 的普通账号 U1(对 P1/P2 有 can_view);上传素材若干(jpg+mp4,兼顾缩略图回归);evan 为 system admin 可直通可见性 | 项目列表可见 P1/P2 |
| E0-7 | 账号不足的降级方案 | 若 dev 仅有 evan 一个可登录 UI 账号:「订阅者视角」可由 evan 自身承担(system admin can_view 直通):evan 建订阅 → 另一标签页/另一账号通道上传 → evan 通知中心观察;U1 相关用例标注「需双账号,缺则改为 API(X-User-Id)建订阅 + evan UI 观察」 | — |
| E0-8 | mcp gate 注意 | 订阅 router 挂在带 `mcp_gate` 的组(同 main.py 既有惯例)。curl/pytest 直调时按仓内 gate 口径携带所需头(以开发包实现与 `app/services/mcp_gate.py` 为准);Web/App UI 走正常通道不受影响 | 开发包交付后核对 |

---

## §1 后端用例(容器内 pytest,TC-B)

执行方式:`docker exec ms-api pytest tests/test_subscriptions.py tests/test_subscription_notify.py -v`(文件名以开发包为准)。鉴权:dev 下请求头 `X-User-Id: <user_id>`。P1/P2 等级可按批执行。

| 编号 | 用例 | 优先级 | 前置 | 步骤 | 期望 | 覆盖功能点 | 开发包覆盖(预期) |
|---|---|---|---|---|---|---|---|
| TC-B-01 | POST 双项目批量创建 | P0 | 已登录用户;P1/P2 可见 | `POST /api/v1/subscriptions` body=`{"project_ids":[P1,P2],"channels":["app"]}` | 201;返回数组 2 条,逐条含 `project_name`/`project_code`/`channels`/`wecom_webhook=null`/`created_at`/`updated_at`;`project_subscriptions` 落 2 行 | F1 F2 | test_subscriptions.py;以开发包测试文件为准 |
| TC-B-02 | 同批重复项目 409 | P1 | 同上 | `POST` `project_ids=[P1,P1]` | 409,不落任何行 | F2 | test_subscriptions.py |
| TC-B-03 | 与库内重复 409 | P1 | 已存在 P1 订阅 | `POST` `project_ids=[P1]` | 409,message 含首个冲突项目名(如 `subscription already exists: <P1名>`) | F2 | test_subscriptions.py |
| TC-B-04 | 第 101 条 409 | P1 | 已有 100 条订阅(DB 直插或循环创建,唯一 marker 圈定) | `POST` 新项目 1 条 | 409 `subscription limit exceeded` | F6 | test_subscriptions.py |
| TC-B-05 | 单次超 50 项目 422 | P2 | 同上 | `POST` `project_ids` 51 个 | 422(入参上限 1..50) | F2 D8 | test_subscriptions.py;若开发包未含则补 |
| TC-B-06 | 不可见项目 404 | P0 | 非 admin 用户(OUTSIDER)对 P 无 can_view | `POST` `project_ids=[P]` | 404 `project not found`(反探测,不区分不可见/不存在) | F7 | test_subscriptions.py |
| TC-B-07 | 不存在 UUID 404 | P1 | 同上 | `POST` `project_ids=[随机 UUID]` | 404 | F7 | test_subscriptions.py |
| TC-B-08 | 已软删项目 404 | P1 | 项目 deleted_at 非空(API 建后软删) | 非.admin 用户 `POST` 该项目 | 404(admin 亦 404,与 pin 守门口径对齐以开发包为准) | F7 | test_subscriptions.py |
| TC-B-09 | 系统 admin 直通 | P1 | evan(system admin),对 P 无显式 can_view | `POST` `project_ids=[P]` | 201 成功 | F7 | test_subscriptions.py |
| TC-B-10 | channels 空 422 | P1 | 已登录 | `POST` `channels=[]` | 422 | F3 | test_subscriptions.py |
| TC-B-11 | channels 非法值 422 | P1 | 同上 | `channels=["email"]` | 422 | F3 | test_subscriptions.py |
| TC-B-12 | 含 wecom 缺 webhook 422 | P1 | 同上 | `channels=["wecom"]` 且无 webhook | 422 | F3 | test_subscriptions.py |
| TC-B-13 | webhook 格式错 422 | P1 | 同上 | webhook 分别试:`https://example.com/webhook`、`https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=非UUID` | 均 422(正则锁官方域+UUID,见 D4) | F3 D4 | test_subscriptions.py |
| TC-B-14 | 带 webhook 无 wecom 422 | P1 | 同上 | `channels=["app"]` + 合法 qyapi webhook | 422 | F3 | test_subscriptions.py |
| TC-B-15 | PATCH 本人改成功 | P0 | 本人订阅(channels=[app]) | `PATCH /api/v1/subscriptions/{id}` body=`{"channels":["wecom"],"wecom_webhook":"合法URL"}` | 200;返回更新后值;GET 复核生效 | F4 | test_subscriptions.py |
| TC-B-16 | PATCH 他人订阅 404 | P1 | U2 的订阅 | U1 `PATCH {id}` | 404 `subscription not found` | F4 | test_subscriptions.py |
| TC-B-17 | PATCH 去 wecom 保留 webhook | P1 | 本人订阅 channels=[app,wecom]+webhook | `PATCH` `{"channels":["app"]}` | 200;`wecom_webhook` 库内保留(GET 可见),不 422 | F4 | test_subscriptions.py |
| TC-B-18 | PATCH 补 webhook 通过校验 | P1 | 本人订阅 channels=[app] 无 webhook | ① `PATCH` `{"channels":["app","wecom"]}`(不带 webhook)→ ② `PATCH` 同 body + 合法 webhook | ① 422(库内无且请求未带)② 200 | F3 F4 | test_subscriptions.py |
| TC-B-19 | PATCH 空/越权 payload | P2 | 本人订阅 | ① body=`{}` ② body 带 `project_ids` 试图改项目 | ① 422(至少一项)② `project_ids` 不存在该字段:被忽略或 422(以开发包 schema 为准),**项目不可变** | F4 | test_subscriptions.py;若开发包未含则补 |
| TC-B-20 | DELETE 本人 204 | P0 | 本人订阅 | `DELETE /api/v1/subscriptions/{id}` | 204;GET 列表该行消失 | F5 | test_subscriptions.py |
| TC-B-21 | DELETE 他人/不存在 404 | P1 | 他人订阅 / 随机 UUID | `DELETE` 各一次 | 均 404 | F5 | test_subscriptions.py |
| TC-B-22 | GET 只含本人、倒序、字段全 | P0 | U1、U2 各有订阅 | U1 `GET /api/v1/subscriptions` | 仅 U1 的行;按 created_at 倒序(后建的在前);含项目名/code/channels/webhook/时间戳 | F1 | test_subscriptions.py |
| TC-B-23 | 未认证 401 | P1 | 无 | 不带任何认证头 `GET /api/v1/subscriptions` | 401(get_current_user 生效;mcp gate 口径以开发包为准) | §5 | 待确认;若开发包未含则补 |
| TC-B-24 | 审计 subscription_changed 三态 | P1 | 已登录 | 依次 POST/PATCH/DELETE 后查 audit_events | 各写一条 `subscription_changed`,details.action 分别为 created/updated/deleted;扇出仍写既有 `notification_sent`;全局新增 event_type 仅此 1 个 | F16 | 待确认;若开发包未含则补 |
| TC-B-25 | 去重:同项目 60s 内只一次 | P0 | P1 有 app 渠道订阅者;Redis 可用 | 对 P1 连续两次资产落库触发(间隔<60s;可直接调 `run_upload_alert_bg` 或走 complete_upload) | 仅第一次产生通知;第二次无新 notifications 行、无企微 POST;Redis 存在 `sub:alert:{project_id}` 且 EX=60 | F9 D3 | test_subscription_notify.py |
| TC-B-26 | 去重:不同项目互不影响 | P1 | P1、P2 各有订阅者 | 60s 内先后触发 P1、P2 | 两项目各自都发(窗口按项目隔离) | F9 | test_subscription_notify.py |
| TC-B-27 | Redis 降级仍发 | P1 | Redis 不可用(fakeredis 抛错/未配置,仿 helpers/fake_redis.py) | 同项目连续触发两次 | 两次都发(降级=放行);无 5xx、不崩 | F9 D3 | test_subscription_notify.py |
| TC-B-28 | app 渠道扇出断言 | P0 | app 渠道订阅者(有 can_view) | 触发一次上传提醒 | 新 notifications 行:kind=`upload_alert`;title=`你关注的「{项目名}」有新素材上传`;body=`{文件名} 已上传至「{文件夹名}」`;link=项目文件夹页(web_url 形态);**未发邮件**(create_notification send_email=False 路径,SMTP enabled 下也不发) | F10 D7 | test_subscription_notify.py |
| TC-B-29 | wecom 渠道扇出断言 | P0 | wecom 渠道订阅;mock httpx | 触发一次;捕获 POST | POST URL=订阅 webhook;payload text 首行=`你关注的「{项目名}」有新素材上传`,次行=`{文件名} · {文件夹名}`;msgtype=text | F11 D9 | test_subscription_notify.py |
| TC-B-30 | 双渠道并存 | P1 | channels=[app,wecom] 订阅 | 触发一次 | 既落站内通知又 mock 捕获到企微 POST,各一次 | F10 F11 | test_subscription_notify.py |
| TC-B-31 | 无 can_view 跳过 | P0 | 订阅者订阅后被撤销 can_view(FGA 移除) | 触发一次 | 该订阅者被跳过:无 notifications 行、无企微 POST;其他有权订阅者不受影响 | F12 D6 | test_subscription_notify.py |
| TC-B-32 | 项目已删静默 | P1 | 触发时 asset→folder→project 链断(项目已删/资产缺环) | 调 `run_upload_alert_bg(asset_id)` | 静默返回,不抛异常、不落通知 | F8 F12 | test_subscription_notify.py |
| TC-B-33 | 单订阅者失败不传染 | P1 | 两个订阅者:其一 wecom mock 抛错,其二正常 | 触发一次 | 失败仅 log;第二订阅者的通知/企微照发;无未处理异常 | F11 | test_subscription_notify.py |
| TC-B-34 | wecom 服务 errcode=0→True | P1 | mock 响应 `{"errcode":0}` | 调 `send_wecom_text` | 返回 True | F11 | test_subscription_notify.py |
| TC-B-35 | errcode≠0→False 不抛 | P1 | mock 响应 `{"errcode":93000,...}` | 同上 | 返回 False,无异常 | F11 | test_subscription_notify.py |
| TC-B-36 | 网络异常/超时→False 不抛 | P1 | mock httpx 抛 Timeout(5s 超时配置) | 同上 | 返回 False,无异常外泄 | F11 | test_subscription_notify.py |
| TC-B-37 | 迁移冒烟 | P0 | 空库或已 upgrade | `alembic upgrade head` → 检查表 | `project_subscriptions` 存在;唯一约束 `uq_project_subscriptions_user_project`、索引 `ix_project_subscriptions_project_id` 存在;FK CASCADE;`downgrade -1` 可回滚(表消失) | F1 基础 | test_subscriptions.py 或独立迁移用例;以开发包为准,若未含则补 |
| TC-B-38 | 衍生不触发(负向) | P1 | 已有资产与缩略图管道 | livp 解包、缩略图 variant 生成路径执行 | 不产生 `sub:alert` 键、不扇出任何提醒(仅 2 处 asset 落库 hook,见 D5) | F8 D5 | 待确认;若开发包未含则补 |

---

## §2 Web 用例(dev 环境,人工/浏览器抽测,TC-W)

入口:http://47.108.196.211:8080(登录 evan;双账号场景见 E0-6/E0-7)。每条先过 TC-R-11(build/lint 双绿)再执行。

| 编号 | 用例 | 优先级 | 前置 | 操作步骤 | 期望结果 | 覆盖功能点 |
|---|---|---|---|---|---|---|
| TC-W-01 | UserMenu 入口 | P0 | evan 登录 | ① 右上角头像/用户菜单展开 ② 点「我的订阅」 | 菜单含「我的订阅」项;点击跳转路由 `/subscriptions` | F17 |
| TC-W-02 | 移动端窄档入口 | P1 | 同上 | ① DevTools 设备模拟或窗口压窄至移动断点(<md)② 底部 TabBar 点「更多」展开抽屉 ③ 点「我的订阅」 | 抽屉内含入口;点击同样进入订阅列表 | F17 |
| TC-W-03 | 路由直达 | P2 | 登录态 | 地址栏直接访问 `http://47.108.196.211:8080/subscriptions` | 正常渲染订阅列表(lazy 路由生效);未登录则先引导登录 | F17 |
| TC-W-04 | 列表展示与倒序 | P0 | 已有 ≥2 条订阅 | 打开订阅列表 | 每行含项目名/code/渠道标识/webhook(如有)/创建时间;最新创建在最上;空态有引导文案 | F1 |
| TC-W-05 | 新建-项目多选 | P0 | 无 P1 订阅 | ① 点「新建订阅」② 弹窗内多选 P1、P2(Select multiple)③ channels 勾「App」④ 提交 | 创建成功;列表 +2 行(每项目一行);弹窗关闭 | F2 |
| TC-W-06 | 新建-企微必填校验 | P0 | 打开新建弹窗 | ① channels 勾「企业微信」② webhook 留空 ③ 提交 | 不能提交:按钮禁用或前端校验红字提示;Network 面板确认未发请求(或发了但 422 被友好呈现) | F3 |
| TC-W-07 | 新建-webhook 格式错 | P0 | 同上 | webhook 分别填:`https://example.com/hook`、`https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc`(非 UUID) | 前端拦截或后端 422,提示格式错误;合法 key(如 E0-5 的 key)可通过 | F3 D4 |
| TC-W-08 | 新建-渠道全不勾 | P1 | 同上 | channels 全不勾,选好项目提交 | 不能提交/提示至少选择一种通知方式 | F3 |
| TC-W-09 | 重复订阅 409 呈现 | P1 | P1 已订阅 | 新建弹窗再选 P1 提交 | 后端 409;UI 出现错误提示(信息含项目名),列表数据不脏 | F2 |
| TC-W-10 | 编辑-改渠道+补 webhook | P0 | 有一份 channels=[app] 订阅 | ① 行上「编辑」② 勾上「企业微信」+ 填合法 webhook ③ 保存 | 保存成功;行刷新为双渠道;GET 复核(channels 含 wecom、webhook 非空) | F4 |
| TC-W-11 | 编辑-去掉 wecom 保留 webhook | P1 | 有一份双渠道订阅 | 编辑去掉「企业微信」保存 | 保存成功;webhook 字段仍在(表单/列表可见),不报 422 | F4 |
| TC-W-12 | 删除订阅 | P0 | ≥1 条订阅 | ① 行上「删除」② 确认弹窗确认 | 有确认弹窗;确认后行消失;刷新仍在(已落库) | F5 |
| TC-W-13 | upload_alert 徽标文案 | P1 | 存在一条 upload_alert 通知(先跑 TC-X-02 或 TC-B-28 场景) | 打开通知中心页 | 该行 kind 徽标为中文文案(如「上传提醒」,具体文案以开发包 labels.ts NOTIFICATION_KIND_LABEL 为准),颜色与既有 kind 区分,布局不破 | F10 F13 |
| TC-W-14 | 点击跳转+标已读 | P0 | 同上,通知为未读 | ① 点击该通知行 ② 返回通知中心 | 跳转到该项目对应文件夹页;返回后该行已读(未读点消失/不再计未读 badge) | F13 |
| TC-W-15 | 桌面通知开关-授权 | P0 | Chrome 桌面,通知页 | ① 通知中心头部打开「桌面通知」开关 ② 浏览器权限弹窗点「允许」③ 刷新页面 | 开关开启;权限=granted;刷新后开关仍开(localStorage 记忆) | F14 |
| TC-W-16 | 桌面通知开关-拒绝 | P1 | 权限为默认或先在浏览器站点设置里拒绝 | 打开开关 → 权限弹窗点「阻止」(或权限已是 denied) | 静默降级:不报错、不阻塞,页面功能正常,仅站内通知(D11) | F14 |
| TC-W-17 | 未授权/不支持降级 | P2 | ① 权限保持 default 不理会 ② 或用不支持 Notification 的环境(如内嵌 webview) | 打开开关;正常使用通知页 | 开关不可用或提示但不崩;站内通知照常 | F14 |
| TC-W-18 | 桌面通知弹出 | P0 | 开关已开(granted);订阅 P1(app 渠道);通知中心页(或本页面)保持前台 | 另一会话/账号向 P1 上传一个素材;等待轮询周期(30s 量级) | 浏览器系统级通知弹出,内容为 upload_alert 标题文案 | F14 |
| TC-W-19 | 点击桌面通知聚焦跳转 | P0 | 承 TC-W-18,把浏览器窗口切到后台/其他窗口 | 点击系统通知 | 浏览器窗口聚焦,页面跳转到对应项目文件夹页 | F14 |
| TC-W-20 | 仅 upload_alert 触发桌面通知 | P2 | 开关已开 | 制造一条非 upload_alert 新通知(如 folder_invite 邀请) | 不弹系统桌面通知(仅站内),符合 D11 范围限定 | F14 D11 |
| TC-W-21 | 审计过滤清单同步 | P1 | evan 有管理权限 | ① 审计页打开事件类型过滤 ② 制造一条订阅增/改/删 ③ 过滤 `subscription_changed` | 过滤清单含新事件类型(计数与 ops-manual 同步);能查到 action=created/updated/deleted 事件 | F16 |

---

## §3 App 用例(MuMu 模拟器 + dev APK,TC-A)

前置:E0-4 的 dev APK;登录账号(evan 或 U1);「上传方」由另一会话承担(Web 上传或 MCP)。

| 编号 | 用例 | 优先级 | 前置 | 操作步骤 | 期望结果 | 覆盖功能点 |
|---|---|---|---|---|---|---|
| TC-A-01 | 我的页入口 | P0 | 登录 | ① 底部/侧边进「我的」页 ② 找协作分组 ③ 点「我的订阅」行 | 协作组新增「我的订阅」行;点击进入订阅列表页 | F17 |
| TC-A-02 | 订阅列表展示 | P0 | 已有 ≥2 条订阅 | 打开订阅列表页 | 每行项目名/渠道/webhook(如有)/时间;倒序;空态 EmptyState 正常 | F1 |
| TC-A-03 | 新建-项目多选 | P0 | 列表有新建入口 | ① 新建 ② 项目选择器(仿 remote_picker_sheet 多选)勾 P1、P2 ③ 渠道选 App ④ 提交 | 创建成功列表 +2 行 | F2 |
| TC-A-04 | 渠道联动-企微必填 | P0 | 打开新建/编辑表单弹层 | ① 勾「企业微信」webhook 留空 ② 提交 ③ 补合法 webhook 再提交 | ① 校验拦截不可提交(AppTextField 报错)② 提交成功 | F3 |
| TC-A-05 | 渠道联动-webhook 格式 | P1 | 同上 | webhook 填非 qyapi 域名/非法 key 提交 | 校验拦截,提示格式错误 | F3 D4 |
| TC-A-06 | 编辑订阅 | P1 | 有一份订阅 | 编辑改 channels/webhook 保存 | 保存成功,列表行刷新与后端一致 | F4 |
| TC-A-07 | 删除订阅 | P1 | 有一份订阅 | 删除并确认 | 行消失;后端复核已删 | F5 |
| TC-A-08 | upload_alert 中文徽标 | P1 | 存在 upload_alert 通知 | 打开通知中心 | kind 中文映射含 upload_alert(文案以开发包 notification.dart 为准),不显示原文 key | F13 |
| TC-A-09 | 点击跳转文件夹+已读 | P0 | 未读 upload_alert 通知(link 为文件夹页) | 点击该通知 | 跳 `/folders` 命名路由并带目标项目/文件夹入参(仿 folder_invite 先例);返回后已读 | F13 |
| TC-A-10 | link 解析失败兜底 | P2 | 构造 link 异常的 upload_alert(DB 直改或开发包 harness) | 点击 | 落通用详情弹窗,不崩溃不误跳(仿 `_inviteTarget` null 兜底) | F13 |
| TC-A-11 | 前台横幅弹出 | P0 | App 前台停在任意页;本账号有 P1 订阅(app 渠道) | 另一会话向 P1 上传素材;等待前台轮询周期 | 经 flutter_local_notifications 弹本地横幅(复用 Notifier);通知中心同时有该条未读 | F15 |
| TC-A-12 | 横幅点击仅打开 App | P1 | 承 TC-A-11 横幅存活 | 点横幅 | 仅打开/聚焦 App(不强制跳文件夹,深链为超范围,见 D13);不崩溃 | F15 D13 |
| TC-A-13 | 横幅去重 | P1 | 承 TC-A-11 | 不点横幅,等待下个轮询周期;或将 App 切后台再回前台 | 同一通知 id 不重复弹(已见 id 去重);回前台不弹旧通知 | F15 |
| TC-A-14 | 后台不弹=已知边界 | P2 | App 切到后台/杀进程 | 上传素材 → 回前台 | 后台期间无横幅(D1 已知边界);回前台后通知中心可见该未读;红点/未读数正确 | F15 D1 |

---

## §4 回归清单(既有核心功能抽查,TC-R)

| 编号 | 用例 | 优先级 | 步骤 | 期望 | 覆盖功能点 |
|---|---|---|---|---|---|
| TC-R-01 | 上传主链路+缩略图 | P0 | Web 向 P1 上传 jpg/mp4(livp 亦可) | 素材落库;缩略图正常生成/展示;无新增报错日志 | F8 回归 |
| TC-R-02 | 上传审计事件 | P0 | 同上后查审计页 | 既有上传相关审计事件照常;`subscription_changed` 加入后既有类型清单与计数未错乱(四处同步:labels/审计页/App/ops-manual) | F16 |
| TC-R-03 | 既有通知 folder_invite 双端 | P0 | 发起文件夹协作邀请 → 双端通知中心查看并点击 | 通知照常产生;Web 点击跳文件夹;App 跳 `/folders`;标已读逻辑不变 | F13 回归 |
| TC-R-04 | 既有 approval 通知 | P1 | 触发一条审批类通知(approval_pending/decided) | kind 白名单扩展未影响既有类型;徽标/跳转/邮件行为不变 | F10 回归 |
| TC-R-05 | Web 通知页既有按钮 | P0 | 通知中心:全部已读、行点击跳转、TabBar 未读 badge | 全部照旧工作;新头部开关加入后布局不破 | F13 回归 |
| TC-R-06 | App 传输通知不受影响 | P0 | App 内上传/下载(transfer_queue 既有 Notifier 横幅) | 既有传输完成通知照常;新 upload_alert 横幅逻辑上线后不与之重复弹/冲突(同一素材上传完成,传输通知与 upload_alert 横幅各自语义清晰,不出现双横幅异常风暴) | F15 回归 |
| TC-R-07 | 未订阅项目不触发 | P1 | 向无任何订阅的项目上传 | 不产生 upload_alert 通知、无企微 POST、无 `sub:alert` 键残留副作用 | F8 负向 |
| TC-R-08 | 百度网盘导入触发+任务页 | P1 | 百度网盘导入素材到已订阅项目;另查备份任务状态页 | 导入落库后触发提醒(第二处 hook);既有备份任务列表/状态页不回归 | F8 |
| TC-R-09 | livp 解包不触发 | P1 | 上传 livp 并解包 | 解包产物落库不产生第二次提醒(仅首次 complete 触发一次;配合 60s 窗口验证) | F8 D5 |
| TC-R-10 | MCP 上传通路 | P1 | 经 MCP multipart 上传到已订阅项目 | complete 后触发提醒;router 注册进 mcp gate 组后既有 MCP 端点鉴权/统计不回归 | F8 |
| TC-R-11 | Web 构建双绿 | P0 | worktree 内 `pnpm build` + `pnpm lint`(目录 material-storage/web) | tsc + vite 构建零错误;lint 通过(§8 Web 验收口径) | §8 |
| TC-R-12 | 后端 pytest 全量 | P0 | `docker exec ms-api pytest tests/ -v` 全量 | 既有用例全绿;特别关注 test_db_schema.py / test_notifications_*.py / test_upload_complete.py / test_mcp_gate*.py 与审计系列 | 全局 |
| TC-R-13 | App flutter test 全量 | P0 | worktree 内 `flutter test`(material-storage/app) | 既有用例全绿,含 notifications_page_test.dart、me_* 系列 | 全局 |

---

## §5 企微实测专项(dev 环境,TC-X-01~04)

前置:E0-1 dev 部署完成、E0-5 群机器人在线、E0-6 项目与账号。webhook 固定用:
`https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=a72450dd-0be0-4fe5-848c-052cdf1b4d28`

| 编号 | 用例 | 优先级 | 步骤 | 期望结果 | 覆盖功能点 |
|---|---|---|---|---|---|
| TC-X-01 | dev 配置 wecom 订阅 | P0 | 用 Web(或 App)以 U1(或 evan,见 E0-7)对项目 P1 新建订阅:channels=[app, wecom],webhook 填上述地址 | 保存成功;列表可见双渠道与 webhook | F2 F3 |
| TC-X-02 | 上传触发群消息 | P0 | evan(或另一会话)向 P1 上传一个素材(文件名记为 A) | 群内收到机器人消息:**首行 `你关注的「P1项目名」有新素材上传`**,次行 `A · 所在文件夹名`;同时订阅者站内通知中心收到一条 upload_alert(双渠道并存) | F11 F10 D9 |
| TC-X-03 | 60s 内第二条不提醒 | P0 | 承 TC-X-02,60 秒内再上传第二条素材 B | **无第二次群消息**;站内也无新 upload_alert(项目级全局窗口,D3);60s 后窗口过期 | F9 |
| TC-X-04 | >60s 再传再次提醒 | P0 | 承 TC-X-03,等待窗口过期(≥60s,留余量到 ~70s)再上传素材 C | 群内**再次收到**提醒(首行文案同,次行为 C · 文件夹名);站内新增一条 | F9 |

---

## §6 边界/异常补充用例(TC-X-05~15)

| 编号 | 用例 | 优先级 | 前置 | 步骤 | 期望结果 | 覆盖功能点 |
|---|---|---|---|---|---|---|
| TC-X-05 | Redis 降级不去重 | P1 | dev 可临时停 Redis(侵入性操作,与运维协调;或以开发包 fake 方式在容器内演练) | Redis 停用 → 同项目连续上传两次 → 恢复 Redis | 两次都提醒(降级=放行);接口全程无 5xx;恢复后去重恢复生效 | F9 D3 |
| TC-X-06 | 项目软删后的订阅 | P1 | U1 已订阅 P1 | 软删 P1 → 查 U1 订阅列表 → 尝试再次订阅 P1 → 尝试触发提醒 | 再订阅 404(反探测);上传入口已不可达故不触发;列表口径以开发包实现为准(残留行展示与否记录实际行为) | F7 F8 |
| TC-X-07 | 项目硬删级联 | P2 | DB 直删 P1 行 | 查 `project_subscriptions` | 订阅行级联删除(ON DELETE CASCADE),无孤儿行;后续无触发 | §4 表约束 |
| TC-X-08 | 失去 can_view 后不再提醒 | P0 | U1 订阅 P1(folder grant) | 撤销 U1 对 P1 的授权 → evan 上传素材 | U1 收不到新提醒(站内+企微均无);对 P1 仍可见的其他订阅者照常收到 | F12 D6 |
| TC-X-09 | 100 条上限边界 | P1 | U1 已有 99 条(脚本/DB 辅助构造) | ① 再订 1 条 → ② 再订 1 条(双端各验一次 UI) | ① 成功(满 100)② 409 `subscription limit exceeded`,UI 友好提示 | F6 |
| TC-X-10 | 同批重复选择(UI) | P1 | 新建弹窗 | 项目多选里重复勾选同一项目(若 UI 允许)后提交 | 后端 409 兜底,UI 提示含项目名;或前端选择器天然去重(记录实际行为) | F2 |
| TC-X-11 | webhook 失效不影响 app 渠道 | P0 | 同一订阅 channels=[app,wecom];群机器人被移除或 webhook key 作废(在企微后台移除机器人) | 上传素材 | 企微 POST 失败仅 log(群无消息);**同订阅的 app 渠道照常落站内通知**;接口无 5xx、上传不受影响;其他订阅者不受传染 | F11 |
| TC-X-12 | FGA 异常 fail-closed | P2 | 容器内 mock FGA client 抛错(以开发包 subscription_notify 结构为准) | 触发提醒 | 该订阅者被跳过(不通知),服务不崩;行为与 D6 一致 | F12 D6 |
| TC-X-13 | 项目名超长截断 | P2 | 建名长 >100 字符的项目(DB 直改),U1 订阅之 | 上传素材 | title 按项目名截 100 字符拼接,notifications 落库成功不溢出(String(255),D14);通知中心展示正常 | F10 D14 |
| TC-X-14 | 并发上传仅一条提醒 | P2 | 同项目近同时 complete 两笔(脚本并发触发) | 观察通知与群消息 | 仅一次提醒(SETNX 原子);另一笔被窗口吞掉 | F9 |
| TC-X-15 | 解绑 wecom 后不触发企微 | P1 | 订阅先有 wecom(TC-X-02 已验证) → PATCH 去掉 wecom(TC-B-17) | 上传素材 | 只发站内通知;无企微 POST(残留 webhook 不生效) | F4 F11 |

---

## §7 功能点覆盖矩阵(F1–F17 → 用例号)

| 功能点 | 用例号 |
|---|---|
| F1 订阅列表 | TC-B-01 TC-B-22 TC-W-04 TC-A-02 |
| F2 新建订阅 | TC-B-01/02/03/05 TC-W-05/09 TC-A-03 TC-X-10 |
| F3 通知方式校验 | TC-B-10~14/18 TC-W-06/07/08 TC-A-04/05 TC-X-01 |
| F4 修改订阅 | TC-B-15~19 TC-W-10/11 TC-A-06 TC-X-15 |
| F5 删除订阅 | TC-B-20/21 TC-W-12 TC-A-07 |
| F6 订阅上限 | TC-B-04 TC-X-09 |
| F7 权限边界 | TC-B-06~09 TC-X-06/07 |
| F8 上传触发 | TC-B-32/38 TC-R-01/07/08/09/10 |
| F9 去重 | TC-B-25/26/27 TC-X-03/04/05/14 |
| F10 站内通知 | TC-B-28 TC-W-13/14 TC-A-08/09 TC-X-13 |
| F11 企微推送 | TC-B-29/30/33~36 TC-X-01~04/11/15 |
| F12 权限复核 | TC-B-31 TC-X-08/12 |
| F13 通知中心跳转 | TC-B-28 TC-W-13/14 TC-A-08~10 TC-R-03 |
| F14 PC 桌面通知 | TC-W-15~20 |
| F15 App 前台横幅 | TC-A-11~14 TC-R-06 |
| F16 审计 | TC-B-24 TC-W-21 TC-R-02 |
| F17 入口 | TC-W-01~03 TC-A-01 |

## §8 执行顺序建议与通过标准

1. **第 1 批(P0 主链路)**:TC-B-37(迁移)→ TC-B-01/15/20/22/25/28/29/31 → TC-X-01~04(企微实测)→ TC-W-01/05/12/14/15/18/19 → TC-A-01/03/09/11。任一 P0 失败即阻断,先修复再继续。
2. **第 2 批(P1 校验)**:其余 TC-B / TC-W / TC-A / TC-R-01~06。
3. **第 3 批(P2 降级与极端)**:TC-X-05~15、各 P2 项;侵入性用例(TC-X-05 停 Redis)放最后并在完成后恢复环境。
4. **收尾全量回归**:TC-R-11/12/13(三端构建与测试全绿)。
5. **通过标准**:全部 P0 通过;P1 无未闭环失败(失败项需缺陷记录+复现步骤);P2 失败可标注已知边界/后续跟进;企微专项 TC-X-02/03/04 三条时序行为全部符合。

## 执行产物约定

- 后端:pytest 输出全文留档(执行子智能体自选路径,不落本仓产物亦可,汇报时附摘要)。
- Web/App:关键用例截图或录屏编号与 TC 编号对应;企微群消息以截图为准(TC-X-02/04)。
- 本清单执行过程中**不修改产品代码、不 git commit**;发现缺陷仅记录,由开发侧处理。
