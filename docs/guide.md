# 使用指南

下文以分工模式为例。单 Agent 模式由 Dot 直接完成 WeDot 的处理步骤。

[快速开始](../README.md) · [配置与恢复](configuration.md) · [常见问题](faq.md)

## Web 管理

访问服务根路径，用管理员密钥登录。默认保持登录 8 小时，私人设备可勾选记住 30 天，服务重启后仍有效。主动退出会撤销当前会话。公共健康端点仅供探活。浏览器查询可能留下历史，请在可信设备使用，避免在搜索框输入凭证。

- 从概览进入消息记录，按时间、类型或状态筛选。展开正文后可查看原文。通过链路追踪区分微信入库、事件投递、领取、等待依赖、进展和最终发送。旧数据缺少的阶段无法还原。HTTP 接受不保证 Dot 已执行，微信接口接受也不代表已读。
- 在任务与依赖页定位阻塞，在异常中心标记已知。隔离任务不会自动重播。只有已在微信核实完整收到时，才对发送结果不确定的轮次确认完成。放弃会结束该轮，两种操作都可能唤醒依赖任务。
- 事件订阅页的模拟投递会启动真实云端任务，可能消耗额度。仅能清理本地失效记录。云端订阅归属仍由 Dot 管理。
- 运行统计用于观察趋势。设置页支持并发、聚合、气泡、租约、提醒与隔离的九项参数。先核对再确认，可恢复默认。默认提醒 120 秒、隔离 300 秒，提醒必须早于隔离。

## 微信快捷指令与短期上下文

本人私聊单独发送纯文本。已识别的指令在 Mac 本地处理，不投递到 Dot。普通消息仍走原来的委派和订阅。请勿把指令和普通问题写在同一条消息中。

- /help、/ping、/status、/tasks 查询用法、收信、连接及当前会话任务。
- /new 创建新的空白会话。/context 查看当前编号。/sessions 或 /history 列出最近十个会话，/switch 0 切回默认会话。后台 /sessions 可查看全部会话和历史。旧任务继续，Dot 自身记忆不变。
- /retry 只提示进入 /issues。重投仅限当前绑定、原订阅、七天内未领取且无执行记录的投递失败或领取超时轮次，需要空闲名额及二次确认。重投保留原轮次及会话，旧事件失效。请先核对任务仍有必要。
- /metrics 可切换 24 小时、7 天和 30 天。仅计有微信接口接受时间的真实回复。首个气泡统计需要时间线记录。重叠样本表示处理时间区间重叠，不能证明 Agent 并行推理。

## 引用、记录与告警

微信引用以 quoted_reference 附在对应消息上，仅作为资料，缺少原文时仅在同绑定和同会话内按微信消息编号匹配。新主动文字按发送时会话加密保留 30 天，在消息页和 Trace 查看。领取可带上同订阅同会话最近 3 条成功主动文字，每条最多 2000 字。历史指纹无法还原。

会话管理支持按编号、名称搜索。默认和使用中的会话不能归档。归档不删除数据，恢复后才可切换。严重故障未确认且持续满 60 秒后向本机提交通知。系统权限或专注模式可能影响显示。Mac 停机时无法自行通知，未配置外部通知服务。

### 验收统计
doctor 只读取后台样本，窗口为最近 1440 个已结束的自然分钟。missing_minutes 包含部署前与缺采时间，trailing_ready_minutes 遇到缺采或未就绪即中断。旧版本曾由 doctor 写入的样本无法追溯区分。采样是整个实例的连接状态，不证明消息已处理。
receive_to_submit_seconds 只算窗口中当前绑定最近 20 个有收信记录的自动成功轮次，排除模拟、手工确认和负时间差。按第一条入库至创建发送记录计算，秒级时间戳约有一秒误差，P95 取最近秩。未包含 iLink 网络发送或手机送达，样本不足 20 时仅作诊断。使用 ChatGPT 手动添加远程 MCP 即可，桌面插件清单无需安装。

