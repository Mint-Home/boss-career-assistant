---
name: boss-career-assistant
description: 当用户需要读取 BOSS 直聘收藏岗位、筛选未投递岗位、根据 JD 和真实简历生成定制简历、以精确匹配／同义词／真实简历语义证据评分、结合聊天历史优化偏好岗位池，或在 BOSS 直聘预览／自动收藏适配岗位时使用。也用于初始化简历库、求职偏好、本地求职数据，通过 PC 上的安卓环境读取手机 BOSS App 岗位并与 PC Web 合并推荐，以及在用户当次明确授权后逐岗发送定向简历 PNG、打招呼语和 PDF。
---

# BOSS 求职助手

在用户已登录的 Kimi 内置浏览器中协助处理 BOSS 直聘求职任务。插件由本技能、浏览器操作流程和本地评分脚本组成；真实简历、求职偏好、聊天元数据及输出均保存在当前工作区，不放入插件包。

看板前端复刻、数据与操作契约、宿主适配层及跨 Harness 通用提示词见 `references/dashboard-frontend-guide.md`；其他 Harness 应通过适配层接入真实数据，不得照搬专有宿主对象或伪造交互成功。

## 不可突破的边界

- 不直接访问或猜测 BOSS 直聘数据库，不编造内部 API，不导出或保存密码、Cookie、Token。
- 不绕过验证码、登录、访问限制或风控。遇到这些情况立即暂停，请用户在浏览器中接管。
- 默认只读。只有用户明确要求“自动收藏”时才执行收藏；只有用户当次明确要求“沟通并投递简历”时才可按工作流 F 逐岗发送定向 PNG、打招呼语和 PDF。不得自动交换联系方式；每日任务永不自动收藏、投递或发消息。
- 简历和语义评估只能使用用户提供的真实经历。不得虚构公司、职位、项目、学历、技能、数字、成果或语义证据。
- 聊天历史默认只保存公司、HR、关联岗位、互动类型和日期，不保存聊天正文。
- 本插件的运行工作区是仓库根目录下的 `boss-career-assistant/`；所有 `--workspace` 参数和相对命令均以该目录为基准。私人资料只写入其中的 `boss-career-data/`，不得复制进插件源目录或安装目录。

## 本地资料初始化

首次使用或资料不完整时运行：

```bash
python3 "<本技能目录>/scripts/assistant_data.py" init --workspace "<当前工作区绝对路径>"
```

脚本只创建缺失文件，不覆盖已有资料。主简历、项目素材与求职偏好分别整理到：

- `boss-career-data/resume-library/master.md`
- `boss-career-data/resume-library/projects.md`
- `boss-career-data/profile.json`

检查状态：

```bash
python3 "<本技能目录>/scripts/assistant_data.py" status --workspace "<当前工作区绝对路径>"
```

### `profile.json` 关键配置

- `target_roles`：目标岗位名称，用于标题精确匹配。
- `target_keywords`：职责、行业和产品方向关键词，参与 JD 关键词计分；未配置 `target_title_keywords` 时也沿用为标题方向兜底词。
- `target_title_keywords`：仅用于标题方向兜底计分。可将“AI”“大模型”等宽泛词留在 `target_keywords`、但不放进本列表，避免非目标 AI 岗位仅因标题含通用词就获得方向分。
- `skills`：用户真实具备、希望在 JD 中匹配的技能。
- `preferred_locations` / `acceptable_locations`：首选及可接受地点；`location_scoring.preferred=10`、`location_scoring.acceptable=10`，两类地点默认同分。
- `remote_only`、`min_salary_k`、`experience_years`：硬条件和事实信息。
- `salary_policy.non_intern_min_salary_k`：非实习岗位的投递薪资下限；按招聘薪资区间上限判断，低于该值时不推荐、不进入后续简历与沟通投递队列。标题明确为实习生的岗位豁免；薪资未知时不擅自推断。发送前还会按最新 Profile 再检查一次。
- `excluded_keywords` / `excluded_companies`：排除规则。
- `chat_history_discovery`：不同互动类型如何进入偏好画像；原始聊天不直接加分。
- `candidate_discovery.source`：默认 `profile_roles_and_boss_expected_recommendations`，由 Profile 全国搜索和 BOSS 期望岗位纯推荐共同提供候选。
- `candidate_discovery.expected_job_recommendations.enabled=true` / `keywordless=true`：读取账号内全部期望岗位的推荐列表，不填写关键词，不额外设置城市过滤。
- `candidate_discovery.preferred_job_pool_affects_scope=false`：偏好池只用于岗位审核评估，不生成独立搜索方向。
- `candidate_discovery.location_scope` / `city_filter_at_search=false`：目标岗位在全国范围搜索，不按城市拆分；城市在具体岗位页读取后仅用于加权。
- `candidate_discovery.search_offset` / `max_searches_per_run`：搜索队列的起点和单轮上限，默认从 0 开始、每轮最多 32 个发现任务。
- `candidate_discovery.shortlist_per_query=1` / `detail_limit=24`：每个发现方向先选一名，再按全局优先级补足本轮完整 JD 评估数量。
- `candidate_discovery.keyword_expansion`：默认 `false`；宽泛的 `target_keywords` 不单独生成搜索，避免“游戏”等词引入噪声。
- `snapshot_retention_days`：手机 UI 快照保留天数，默认 7，允许 1–365 的整数；每日任务末尾按此期限安全清理，当前状态、断点引用和失败／验证／登录异常证据不删除。
- `preferred_job_pool`：从“有交换”等强互动历史提取的偏好公司、原岗位、岗位族及关联岗位方向；只参与关联加权和专属简历队列。
- `recommendation_exclusions`：按真实 `job_id` 保存已移出推荐池的岗位及 `title/company/excluded_at/reason`。这是可恢复的流程终止状态，不是硬条件不合格，也不删除岗位或偏好池记录；评分保留 `eligible`，但强制 `recommended=false`。
- `scoring_weights`：加权基础分七项权重，默认岗位方向 15、技能 25、关键词 5、地点 5、职责 25、项目领域 15、经验条件 10；必须为非负数字且合计 100。
- `related_role_scoring`：偏好池关联岗位加权规则；只按岗位标题关系计分，不按公司或 HR 同名计分，默认原岗位精确 6、关联精确 4、关联同义 2、总封顶 6。
- `large_company_scoring`：大厂／意向公司偏好加权，默认 `bonus=3`、`max_bonus=3`；公司集合来自 `preferred_companies`，只有完整 JD 与语义评估完成后才生效。
- `gap_scoring`：个人资料与岗位要求缺口扣分，默认 `max_penalty=20`，分级权重为 `critical=8`、`major=4`、`minor=1`、`unconfirmed=2`；只有完整语义评估才启用。
- `auto_favorite.enabled`：持久自动收藏授权，默认 `false`；单次明确指令也可授权当次操作。
- `auto_favorite.minimum_score`：推荐及自动收藏分数线，默认 60。
- `auto_favorite.batch_limit`：单批收藏上限，默认 10。
- `outreach.enabled`：持久自动发送开关，必须始终为 `false`；当次明确发送指令不构成每日任务授权。
- `outreach.minimum_score=60`、`require_job_specific_uncontacted_evidence=true`、`send_resume_png=true`、`send_greeting=true`、`send_resume_pdf=true`：当次发送队列的最低门槛和三项内容要求；标准顺序为 PNG → 打招呼语 → PDF。
- `outreach.pdf_attachment_rotation`：BOSS 附件库满 3 份时按 `sequential_slots` 顺次轮换；`next_slot` 记录下一槽位。每次以当前页面文件名为准重新定位并核对，不能依赖历史文件名或固定坐标，也不在通用插件中保存任何用户的当前槽位。

## 每周推荐池清理

使用 `scripts/weekly_recommendation_cleanup.py` 执行周日下午的当前推荐池治理。默认 `preview` 只读预览；只有计划任务或用户明确要求执行时才使用 `apply`。

```bash
python3 "<本技能目录>/scripts/weekly_recommendation_cleanup.py" preview --workspace "<当前工作区绝对路径>"
python3 "<本技能目录>/scripts/weekly_recommendation_cleanup.py" apply --workspace "<当前工作区绝对路径>"
```

- 首次允许执行为 2026-12-13 下午；之后仅在周日下午执行。其他时间 `apply` 返回 `deferred`，不读取手机、不改变岗位。
- 清理前进入手机 BOSS“消息 → 有交换”，通过实时节点点击筛选并用筛选条颜色证据确认状态；滚动至整页无新条目。只保存公司、HR、岗位、互动类型、日期和界面证据，不保存聊天正文。
- 手机离线、登录／验证码／安全验证、筛选状态不明、空列表无明确空状态或条目字段不完整时，返回 `blocked`，不得清理。
- 交换条目按真实 `job_id` 或公司＋岗位＋HR 合并进 `chat-history.json` 和 `preferred_job_pool`，重复执行不得重复添加。当前推荐按真实 ID 或公司＋岗位＋HR 交叉核验；公司＋岗位命中但 HR／ID 有歧义时保守保留。
- 只过滤 `recommendations.json` 与 `pc-channel/recommendations-current.json`。`recommendation-archive.json`、简历文件、投递与发送证据、偏好池既有条目和 BOSS 账号状态均不得删除或修改。
- 写前备份所有目标 JSON，任一写入失败即恢复全部原字节。清理记录写入 `recommendation-cleanup-state.json`；每日评分跳过已清理旧岗，只有对应通道的 `mobile_captured_at`／`pc_captured_at` 晚于 `clearedAt` 才允许重新进入。
- 最新结果写入 `weekly-recommendation-cleanup-report.json` 并同步主看板 `weeklyCleanup`；`preview` 和 `deferred` 不得宣称已清理。

## 推荐岗位池快速状态检索

需要查看推荐、沟通、发送、简历或推进状态时，优先使用 `scripts/job_pool.py`，不要反复读取完整 JD 或多份大型 JSON。工具只访问本地文件，不访问 BOSS、不创建会话、不发送内容；原始 JSON 仍是唯一事实源。

```bash
# 当前岗位池、60 分过线推荐、沟通状态和推进阶段汇总
python3 "<本技能目录>/scripts/job_pool.py" summary --workspace "<当前工作区绝对路径>"

# 真实 job_id 或稳定本地编号精确查询；包含双通道分明细和简历路径
python3 "<本技能目录>/scripts/job_pool.py" get --workspace "<当前工作区绝对路径>" --ref "J000001"

# 组合筛选：当前池、60 分以上、已推荐、资格与语义完整、未移出、沟通就绪
python3 "<本技能目录>/scripts/job_pool.py" list --workspace "<当前工作区绝对路径>" --min-score 60 --recommended --eligible --semantic complete --no-excluded --outreach ready --format table

# 检索历史档案，或按岗位、公司、HR、地点、真实 ID、本地编号模糊查询
python3 "<本技能目录>/scripts/job_pool.py" list --workspace "<当前工作区绝对路径>" --scope archive --query "关卡策划"

# 仅在需要强制重建时使用
python3 "<本技能目录>/scripts/job_pool.py" rebuild --workspace "<当前工作区绝对路径>"
```

- 派生索引保存在 `boss-career-data/job-pool-index.sqlite3`，只保存身份、评分摘要、来源、状态、定位器和输出路径，不复制完整 JD、聊天正文、账号凭证或语义长文本。
- 每次查询自动比较事实源的大小与纳秒级修改时间；无变化时直接查询 SQLite 索引，有变化时在一个事务中重建。读取期间事实源发生变化则本次失败，不能返回拼接的不一致快照。
- `current_pool` 表示仍在当前通道推荐快照，`in_archive` 表示保留在历史档案；旧岗不因新一轮缺席而删除。`queue_status` 保留建队原值，`outreach_status` 再按真实 PNG／文案送达、PDF 请求提交和岗位级沟通证据纠正过期队列状态。
- 新流程的 `already_sent` 必须同时有 `pngSent=true`、`greetingSent=true` 和 `pdfSent=true`；仅 PNG 为 `partial_png`，仅文案为 `partial_greeting`，仅缺 PDF 为 `partial_pdf`。`pdfSent=true` 可以表示 PDF 请求已提交，须另看 `pdfRequestPendingConfirmation` 判断对方是否仍需确认；`contacted` 不能单独证明已投递。
- `list` 默认只查当前池，可用 `--scope all|archive` 切换；支持 `--channel`、`--company`、`--stage`、`--chat`、`--outreach`、`--queue`、`--resume`、分数区间、排序和分页。单页上限 500，禁止使用数组下标猜测岗位身份。
- 索引可安全删除并重建，但不得用它覆盖 `jobs.json`、推荐档案、语义评估、聊天状态或发送证据。状态写操作仍由原有工作流完成。

## 双来源岗位发现：全国搜索＋期望岗位纯推荐

`chat-history.json` 是数组，每项字段为 `company`、`hr_name`、`job_id`、`job_title`、`interaction_type`、`updated_at`。互动类型只使用页面实际出现的“仅沟通”或“有交换”。

标准发现规则：