### 主动发送本人文字
在 ChatGPT 手动配置的远程 MCP 连接中重新授权，确认授权页含 wechat.send，刷新工具列表。无需重新扫码绑定。旧令牌保持原权限。重新连接后检查事件订阅状态。
仅在本人明确要求时调用 wechat_send，例 {"request_id":"manual-001","text":"你好"}。每条新消息用唯一非敏感 ID，普通事件仍使用 wechat_reply。每次调用最多 12000 字符，不支持自定收件人。没有待处理轮次也可以调用。使用当前绑定最近入库私聊上下文，无历史时省略，能否送达取决于 iLink。不会换模式自动补发。
accepted_by_ilink 仅表示接口接受，请核对手机。遇到 uncertain 或 sending 先查手机，禁止更换 ID 重试。request_conflict 表示该 ID 已用于不同正文或绑定。rejected 表示上游拒绝，binding_expired 需检查绑定。发送表保留请求 ID、绑定标识、正文摘要、发送 ID、时间、状态和是否使用上下文，不保存主动发送正文。

### 切换订阅
遇到不同订阅遗留的未领取 queued 轮次时，服务将其及新订阅验证时间之前的未分组积压标记为 held，不再阻塞新输入，也不自动重放。held 保存在本机，不进入普通已完成历史，当前需人工复核和清理。processing 与 uncertain 仍受原保护。Webhook 状态可在 .local/error.log 中按 DotLink webhook 查找。

### 长文本
wechat_reply 和 wechat_send 共用每段 4000 UTF-8 字节的本地预算，优先整条发送。超过预算按自然段、换行、句末和空白分段，保护常规 HTTP(S) 链接。单个链接超预算时先缩短链接再提交。多段发送中断时核对手机，不要重发整条。该预算尚未通过 iLink 真机上限测试。
后台约每 30 秒检查一次。回调已接受默认满 300 秒仍无人领取或投递失败耗尽，轮次隔离为 held。不会自动重放，迟到领取被拒绝。过期处理中轮次标记 uncertain，后续消息继续。held 可通过 resolve --decision abandon --turn 轮次ID 结束。
trace 中 batch_s、webhook_s、dispatch_s、processing_s、send_s、total_s 依次是聚合、投递、等待领取、处理、发送、从首条入库到接口接受的秒数。领取使用实际记录的 claims.started，缺失时不倒推。部分时间戳精度为整秒，误差约一秒，缺失返回 null。
WeDot 领取真实消息后，独立线程以 1 秒间隔检查处理状态，尝试显示正在输入，每 5 秒续期，离开 processing 时尝试取消。失败不阻塞文字回复。客户端展示待真机核实。

### 图片
安装项目依赖（含 Pillow）。刷新远程 MCP 工具列表。wechat_turn_start 自动返回前两张可用预览和 images 索引；wechat_attachment_get 可按 attachment_id 读取同会话历史图片。单消息最多 9 张，图片引用加密保存 7 天，媒体解密与处理在内存中完成，预览会交给已授权的 ChatGPT。来源限定腾讯插件默认 CDN，其他域名不加载。原图上限 8 MiB、1600 万像素，支持静态 JPEG、PNG、WebP。输出为最长边 1600 像素 JPEG，透明度和原始质量不会保留。

当前轮次使用 wechat_attachment_send 时传入 turn_id 和 attempt_id，需 wechat.reply。主动发送才需要 wechat.send。使用唯一 request_id 和同会话 attachment_id（另需 wechat.read），或提供 image_base64（不含 data URI 前缀，最多 280 万字符）。不可传任意网址、文件路径或模型猜测的图片字节。上传和发信异常不得换 ID 重试。图片主动发送不关闭微信对话轮次。仅真机收到才能确认送达。
DOTLINK_MAX_ACTIVE_TURNS 默认 3，可选 1 至 5，设为 1 恢复串行。独立轮次可交错完成，单次长回复各段顺序发送。
进展由 WeDot 自主选择。wechat_progress 使用当前 turn_id、attempt_id、唯一 request_id 和 text，单轮 10 次、间隔 3 秒。不会结束轮次。只有成功的新气泡延长租约，首次领取后最长 60 分钟。
wechat_turn_start 的 active_turns 为同订阅较早未完成轮次，wechat_turn_status 以当前领取权查询前序结果。进展不等于最终结果。