1. **目标岗位**：只按 `target_roles` 的排列顺序生成全国关键词搜索词，规范化去重；偏好池原岗位和关联岗位不得追加为搜索词。
2. **期望岗位纯推荐**：读取 BOSS 账号中当前全部“期望岗位”，逐个进入对应推荐列表，不填写关键词，不额外设置城市过滤；期望岗位名称和数量以账号页面为准，不在本地猜测。
3. **全国搜索**：每个目标岗位方向只搜索一次，不按首选城市或可接受城市拆分，不用页面当前城市过滤结果。
4. **城市评分**：进入具体岗位页读取真实工作地点，再按 `preferred_locations=10`、`acceptable_locations=10`、其他地点 0 加权；JD 明确的多城市岗位按实际可选城市计算。
5. **搜索队列**：目标岗位搜索和期望岗位纯推荐共同生成 `searchQueue`。纯推荐项的 `query=null`、`keywordless=true`。`searches` 是本轮批次，`nextSearchOffset` 用于下一轮；到队尾后归 0。
6. **有交换**：将公司及关联岗位归入 `preferred_job_pool`，提取岗位族和关联岗位方向，优先级为 `high`；这些方向只用于审核加权与专属简历队列，不改变发现范围。
7. **仅沟通**：保留为低优先级画像线索，默认不进入偏好岗位池、不生成关联加权方向。
8. **关键词边界**：`target_keywords` 用于评分和结果解释，默认不作为独立宽词搜索。意向公司可用于公司偏好加权，但不替代岗位与简历匹配。
9. 原始公司或 HR 聊天历史不直接增加岗位分；推荐结果中的 `discovery_signals` 仅解释画像来源。只有偏好池的原岗位或 `related_roles` 与候选岗位标题匹配时，才产生 `related_role_bonus` 和 `preference_evidence`。
10. 每次更新 Profile 或历史后运行以下命令生成标准搜索计划：

```bash
python3 "<本技能目录>/scripts/assistant_data.py" discovery --workspace "<当前工作区绝对路径>"
```

输出的 `discovery-plan.json` 必须满足 `candidateSource=profile_roles_and_boss_expected_recommendations`、`preferredPoolInfluencesDiscovery=false`、`expectedJobRecommendationEnabled=true`，并包含 `standardWorkflow`、非空 `searches` 及完整 `searchQueue`。

列表初筛使用统一脚本，不沿用临时运行目录中的旧规则：

```bash
python3 "<本技能目录>/scripts/assistant_data.py" shortlist --workspace "<当前工作区绝对路径>" --input "<列表岗位 JSON>" --output "<初筛结果 JSON>"
```

初筛只保留经验年限惩罚（10 年以上 −12、5–10 年 −8、3–5 年 −3）和入门岗位加权；**不得因标题包含“资深、高级、专家、负责人、主美、主任”等字样扣分**。销售、客服、主播等明显偏题标题仍排除；`excluded_companies` 在初筛与最终评分两处都生效，命中岗位保留在 `listings` 中并记录 `shortlist_exclusion_reasons`，但不得占用详情读取与语义评估名额。每个来源先选 `shortlist_per_query` 名，再按全局优先级补足 `detail_limit`。

## BOSS 直聘浏览器访问规范

使用 `InAppBrowser` 和内置浏览器技能完成页面操作。

1. 查找已打开的 BOSS 直聘标签页；没有则打开 `https://www.zhipin.com/`。
2. 若未登录，请用户在内置浏览器中自行登录，再确认页面已恢复可访问状态。
3. 先通过 `snapshot` / `read_page` 确认页面真实结构，再读取收藏、岗位详情、搜索或聊天页面。
4. 如要使用页面内部 JSON 请求，必须先通过实际网络捕获和页面内验证确认 URL、参数及响应结构。未经验证不得写入脚本。
5. 内部请求不可用时退回 DOM/UI 操作。页面操作串行执行；点击收藏后必须重新读取按钮或列表状态进行核验。
6. 批量读取优先在一次页面内脚本中完成，并限制并发、设置不超过 8 秒的单请求超时，只返回必要字段。不要为 N 个岗位生成 N 轮逐页读取流程。
7. 页面结构、可见状态或接口不确定时，停止写操作并报告，不猜测点击位置。

### 期望岗位无关键词推荐读取

1. 在已登录的 BOSS 页面进入“期望岗位／职位推荐”区域，先读取当前账号实际配置的期望岗位列表；不得根据 `target_roles` 反推或伪造账号期望岗位。
2. 逐个切换期望岗位，确认当前选中项后读取纯推荐岗位列表。不得向搜索框填入关键词，不得额外切换城市，也不得把偏好池岗位当作筛选条件。
3. 为结果保留 `source=boss_expected_job_recommendations`、实际期望岗位名称和 `query=null`，再与全国关键词搜索结果按 `job_id` 合并去重。
4. 页面没有期望岗位、需要重新登录或结构无法确认时，记录该来源失败并继续保留全国搜索结果；不得编造纯推荐结果。

### 已验证的只读 DOM 提取器

本技能附带 `scripts/boss_dom.js`，选择器已在 2026-11-22 的真实登录页面验证。用 `InAppBrowser evaluate` 注入前，只修改脚本中的 `mode`，不要把它当作写操作脚本。

- `favorites`：在个人中心“感兴趣”的职位收藏页提取当前页岗位。收藏页地址为 `https://www.zhipin.com/web/geek/recommend?tab=4&sub=1&page=1&tag=4`，翻页时修改 `page` 并重新读取。
- `detail`：在岗位详情页提取完整 JD、公司、HR、地点、薪资、经验和学历。JD 默认截断到 16000 字符，返回 `truncated` 时必须继续处理完整内容。
- `chat`：在聊天列表提取当前筛选下的公司、HR、职位头衔和日期，不提取最后一条消息或聊天正文。先分别选择“仅沟通”和“有交换”，再各执行一次。
- `chatDetail`：打开某个会话后，从顶部信息区提取公司、HR 和关联岗位标题，不读取消息区。

“仅沟通”的已验证选择器为 `.label-list li:nth-child(4) .label-name`；“有交换”先点击 `.label-name.more`，再点击 `.more-label li:nth-child(1) span`。选择后必须确认筛选标签和列表已更新。

收藏或详情页的“立即沟通／继续沟通”只能作为状态证据，不能单独证明是否已投递，因此提取器将 `applied` 保留为 `null`。该脚本目前只读，自动收藏仍需单独做真实写操作验证。

### 手机 App 通道

手机通道与 PC Web 使用相同的 Profile 全国搜索、账号期望岗位纯推荐、初筛和语义评分规则；偏好池仍不扩展搜索范围，手机来源本身不加分。手机端不调用或猜测 BOSS 内部接口，只通过 PC 上已登录的安卓环境读取真实 App 界面。

1. 用户自行准备安卓模拟器或已连接设备、启用 ADB，并在 BOSS App 中登录。插件不安装模拟器、不读取或保存密码、Cookie、Token。
2. 运行 `boss_mobile.py status --workspace "<当前工作区>"` 检测连接。`adb_not_found`、`waiting_for_device` 或 `device_selection_required` 均表示尚未可采集，不得伪造手机岗位。
3. 运行 `boss_mobile.py plan --workspace "<当前工作区>"` 生成手机发现计划。计划复用标准 `searchQueue`，包括 `target_roles` 和全部期望岗位纯推荐；不得为手机通道另加偏好池关键词或城市过滤。
4. 运行 `mobile_run_state.py start --workspace "<当前工作区>"` 建立本轮分来源台账；中断后续跑使用 `start --resume`，不得重置已完成来源。台账覆盖推荐职位、每个关键词和期望岗位聚合项；实际读取期望岗位后，再用 `expected:<真实期望岗位>` 建立子来源。
5. 用户先手动进入 BOSS App 的相关页面。运行 `boss_mobile.py capture --workspace "<当前工作区>" --label "<页面用途>"` 保存当前 UI 无障碍快照，再根据真实节点和页面结构串行操作；未实际验证前不得写死列表选择器、坐标或详情字段映射。
6. 中文关键词使用插件自带的 `mobile_keyword_bridge.py copy --workspace "<当前工作区>" --query "<Profile 关键词>"`。脚本通过仅绑定回环地址的临时页面、ADB reverse 和系统浏览器复制文本，不安装新应用或输入法、不修改默认输入法，也不依赖 `adb shell input text` 的 Unicode 能力。输入框与清除按钮坐标从实时无障碍节点解析。

   成功结果必须同时满足 `verified=true`、`readBack=query`、`searchSubmitted=false`。只有逐字回读一致后才可单独点击 `tv_search` 提交；点击后还要确认结果页对应当前关键词。出现 `keyword_readback_mismatch`、清除失败、页面未加载或节点不明时，不得提交搜索或入库该方向，并将来源记为 `blocked`。不得把上一次成功的复制当作本次成功。

   用户要求“全部可见条目展开”或“每个来源刷新多次”时，使用正式采集器 `mobile_full_discovery.py`，不得套用 `shortlist_per_query=1` 的初筛上限。先用实时快照确认账号全部期望岗位标签，再运行：

   ```bash
   python3 "<本技能目录>/scripts/mobile_full_discovery.py" --workspace "<当前工作区>" --all --rounds 3 --expected-tab "<实际期望岗位1>" --expected-tab "<实际期望岗位2>"
   ```

   关键词每次从最新 Profile 的 `searchQueue` 生成；期望岗位标签只来自 App 实际确认结果，不从 `target_roles` 猜测。`--source` 可续跑指定来源，`--fresh` 只允许在明确开始全新批次时使用。失败或未完成的轮次重跑会替换该轮记录，已完成轮次跳过，不得重复累计曝光。需要尽量扩大覆盖时改用 `--until-repeat --max-rounds 12`：只有本轮全部可见条目的真实岗位 ID 都已在此前轮次出现，才停止该来源；零星重复但仍有新岗位时继续刷新。达到安全上限仍未整页重复时标记 `blocked` 和部分完成，不得伪报覆盖完成。

   采集器逐个打开当前列表所有可见条目（包括底部只露出标题的条目），展开 `tv_description` 末尾的“查看更多”，必要时先上滑再点击并回读；仍含“查看更多”或 JD 过短时记为失败，不得导入。描述框只在屏幕底部露出一小条时，必须按详情 `rv_list` 坐标向上滚动，不能用描述框坐标推算出反向滑动；滚动后已完整则立即停止，不多点。公司字段不在首屏且列表公司也不可见时，继续向下读取 JD 下方公司信息；只能取得列表公司名时原样保留并标记 `company_name_complete=false` 与证据，不补写全名。分享链接必须回读为真实 `weijd-job/<job_id>`，不得伪造身份。

   Windows 下 ADB 输出按 UTF-8 字节解码，异常字节替换保留，禁止由系统 GBK 代码页中断采集；本地证据目录只使用 ASCII 与来源哈希，中文语义保存在 JSON 内。搜索结果的岗位列表节点是 `recyclerView_list`，不是筛选栏 `recyclerview_filter_new`；已在搜索结果页时点击顶部 `constraintLayout_search_input` 换词，不再寻找推荐页右上角图标。读取期望岗位前必须确认推荐页的 `scroll_view`，若仍在搜索列表则先返回，不得把搜索列表当作推荐页。固定轮次模式下，全部轮次完成的来源直接返回既有计数；自适应模式下，只有已确认整页重复且所有轮次完整的来源才可跳过，否则从断点继续。

7. 每完成或阻塞一个来源，运行 `mobile_run_state.py update` 记录状态、真实计数、错误或证据。状态只用 `pending`、`in_progress`、`completed`、`blocked`、`skipped`、`failed`；`skipped` 必须填写原因。`visibleCount` 是列表可见条目数，`expandedCount` 是实际打开详情数，`importedCount` 是真实身份岗位导入数，三者不得混用。期望岗位子来源全部结束后才能完成 `expected_jobs` 聚合项。
8. 快照出现登录、验证码、安全验证、账号异常或访问限制时，立即暂停并由用户接管。不得通过降频、改设备或其他方式绕过。单一关键词输入失败不阻塞独立的纯推荐来源，但必须保留该方向的失败状态。
9. 发现、列表与详情默认只读；不自动沟通、投递、交换联系方式或收藏。只有工作流 F 的当次明确授权可以触达发送操作。列表摘要不能冒充完整 JD，城市仍在具体岗位详情中读取后加权。
10. 将真实提取结果整理为 JSON 后运行 `boss_mobile.py import --workspace "<当前工作区>" --input "<手机岗位 JSON>"`。每条必须有真实 `job_id` 或有效岗位 URL；没有身份的岗位拒绝导入，不得用数组下标或公司＋标题伪造 ID。导入会按岗位 ID 更新当前台账的去重导入数，重复导入不重复计数。
11. 导入结果写入统一 `jobs.json`，字段 `channel=mobile_app`，并保留 `channels`、`sources`、`queries`、`expected_job`。同一岗位在两端出现时按真实 `job_id` 合并，保留双来源且只评分一次；随后继续标准 `shortlist`、完整 JD 语义评估和 `score`。
12. 导入结果与 `boss_mobile.py status` 均返回本轮 `runStatus`／`activeRun`。只有全部来源为 `completed` 或有原因的 `skipped` 时，整体才是 `completed`；已有部分成果但仍有未完成、阻塞或失败来源时为 `partial`。回复必须报告各来源状态和未执行原因，不得把“部分岗位已评分”写成“全流程完成”。
13. 手机原始 UI 快照、关键词临时页、运行台账与导入数据只保存在 `boss-career-data/mobile-channel/` 和统一岗位数据文件，不进入插件包。看板可展示连接状态和来源，不得把“待连接”或“已导入”说成已完成实时同步。

### 岗位标准字段

将提取结果写入 `boss-career-data/jobs.json`：

- `job_id`：真实岗位 ID；无法取得时使用规范化 URL，不用数组下标代替。
- `job_number`：由 `scripts/job_registry.py` 分配的稳定本地编号，格式为 `J000001`。编号仅用于本地精准引用和证据目录，不参与 BOSS 搜索、匹配或评分；真实 `job_id` 始终是身份主键。同一岗位换排序、跨通道或暂时缺席均不改变编号，不用数组下标或排名充当编号。可用 `python3 "<本技能目录>/scripts/job_registry.py" sync --workspace "<当前工作区>"` 迁移存量岗位，用 `resolve --ref "<job_id或J编号>"` 解析。
- `title`、`company`、`hr_name`
- `description`：完整 JD，而非列表摘要或改写文本。
- `location`、`salary`、`experience`、`education`
- `url`
- `collected`、`applied`：布尔值；无法确认时使用 `null`，不得猜成 `false`。
- `status_evidence`：支持投递状态判断的页面文字或位置。