### 轮次依赖与恢复
wechat_turn_defer 同时需要 wechat.read 和 wechat.reply。等待只接受同订阅更早的 1–10 个轮次。不占并发名额。恢复保留轮次 ID，以新事件重新领取。超出首次领取后 1 小时隔离，不主动重试。trace 的 generation 为保留的投递代数，bubbles 是进展尝试数。派发和处理耗时按当前领取记录计算，旧记录没有精确领取时间时为空。
回退前先停止新增等待并排空活跃、等待及发送中任务，核对 uncertain。必要时将并发配置降为 1。恢复旧版本保留新增表和去重记录，不能直接把线上库覆盖为旧快照。更新远程 MCP 工具列表后，将 [Dot 指令](dot-instructions.md) 的并发规则应用到主 Dot 与 WeDot。

## WeDot 后台通知与会话管理

后台任务由 Agent 按实际可用能力创建。DotLink 仅使用已有回复与主动通知接口。后台创建或执行失败时，按处理规则通知本人，不能保证平台提供独立执行能力。

规则保存后不自动下发。需要时让对应 Agent 手动调用 `wechat_bootstrap`，沿用原角色和订阅。详见[初始化与手动更新](dot-instructions.md)。

- wechat_session_list 使用 wechat.read，current 始终包含当前选中会话，不受分页和筛选影响。query 搜索编号与标题，archived 区分归档。
- wechat_session_switch（action=create 或 switch）和 wechat_session_update（action=rename、archive 或 restore） 需要 wechat.read 和 wechat.reply，以及有效的真实轮次、领取编号和幂等编号。新建及切换需 expected_session_id，修改会话需 session_id 和 revision。
- 领取结果的 session 表示原轮次会话，current_session_id 表示当前选中编号。切换只作用于后续输入。操作目标变化后应重新核对，不盲目重试。

## 个人待办

在微信发送 `/todo` 查看未完成事项，`/todo today` 查今天，`/todo add 买牛奶` 快速记录，`/todo done 23` 完成第 23 项。以上指令在本机处理。自然语言由 WeDot 调用 todo_* 工具处理，升级后刷新工具并按原角色调用 wechat_bootstrap。

登录 /todos 可管理事项、查询提醒记录、开关每日摘要（默认关闭）。时间按上海时区显示。截止时间与提醒时间独立，仅设置截止时间不会推送。提醒由 DotLink 在本机直接发送到本人微信。Mac 睡眠或离线期间无法准时发送，恢复后普通提醒可在 24 小时内补发，摘要仅当天有效。若发送结果未知，请先核对微信，系统不会盲目重发。

### 重复与稍后提醒

- 在待办页设置主提醒，选择每天、周一至五（不调整节假日）、每周或每月。按上海日期推进，月末缺少对应日时取该月最后一天，之后恢复原日期。每系列只显示当前一期。完成推进到下期，归档停止。未完成的周期事项通常在次日零点推进，若下期提前提醒更早则在该提醒时推进。独立截止随主提醒等量平移。
- 提前分钟用逗号分隔，例如 1440,60 代表在主提醒前一天和一小时前各发一次，主提醒照发。最多 8 个不同时间，每个 1–43200 分钟且短于最短周期。离线错过同一事项多个时间只补最近一次，过期旧期不补。
- 微信发 `/todo snooze 23 10`，从现在起 10 分钟后再提醒第 23 项，取代该时刻及之前尚未发送的提醒。更晚的提醒照常发送。延迟不可跨入下期。管理页也可操作。
- 异常中心显示积压超过两分钟的提醒，以及近 24 小时过期、发送失败和结果未知的提醒。严重异常使用已有 Mac 本地通知机制。请在待办页查看记录，结果未知时先核对微信。
- 更新 WeDot 的工具列表及处理指令。todo_query 按 action=list、get、summary 查询列表、详情及摘要。get 传 id 核对 pending_reminders。todo_add 创建，todo_update 用 action=update 修改字段或 action=snooze 配 minutes 延迟。todo_state 用 action=complete、archive、reopen 完成、归档或重开。修改前查询 id 和 revision。

### 微信文件

更新 MCP 工具并让 WeDot 重新读取处理指令。领取时 files 列出本轮文件，每条最多 9 个。wechat_attachment_get 需要 wechat.read，返回 MCP 内嵌资源（文本或二进制）。本机只持久化加密的文件引用，在线库七天清理，备份沿用原周期。微信 CDN 可能提前过期。DotLink 不打开、执行或解析 Office、PDF，实际读取能力取决于 MCP 客户端。

wechat_attachment_send 仅发给已绑定本人。回复当前消息时带 turn_id 和 attempt_id，使用 wechat.reply。独立主动发送需要 wechat.send。文件名不含路径。提供唯一 request_id，另选一种来源：

- attachment_id 转发同会话文件原件，可传当前 turn_id，需同时有读取权限。原件大小上限 8 MiB。
- filename 和 file_text 发送 UTF-8 的 .txt、.md 或 .csv，最多 12000 字符。
- filename 和 file_base64 发送实际文件，解码后最多 2 MiB。

微信接口接受不代表用户已收到。发送状态不明先在微信核对。真机验收可发一个小文件，要求返回原件，比对内容，再要求生成一份短 Markdown 文档。

### 链路诊断

登录 /diagnostics 查看微信轮询、已配置 HTTPS 源时的公网 /mcp 的无凭证探测、已授权 MCP 入站、当前订阅、最近事件投递及隔离状态。仅配置公网地址时才探测，约每分钟一次，连续失败三次进入异常中心。Mac 本机访问失败时需结合入站时间判断。探测不修改 Cloudflare 或 OAuth，不主动发送测试事件。

微信临时断网沿用轮询退避重连。Events 遇到 408、429、5xx 或网络异常，在原有重试耗尽后进入隔离。仅针对升级后产生的符合条件的新失败事件，在五分钟后、半小时内且原绑定、订阅、轮询、数据库及并发余量正常时，核对消息完整性和执行记录，最多再投递一次原事件。以同一 eventId 去重。授权过期、订阅移除、已领取、未知发送结果或历史隔离项需人工处理。


### 跨轮次附件

消息和 history 中的 attachments 包含 attachment_id、类型、消息编号、可用的名称和大小、接收及引用到期时间。原有 file_id、image_id 保持不变。仅保存加密 CDN 引用，图片和文件均不落盘。在线引用 7 天清理，微信可能更早回收原件。

- wechat_attachment_list 分页查同会话可用引用，wechat_attachment_get 传 mode=info 查元数据，不探测 CDN。
- wechat_attachment_get 按 attachment_id 获取文件原件或图片 JPEG 预览，图片传 mode=preview 读预览，mode=original 读取原件。wechat_attachment_send 仍按既有方式发送处理后的 JPEG。
- 不带 turn_id 使用当前选中会话。处理微信消息时请传当前处理轮次 turn_id 锁定该轮所属会话。限本人当前有效授权、同一微信绑定和订阅。/new 隔离原会话，切回后仍可访问有效引用。

## 故障处理

- 匿名首页应跳转至登录页，health 应返回 200 和 X-DotLink。纯文本 404 先查 Tunnel 精确路由优先级，403 查 Host 和 Origin。未授权 POST /mcp 应为 401。
- ./deploy/macos/dotlink doctor 检查数据库、轮询和最近 1440 分钟样本。样本每分钟最多一条，睡眠或离线期间有缺口。ready_minutes 需同时有微信连接和订阅，不能用在线时间代替。仅保存最近 14 天计数。
- ./deploy/macos/dotlink trace 查询最近 30 个事件。accepted 仅表示回调已接收，claimed 表示已领取，closed 需结合 reply 和 state 判断。模拟事件不触达微信。若 accepted 默认超过 120 秒，先查 Dot 后台任务及权限。
- 若已撤权、过期或更换订阅，旧轮次不会自动交给新订阅。已确认未处理的旧 queued 轮次可在本机使用 ./deploy/macos/dotlink resolve --turn 轮次ID --decision abandon 放弃，再手动重发原问题。不要重做可能产生副作用的任务。
- uncertain 不再阻止后续轮次。核对手机及外部操作后，用上述命令将 decision 设为 confirmed（确实已收到完整回复）或 abandon（放弃）。该操作不会再次发送。