## 可解释评分：精确匹配＋同义词＋语义证据

### 1. 硬条件过滤

先执行排除关键词、排除公司、远程和最低薪资过滤。聊天历史不参与过滤或加分。

### 2. 精确与同义词规则层

- 岗位方向：标题精确命中目标方向 20；同义命中 16；只命中标题关键词 10，标题关键词同义命中 8。
- JD 技能词汇：每个精确技能 4 分、同义技能 3 分，封顶 20。
- 关键词：每个精确关键词 1.5 分、同义关键词 1 分，封顶 10。
- 地点：首选城市 10，可接受城市 10，其他 0；两类城市权重可通过 `location_scoring` 调整。

`rule_score = 岗位方向 + JD 技能词汇 + 关键词 + 地点`，满分 60。同义词只扩展识别，不证明用户拥有相关技能。

### 3. 真实简历语义评估层

Agent 必须逐岗阅读完整 JD、`master.md` 和 `projects.md`，将评估写入 `boss-career-data/semantic-analysis.json`，以真实 `job_id` 为键：

```json
{
  "真实 job_id": {
    "status": "complete",
    "skill_evidence": 0,
    "responsibilities": 0,
    "domain": 0,
    "experience": 0,
    "summary": "适配结论",
    "evidence": ["可回溯的真实项目或经历证据"],
    "gaps": ["未证实技能、硬条件或经历缺口"],
    "gap_assessments": [{
      "gap": "与 gaps 对应的具体缺口",
      "requirement": "JD 中实际要求或明确加分项",
      "severity": "critical｜major｜minor｜unconfirmed",
      "rationale": "个人资料证据为何未覆盖该要求"
    }],
    "resume_sources": ["master.md", "projects.md"]
  }
}
```

分值范围：技能证据 `skill_evidence` 0–20，职责适配 `responsibilities` 0–20，项目领域 `domain` 0–10，经验与条件 `experience` 0–10。评分必须有证据并写明缺口；不得为了越过分数线而抬分。

`semantic_score = 技能证据 + 职责适配 + 项目领域 + 经验条件`，满分 60。没有完整语义评估的岗位 `semantic_status=missing`，不得自动收藏。

缺口扣分只针对 JD 要求与个人 Profile／真实简历之间的已记录差异，不从 JD 词汇反向推断用户不具备某项能力。优先使用 `gap_assessments` 的逐条审核：`critical`（明确资格冲突）默认 8 分，`major`（核心能力／职责缺口）4 分，`minor`（一般匹配缺口）1 分，`unconfirmed`（待确认条件）2 分；默认合计封顶 20，由 `profile.gap_scoring` 配置。相同缺口去重，只有 `semantic_status=complete` 才扣分，缺少完整语义评估仍直接不推荐。

旧数据没有 `gap_assessments` 时，脚本只对已有 `gaps` 做可解释迁移：明确“不匹配／不符合／明确限定”等归入 `critical`；出勤、到岗、待确认条件归入 `unconfirmed`；核心能力、职责、技能或经验缺口归入 `major`；其余归入 `minor`。迁移结果和每项实际扣分写入 `gap_penalty_details`，不得隐藏扣分原因或用手工分数绕过统一权重。

### 4. 加权基础分、缺口扣分、审核偏好加权与新版总分

技能项在 JD 词汇技能分与简历语义技能证据之间取较高值。七个原始组件不直接等值相加，而是通过 `profile.scoring_weights` 转为满分 100 的加权基础分：

```text
默认基础分权重（合计必须为 100）：
岗位方向 15 + 技能 25 + 关键词 5 + 地点 5
+ 职责适配 25 + 项目领域 15 + 经验条件 10

单项加权分 = 原始组件分 × 目标权重 ÷ 原始组件满分
加权基础分 = 七项加权分之和
```

原始组件满分依次为岗位方向 20、技能 20、关键词 10、地点 10、职责适配 20、项目领域 10、经验条件 10。权重必须是非负有限数字，七项合计必须为 100；非法配置直接拒绝评分，避免推荐线失去可比性。

偏好池只对候选岗位标题追加关联加权：原岗位精确命中 `source_job_exact=6`；关联岗位精确命中 `related_role_exact=4`；同义命中 `related_role_synonym=2`；合计封顶 `max_bonus=6`。同一偏好池条目中的原岗位精确命中优先，不与关联岗位重复计分。公司或 HR 同名、`related_keywords` 本身均不产生这项加分。

大厂／意向公司是独立审核偏好项：候选公司命中 `preferred_companies` 或其常用简称时，默认 `large_company_bonus=3`，合计封顶 `max_bonus=3`。该项只在 `semantic_status=complete` 后计算，不进入列表初筛，不增加简历技能、职责或领域证据分，也不代表公司规模已经过外部核验。

```text
新版总分 = 加权基础分 + 关联岗位加权 + 大厂／意向公司加权 - 缺口扣分

总分不再封顶 100；各组成项仍保留自身范围与加权上限，推荐线按扣分后的 `score` 和 `minimum_score` 判断。
```

默认按新版总分的 60 分线推荐；硬条件排除或缺少语义评估时不得推荐。`rule_score`、`semantic_score` 和 `score_components` 保留原始诊断值，实际基础分的七项计分写入 `weighted_score_components`，当前权重写入 `scoring_weights`。结果同时保留 `base_score`、`score_before_gap_penalty`、`gap_penalty`、`gap_penalty_details`、`related_role_bonus`、`large_company_bonus`、`score`、`preference_evidence` 和 `large_company_evidence`。`history_bonus` 固定为 0，仅为旧结果结构兼容；`history_evidence` 固定为空。运行：

```bash
python3 "<本技能目录>/scripts/assistant_data.py" score --workspace "<当前工作区绝对路径>"
```

可用 `--input` 和 `--output` 指定本次岗位及推荐结果文件。

## 工作流 A：收藏岗位生成定制简历

1. 确认主简历和项目素材存在。
2. 打开收藏列表，读取分页并去重，保存岗位标准字段。
3. 按页面实际投递／沟通标记和本地记录分为“未投递”“已投递”“状态未知”。只把明确未投递岗位纳入默认生成队列；状态未知项单独确认。
4. 读取完整 JD，提取职责、必需技能、加分项和硬条件，完成语义评估与评分。
5. 选择与岗位最相关的真实证据，生成定制简历；不得为了匹配 JD 添加不存在的经历。
6. 默认每岗输出同名 HTML、DOCX、PDF、PNG 和匹配摘要；HTML 是设计源，DOCX 是可编辑交付，PDF 是单页版式验收基准，PNG 从实际 PDF 页面渲染。DOCX 使用 `kimi-word` 技能校验，PDF 使用 `kimi-pdf` 技能检查并逐页视觉验收。摘要包含匹配点、缺口、修改说明及原始岗位链接。
7. 保存到对应通道目录并更新处理记录。生成简历不等于已投递。

## 工作流 B：推荐并自动收藏适配岗位

1. 读取并校验 `profile.json`、主简历和项目素材；更新聊天元数据及偏好岗位池，不读取或保存正文。
2. 运行 `discovery`，严格按本轮 `searches` 执行两类发现：`target_roles` 全国关键词搜索，以及 BOSS 账号全部期望岗位的无关键词纯推荐。不得把偏好池追加为搜索方向，不得额外设置城市过滤。
3. 合并搜索结果并按 `job_id` 去重，运行 `shortlist`；只按经验年限调整，不使用标题资历词扣分。本轮完成后用 `nextSearchOffset` 续跑，队列耗尽或达到用户指定的停止条件后结束。
4. 对初筛岗位进入具体岗位页读取真实城市、完整 JD 和真实状态，再让城市参与地点加权。
5. 为每个候选完成真实简历语义评估，再按 `scoring_weights` 计算加权基础分，随后计算个人资料与岗位要求缺口扣分、偏好池关联岗位加权和大厂／意向公司偏好加权。
6. 预览时分别展示规则原始分、语义原始分、七项加权构成、加权基础分、缺口扣分及逐项原因、关联岗位加权、大厂／意向公司加权、新版总分、精确／同义词证据、语义证据、缺口和排除原因。
7. `score` 自动把本轮结果同步到 `recommendation-archive.json`。档案按真实 `job_id` 追加或更新，本轮未出现的旧岗位不得删除；同一岗位的 PC 与手机通道分别保留分数、来源、推荐时间和输出路径。
8. 只有用户明确要求自动收藏时，才筛选 `eligible=true`、`recommended=true`、未收藏且明确未投递的岗位，并遵守单批上限。
9. 收藏前再次确认页面岗位身份，收藏后核验状态并记录成功、已收藏或失败。重复运行不得重复收藏。
10. 遇到登录、验证码、访问限制、岗位身份不明、投递状态未知或页面状态无法确认时，中止当批写操作。

## 工作流 C：偏好池未制作简历岗位的专属简历

先扫描偏好池和已有输出：

```bash
python3 "<本技能目录>/scripts/assistant_data.py" resume-queue --workspace "<当前工作区绝对路径>"
```

`preferred-resume-queue.json` 将岗位分为 `already_generated`、`needs_resume_library`、`needs_job_detail` 和 `ready`。缺完整 JD 时不得凭岗位名称或 Profile 编造 JD 和定制内容。

对 `ready` 岗位读取完整 JD 和真实简历，完成语义评估后按中性固定模板生成。简历作品入口由 `scripts/resume_routing.py` 的 `choose_portfolio` 判断，并只从本地 `profile.json portfolio_links` 或兼容的 `portfolio_routing` 读取：技术类岗位（包括游戏公司）、游戏公司非技术岗、非游戏公司设计类岗位分别使用对应配置。HTML、DOCX、PDF、PNG 与匹配摘要中的可见地址和真实跳转必须一致。打招呼语单独使用 `choose_greeting_portfolio`。技术岗位只按标题识别，游戏公司只按公司身份／行业证据识别；可通过 `profile.portfolio_routing` 补充标题关键词与公司别名。缺少有效地址时停止生成，不回退到任何他人网址。

## 工作流 D：双通道定向简历、持久档案与五阶段

用户说“为推荐岗位生成简历”时，默认同时处理 PC Web 和手机 App 当前推荐池，不要求用户分两次下指令。个人适配器为 `boss-career-data/generate_resumes.py`：

```bash
# 默认双通道；已存在六种文件时跳过
python "boss-career-data/generate_resumes.py"

# 每日任务：只处理过线且档案为“未推进”的岗位，等待视觉复核后再推进阶段
python "boss-career-data/generate_resumes.py" --only-unstarted --defer-stage-refresh

# 明确只重制一个通道
python "boss-career-data/generate_resumes.py" --channel mobile_app --force
```

- PC 输出：`boss-career-data/outputs/pc_web/<公司>-<岗位>--<真实job_id>/`；手机输出：`boss-career-data/outputs/mobile_app/<公司>-<岗位>--<真实job_id>/`。
- 每岗固定输出 `<candidate.resume_file_stem>_<岗位名称>.html`、`.docx`、`.pdf`、`.png`，以及 `匹配摘要.md`、`打招呼语.txt` 六种文件。非法文件名字符替换为 `-`；目录保留完整真实 `job_id`，避免同名岗位覆盖。
- 每个岗位在方案校验、目录创建和文件写入之前，必须重新读取最新 Profile 并检查 `recommendation_exclusions`。排除项计入单独 `excluded` 统计，不算失败，不覆盖 manifest 中该岗已有生成记录；即使旧输入仍标记 `recommended=true` 也不得生成。
- 看板“移出推荐”调用 `exclude_recommendation`，同时让 `daily-resume-queue.json`、`preferred-resume-queue.json` 与 `outreach-queue.json` 中该岗的待执行项失效。保留推荐档案、已有六文件、manifest、沟通和发送证据，不回滚已完成动作。“恢复推荐”调用 `restore_recommendation`；恢复只还回后续评估资格，不伪造 ready，等待下一次真实建队。
- 生成前先由 Agent 阅读完整 JD、语义评估、`master.md`、`projects.md`；游戏公司还必须阅读 `gaming-experience.md`，再写入 `boss-career-data/resume-content-plans.json`。方案以 `(channel, job_id)` 为键，绑定 JD 指纹，包含动态第四分区及真实项目证据；缺方案或 JD 已变化的岗位必须跳过，不得回退为通用简历。新方案使用 `plan_version=3`：第二板块固定 5 个主项目＋2 个“其他项目”，主项目不得与其他项目重复。前两个主项目各 1–3 条要点，后三个各 1–2 条，合计最多 10 条，推荐按 2／2／1／1／1 控制详略；其他项目记录 `name/meta/description/evidence`，每项简述最多 100 字。旧版 `plan_version<=2` 的四项目、每项三要点方案保持兼容。
- 第二板块项目选择由 `resume_routing.project_selection_strategy` 判定。JD 或标题明确面向影视、电影、编导、编剧、导演、摄影、动画、Caption 等影视背景时，可从 `projects.md` 选配 1–2 个真实影视项目并标记 `project_kind=film`；项目优先顺序只从本地 `project_preferences.film_projects` 读取。其余位置保留与 JD 相关的互动、视觉或规则证据；不强制影视化全部主项目，非影视岗位不得误用该标记。主项目与其他项目合计最多两个影视标记。
- 第四分区是第二分区“项目开发经历”的补充，不得换标签复述相同项目 bullet、开发过程或成果。新增或重新定向的方案必须设置 `plan_version=2`，并在 `section4.differentiation` 说明差异化；校验器会按 `resume_routing.section4_strategy` 判定结果检查模式、真实来源和重复 bullet。旧版方案保持兼容，不因此伪称已完成新策略整改。
- 第四分区默认优先级：①游戏公司使用 `games`，按岗位品类选择 `gaming-experience.md` 中可核验的游玩经历并标注真实平台，不把玩家经历写成开发经历；②AI 技能要求岗位使用 `ai`，聚焦真实 AI 工具链、输入输出、人工判断和验证流程，可引用同一项目来源但不得重复项目 bullet；③游戏公司且要求 AI 技能时使用 `combined`，AI 工作流优先，再补相关游玩经历；④其他岗位使用 `advantages`，从 JD 与自身证据的交集提炼差异化优势，明确的英语、协作、教学或影视加分项可用 `bonus`。不得为填满三条而虚构经历。
- 打招呼语统一以“您好”直接开始，不说“很感兴趣”或“拥有”，不称呼 HR 姓名，按“候选人背景 → JD 明确涉及且本人真实具备的工具、软技能或加分项 → 作品链接”组织。背景与各类证据只从本地 `candidate.greeting` 读取；`film_background` 仅在 JD 明确涉及影视能力时加入。作品路由独立使用 `choose_greeting_portfolio`，不强制复述项目名称，不扩大事实；缺少背景配置时停止生成，不使用他人经历。默认只保存到本地，仅工作流 F 的当次明确授权可发送。
- 唯一模板为 `assets/resume-template.html`，静态校验器为 `scripts/build_resume_design.py`，方案校验器为 `scripts/resume_content_plan.py`。所有简历保持“教育背景—项目开发经历—实习 × 活动经历—动态第四分区—技能栈”五段式单页 A4 结构，不更换模板，不在姓名下新增岗位意向。
- 内容只能来自完整 JD、语义评估与真实简历库；项目描述必须围绕 JD 重新组织岗位会用到的方法、工具与交付，不得只更换项目顺序或标签，不得编造事实、数字或成果。HTML 静态通过和 DOCX 结构通过不等于视觉版式 QA 已通过。

档案命令：

```bash
python3 "<本技能目录>/scripts/recommendation_archive.py" sync --workspace "<当前工作区>" --channel mobile_app
python3 "<本技能目录>/scripts/recommendation_archive.py" sync --workspace "<当前工作区>" --channel pc_web
python3 "<本技能目录>/scripts/recommendation_archive.py" refresh-stages --workspace "<当前工作区>"
python3 "<本技能目录>/scripts/recommendation_archive.py" set-stage --workspace "<当前工作区>" --job-id "<真实ID>" --stage "待回复" --evidence "<明确证据或用户备注>"
```

推进阶段严格限定为：`未推进`、`已制作简历`、`已投递简历`、`待回复`、`已回复`。

- 对应通道 DOCX 实际存在，自动标为“已制作简历”；BOSS 已投递列表明确 `applied=true`，或 `outreach-results.json` 对同一 `job_id` 记录真实 `pngSent=true`，标为“已投递简历”。只有打招呼语、只有本地 PNG 或仅创建会话均不算已投递。
- 其余默认“未推进”。不得根据“立即沟通／继续沟通”、仅沟通、有交换或公司聊天历史推断待回复或已回复。
- “待回复／已回复”只能由明确证据或用户手动设置，必须保存证据与更新时间；后续自动刷新不得降级这两个手动阶段。
- 同一真实岗位跨通道出现时合并档案，但不得丢失任一通道的最近分数、最高分、推荐次数和简历输出。旧推荐只保留，不因新一轮快照而清空。

## 工作流 E：每日双通道发现、账号同步与本地产出

每日任务固定顺序为：PC Web 与手机 App 岗位发现 → PC 已投递／感兴趣只读同步 → 新岗完整 JD 语义评估与分通道评分 → `daily_pipeline.py resume-queue` → 为队列逐岗写入并校验 `resume-content-plans.json` → 双通道六文件生成 → 新 PNG 视觉复核 → `refresh-stages` → 手机快照安全清理 → 刷新同一看板并写 `daily-run-report.json`。

```bash
# 每日任务末尾执行；不带 --apply 时只预览，不删除
python3 "<本技能目录>/scripts/daily_pipeline.py" cleanup-snapshots --workspace "<当前工作区绝对路径>" --apply
```

- 快照清理读取最新 `profile.json snapshot_retention_days`，仅删除超过期限且未被当前通道状态、运行状态或断点引用的普通快照；名称带失败、验证、登录或异常标记的证据继续保留。不得清理岗位库、断点、运行报告、语义评估或简历产物。清理报告写入 `snapshot-cleanup-report.json`，每日汇报保留天数、删除数量、释放字节数和保护数量；清理失败不得伪报成功，也不得影响既有岗位与简历数据。
- 旧岗按真实 `job_id` 保留，本轮未出现不删除；新岗追加到推荐档案并参与重新排名。手机“推荐职位”和全部期望岗位纯推荐均要刷新，关键词读取最新 `profile.json target_roles`，不得使用脚本内过期副本。
- PC 或手机未登录、设备断开、出现验证码或访问限制时，该通道标记 `needs_login`／`waiting_for_device`／`error`，保留旧数据并继续可执行的本地步骤；不得把旧数据描述为本轮采集成功。
- 每日简历队列只含未移出推荐池、`recommended=true`、`eligible=true`、`semantic_status=complete` 且档案阶段为“未推进”的岗位。Profile 排除状态优先于旧推荐文件；已制作、已投递、待回复、已回复均排除，不重复生成。偏好简历队列与沟通队列也必须独立检查同一排除状态，不能仅依赖看板隐藏或评分结果。
- 新生成的 PNG 必须逐岗视觉检查。版式失败的输出移入 `Temp/boss-career-assistant/`，从本次有效清单剔除，且不得推进该岗阶段；视觉通过后再统一刷新阶段。
- 任务只读 BOSS，不自动收藏、投递或沟通；打招呼语仅保存，不发送。任务结束时报告双通道真实状态、新岗、简历、打招呼语、跳过和失败数量。

## 工作流 F：当次明确授权后逐岗沟通并发送定向简历

“投递所有推荐线以上岗位”必须先从**当前完整推荐列表**建立全量覆盖台账，不得只遍历 `outreach-queue.json` 的 `ready` 项。`needs_resume`、身份未知、已沟通和验收不完整岗位都必须显式列出原因，台账总数与各状态之和始终相等。先运行只读全量核查；该命令只调用 `verify`，绝不发送消息：

```bash
python3 "<本技能目录>/scripts/outreach_coverage.py" precheck --workspace "<当前工作区绝对路径>" --ledger "<工作区>/boss-career-data/outreach-coverage.json"
python3 "<本技能目录>/scripts/outreach_queue.py" --workspace "<当前工作区绝对路径>"
```

- 已有 PNG＋打招呼语＋PDF 三项完成证据的岗位记为 `already_sent`；只有部分证据的岗位记为 `partial`，不得重发已完成项。其余每个过线推荐岗位都必须逐岗做真实身份与岗位级聊天核查，分类为 `contacted_skip`、`uncontacted`、`unknown` 或 `verify_failed`。`unknown`／`verify_failed` 必须单独重试或报告，不能静默略过，也不能绕过身份门槛。个别失败可用 `mobile_outreach.py verify --job-ref "<job_id或J编号>" --city "<真实城市>" --company-contains "<详情公司主体>"` 复核后更新台账。
- 全量核查完成且 `reconciled=true` 后，才可过滤简历输入。过滤结果只允许 `uncontacted`，已沟通、已发送、移出推荐和身份异常不得进入生成或发送：

```bash
python3 "<本技能目录>/scripts/outreach_coverage.py" filter-resume-input --workspace "<当前工作区绝对路径>" --ledger "<工作区>/boss-career-data/outreach-coverage.json" --source "<完整岗位输入.json>" --output "<仅未沟通岗位输入.json>"
```

- 沟通队列只接受总分至少 60、`recommended=true`、`eligible=true`、`semantic_status=complete` 的岗位；真实 `job_id` 已核验、该岗位级聊天状态明确为 `uncontacted`，且对应 PNG、实际 PDF 文件、DOCX／PDF 正式验收、PNG 视觉验收和打招呼语全部通过。`unknown`、同公司近似岗位旧会话、身份不明、低于分数线和已完整发送岗位必须排除。队列项同时携带稳定 `job_number`、已核验 `locator` 与 `requiredComponents`。
- 只有用户当次明确说“开始沟通并投递简历”等发送指令后，才可逐岗运行 `mobile_outreach.py` 的写操作。每次写命令都必须另加 `--authorize-send "<目标真实job_id>"`，本地 J 编号不能代替这次授权。`outreach.enabled` 必须保持 `false`，每日任务不得调用，也不得把本次授权保存为持久授权。
- 每岗串行执行。优先复用 `job-chat-status.json` 中该岗位的 `locator.successfulSearches`：上次成功的真实搜索词、城市、列表公司别名、详情公司主体、HR、规范分享链接和证据。J 编号仅用于本地引用，不能当作 BOSS 搜索词。列表品牌名与详情公司主体分别保存；品牌名只辅助定位，最终仍复核标题、目标条目对应的 HR、详情主体、分享链接真实 `job_id` 和会话岗位卡，不得用相似岗位替代。只有从真实分享页实际提取到 BOSS 官方深链才可使用，不得猜测 scheme。
- 写操作固定分阶段执行：`prepare → album → preview → original → approve-media → send-png → paste → send-greeting → prepare-pdf → capture-pdf-preview → approve-pdf → send-pdf`。PNG 阶段分别核验推送文件、相册首图、简历预览和青绿色“原图”对勾；Agent 实际查看三张截图后才运行 `approve-media --approve-media "<目标真实job_id>"`。证据保存在 `boss-career-data/outreach-evidence/<J编号>/`，不使用临时目录作为正式断点。
- PDF 阶段先由 `prepare-pdf` 推送文件并生成附件轮换计划。若 3 个槽位已满，按计划进入“管理附件”，重新读取当前列表并按文件名核对目标后删除，再上传本岗 PDF；同名文件已存在则直接复用，未满则不删除。每次成功后把 `next_slot` 推进到下一槽位，形成 1 → 2 → 3 → 1 的顺次轮换。禁止凭旧文件名或固定坐标盲点。对岗位级身份已核验、确有既有沟通的会话，用户仅要求补发 PDF 时可只执行 PDF 阶段，不伪造或重发 PNG／文案，结果记为 `partial_pdf_only`；新沟通仍须遵循三项标准顺序。
- 实际上传后先打开 PDF 预览，运行 `capture-pdf-preview` 保存证据；Agent 实际查看后运行 `approve-pdf --approve-pdf "<目标真实job_id>"`。`send-pdf` 再按当前文件名唯一定位卡片，点击前写入 `pdfAttemptedAt`。页面出现“请求中”即表示简历发送请求已提交、正在等待对方确认：记录 `pdfSent=true` 和 `pdfRequestPendingConfirmation=true` 即完成本步，无需等待附件“送达／已读”，也绝不重复点击。对已核验且由对方主动索要简历的既有会话，若点击后“发简历”右上角新增绿色状态图标、文字仍保持“发简历”，可记为 `recipient_request_response_status`：PDF 响应已提交，`pdfRequestPendingConfirmation=false`；不得误标为仍待确认，也不得重复点击。
- `send-png`、`send-greeting` 与 `send-pdf` 均在点击前落盘。PNG／文案若未核验真实“送达”、图片或逐字文案，不得重跑发送命令，只能在原目标会话运行只读 `check-delivery`。PDF 请求提交后同样只允许只读复查；部分成功只补缺失项。
- `outreach-results.json` 分别记录 `pngSent`、`greetingSent`、`pdfSent`、尝试时间、完成时间、PDF 待对方确认状态、证据和错误。登录、验证码、安全验证或访问受限出现时立即暂停并由用户接管。
- 完成后重新运行 `refresh-stages`、刷新看板，并执行最终覆盖审计。报告须分别列出已有发送证据、已沟通跳过、未沟通合格、新生成并验收、PNG 真实送达、打招呼语真实送达、PDF 请求提交、完整成功、部分成功及身份／验收／未知原因跳过；只有全部状态对账且无遗留 `ready_to_send`，才可声称本次全量处理完成：

```bash
python3 "<本技能目录>/scripts/outreach_coverage.py" audit --workspace "<当前工作区绝对路径>" --ledger "<工作区>/boss-career-data/outreach-coverage.json" --output "<工作区>/boss-career-data/outreach-coverage-final.json"
```

## 输出要求

- 简历生成后提供实际文件链接，并说明事实来源和岗位适配重点。
- 推荐结果必须分别列出规则分、语义分、关联岗位加权、大厂／意向公司加权和总分，不得只给一个无法解释的综合分，也不得展示聊天历史加分。
- 偏好池简历任务报告已生成、待补完整 JD、待补简历库和可生成数量，不把待办岗位说成已经完成。
- 自动收藏后报告实际成功数、已收藏数、失败数及原因，不把推荐清单说成已经收藏。
- 沟通投递后分别报告 PNG 与打招呼语的真实送达数、PDF 请求提交数及待对方确认数、完整成功、部分成功、跳过和失败原因；不把点击“立即沟通”或本地文件存在说成已投递，也不把“请求中”说成对方已确认。
- 不展示聊天正文、账号凭证或大段页面原始数据。
