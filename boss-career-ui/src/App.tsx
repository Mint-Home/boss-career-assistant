import { useEffect, useRef, useState, type ChangeEvent, type ReactNode } from "react"
import {
  ArrowRight,
  BriefcaseBusiness,
  Building2,
  Check,
  CheckCircle2,
  ChevronRight,
  CircleAlert,
  Clipboard,
  Clock3,
  Database,
  Download,
  ExternalLink,
  FileJson,
  FileText,
  Filter,
  FolderHeart,
  Gauge,
  History,
  Inbox,
  LayoutDashboard,
  Link2,
  LoaderCircle,
  MapPin,
  Play,
  RefreshCw,
  Save,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Smartphone,
  Target,
  X,
  type LucideIcon,
} from "lucide-react"
import { Toaster, toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Switch } from "@/components/ui/switch"
import { detectMobileChannel, loadData, saveJobs, saveProfile, saveResume, scoreJobs } from "@/lib/api"
import { cn } from "@/lib/utils"
import type { AppData, InteractionType, JobItem, Profile, Recommendation, Workspace } from "@/types"
import "./App.css"

const navItems: Array<{ id: Workspace; label: string; icon: LucideIcon }> = [
  { id: "overview", label: "总览", icon: LayoutDashboard },
  { id: "preferences", label: "求职偏好", icon: SlidersHorizontal },
  { id: "jobs", label: "岗位评分", icon: Gauge },
  { id: "history", label: "聊天历史", icon: History },
  { id: "resume", label: "简历与作品", icon: FileText },
  { id: "rules", label: "收藏规则", icon: FolderHeart },
]

const pageNames: Record<Workspace, string> = {
  overview: "求职工作台",
  preferences: "求职偏好",
  jobs: "岗位评分",
  history: "聊天历史",
  resume: "简历与作品",
  rules: "收藏规则",
}

function PageHeading({ title, description, action }: { title: string; description: string; action?: ReactNode }) {
  return (
    <div className="page-heading">
      <div>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {action}
    </div>
  )
}

function SaveButton({ saving, onClick, label = "保存更改" }: { saving: boolean; onClick: () => void; label?: string }) {
  return (
    <Button onClick={onClick} disabled={saving} className="primary-button min-h-11">
      {saving ? <LoaderCircle className="animate-spin" /> : <Save />}
      {saving ? "正在保存" : label}
    </Button>
  )
}

function ListEditor({ label, hint, values, onChange, rows = 5 }: { label: string; hint: string; values: string[]; onChange: (values: string[]) => void; rows?: number }) {
  return (
    <label className="field-block">
      <span className="field-label">{label}<span>{values.filter(Boolean).length} 项</span></span>
      <span className="field-hint">{hint}</span>
      <textarea
        className="text-input list-input"
        rows={rows}
        value={values.join("\n")}
        onChange={(event) => onChange(event.target.value.split("\n"))}
        spellCheck={false}
      />
    </label>
  )
}

function EmptyState({ icon: Icon, title, description, action }: { icon: LucideIcon; title: string; description: string; action?: ReactNode }) {
  return (
    <div className="empty-state">
      <Icon aria-hidden="true" />
      <h3>{title}</h3>
      <p>{description}</p>
      {action}
    </div>
  )
}

const mobileStatusLabels: Record<AppData["mobileChannel"]["status"], string> = {
  connected: "设备已连接",
  disabled: "通道已停用",
  adb_not_found: "未检测到 ADB",
  waiting_for_device: "等待手机环境",
  device_selection_required: "需要选择设备",
  needs_user_action: "请接管验证",
  capture_failed: "界面采集失败",
  connection_error: "连接异常",
}

function Overview({ data, navigate, onDetectMobile, detectingMobile }: { data: AppData; navigate: (page: Workspace) => void; onDetectMobile: () => void; detectingMobile: boolean }) {
  const { profile, history, jobs, recommendations, resumes, mobileChannel } = data
  const exchanged = history.filter((item) => item.interaction_type === "有交换").length
  const mobileJobs = jobs.filter((job) => (job.channels || [job.channel]).includes("mobile_app")).length
  const readiness = [
    { label: "母版简历", ready: Boolean(resumes.master.trim()) },
    { label: "项目素材", ready: Boolean(resumes.projects.trim()) },
    { label: "岗位方向", ready: profile.target_roles.length > 0 },
    { label: "技能标签", ready: profile.skills.length > 0 },
    { label: "城市偏好", ready: profile.preferred_locations.length + profile.acceptable_locations.length > 0 },
    { label: "作品入口", ready: Object.values(profile.portfolio_links).every(Boolean) },
  ]
  const readyCount = readiness.filter((item) => item.ready).length
  const recommended = recommendations.filter((item) => item.recommended).length

  return (
    <div className="page-stack">
      <PageHeading title="求职工作台" description="把 PC Web 与手机 App 的岗位线索、真实经历和收藏策略，整理成可解释的求职决策。" />
      <section className="stat-grid" aria-label="资料统计">
        <div className="stat-card">
          <div className="stat-icon"><Target /></div>
          <span>岗位方向</span>
          <strong>{profile.target_roles.length}</strong>
          <small>{profile.target_keywords.length} 个发现关键词</small>
        </div>
        <div className="stat-card">
          <div className="stat-icon"><Inbox /></div>
          <span>已缓存岗位</span>
          <strong>{jobs.length}</strong>
          <small>{recommendations.length ? `${recommended} 个达到收藏线` : "尚未产生评分结果"}</small>
        </div>
        <div className="stat-card">
          <div className="stat-icon"><History /></div>
          <span>互动线索</span>
          <strong>{history.length}</strong>
          <small>{exchanged} 条“有交换”记录</small>
        </div>
        <div className="stat-card">
          <div className="stat-icon"><FileText /></div>
          <span>核心资料</span>
          <strong>{readyCount}<em> / {readiness.length}</em></strong>
          <small>{readyCount === readiness.length ? "基础资料已齐备" : "仍有资料待补充"}</small>
        </div>
      </section>

      <section className="panel channel-panel" aria-label="岗位采集通道">
        <div className="panel-heading"><div><h2>双通道岗位发现</h2><p>两端按真实岗位 ID 合并去重，沿用同一套评分；来源不会额外加分</p></div></div>
        <div className="channel-grid">
          <div className="channel-card"><Database /><div><strong>PC Web</strong><p>内置浏览器 · 全国搜索与期望岗位纯推荐</p></div><span className="channel-state connected">可用</span></div>
          <div className="channel-card"><Smartphone /><div><strong>手机 App</strong><p>安卓 UI 只读采集 · {mobileJobs} 个岗位已汇入</p></div><span className={cn("channel-state", mobileChannel.status === "connected" && "connected")}>{mobileStatusLabels[mobileChannel.status]}</span></div>
        </div>
        <div className="channel-footer"><span>{mobileChannel.lastImportAt ? `最近导入 ${new Date(mobileChannel.lastImportAt).toLocaleString("zh-CN")}` : "请先在 PC 的安卓环境中登录 BOSS App；连接后才会读取真实界面。"}</span><Button variant="outline" className="min-h-11" onClick={onDetectMobile} disabled={detectingMobile}>{detectingMobile ? <LoaderCircle className="animate-spin" /> : <RefreshCw />}检测手机连接</Button></div>
      </section>

      <div className="overview-grid">
        <section className="panel next-panel">
          <div className="panel-heading"><div><h2>从这里继续</h2><p>本地资料与插件对话协同工作</p></div></div>
          <button className="workflow-row" onClick={() => navigate("jobs")}>
            <span className="workflow-number">01</span>
            <span><strong>导入岗位并查看评分</strong><small>支持岗位 JSON，分层呈现规则匹配与简历语义适配</small></span>
            <ChevronRight />
          </button>
          <button className="workflow-row" onClick={() => navigate("preferences")}>
            <span className="workflow-number">02</span>
            <span><strong>校准岗位方向与技能</strong><small>调整后的偏好会直接参与下一次评分</small></span>
            <ChevronRight />
          </button>
          <button className="workflow-row" onClick={() => navigate("resume")}>
            <span className="workflow-number">03</span>
            <span><strong>维护简历事实库</strong><small>按目标岗位调用真实素材，不补写未证实经历</small></span>
            <ChevronRight />
          </button>
        </section>

        <section className="panel interaction-panel">
          <div className="panel-heading"><div><h2>互动线索分布</h2><p>只保存元数据，不保存聊天正文</p></div></div>
          <div className="interaction-content">
            <div className="donut" style={{ "--exchange-angle": `${(exchanged / Math.max(history.length, 1)) * 360}deg` } as React.CSSProperties}>
              <div><strong>{history.length}</strong><span>会话</span></div>
            </div>
            <div className="legend-list">
              <div><span className="legend-dot chat" /><span>仅沟通</span><strong>{history.length - exchanged}</strong></div>
              <div><span className="legend-dot exchange" /><span>有交换</span><strong>{exchanged}</strong></div>
              <p>“有交换”进入偏好岗位池，既补充关联岗位搜索方向，也在标题匹配时追加加权。</p>
            </div>
          </div>
        </section>
      </div>

      <section className="focus-section">
        <div className="focus-label"><Sparkles /><span>当前职业重点</span></div>
        <p>{profile.career_focus}</p>
        <div className="tag-row">{profile.preferred_locations.map((city) => <span className="plain-tag" key={city}><MapPin />{city}</span>)}</div>
      </section>

      <section className="notice-banner">
        <CircleAlert />
        <div><strong>有 6 项资料来源差异需要留意</strong><p>毕业状态、硕士时间与部分项目角色仍有来源冲突；生成岗位简历前应先核对。</p></div>
        <Button variant="outline" onClick={() => navigate("resume")}>查看来源说明<ArrowRight /></Button>
      </section>
    </div>
  )
}

function Preferences({ profile, onChange, onSave, saving }: { profile: Profile; onChange: (patch: Partial<Profile>) => void; onSave: () => void; saving: boolean }) {
  return (
    <div className="page-stack">
      <PageHeading title="求职偏好" description="这些内容直接参与岗位匹配；每行一项，保存后立即写回本地资料。" action={<SaveButton saving={saving} onClick={onSave} />} />
      <section className="panel form-panel">
        <div className="panel-heading"><div><h2>目标与能力</h2><p>岗位方向生成全国搜索队列，关键词用于匹配岗位名称与 JD</p></div></div>
        <div className="two-column-form">
          <ListEditor label="目标岗位方向" hint="优先匹配岗位名称中的方向" values={profile.target_roles} onChange={(value) => onChange({ target_roles: value })} rows={8} />
          <ListEditor label="岗位发现关键词" hint="用于匹配岗位名称与 JD 内容" values={profile.target_keywords} onChange={(value) => onChange({ target_keywords: value })} rows={8} />
          <ListEditor label="真实技能标签" hint="仅保留简历中能够证实的能力" values={profile.skills} onChange={(value) => onChange({ skills: value })} rows={8} />
          <ListEditor label="意向公司" hint="用于求职参考，不会替代技能匹配" values={profile.preferred_companies} onChange={(value) => onChange({ preferred_companies: value })} rows={8} />
        </div>
      </section>
      <section className="panel form-panel">
        <div className="panel-heading"><div><h2>地点与求职状态</h2><p>城市不参与搜索过滤；读取具体岗位的真实地点后，首选城市获得完整地点分，可接受城市获得部分地点分</p></div></div>
        <div className="two-column-form">
          <ListEditor label="首选城市" hint="只用于岗位详情后的地点加权" values={profile.preferred_locations} onChange={(value) => onChange({ preferred_locations: value })} rows={4} />
          <ListEditor label="可接受城市" hint="只用于地点加权；留空表示不额外设置" values={profile.acceptable_locations} onChange={(value) => onChange({ acceptable_locations: value })} rows={4} />
          <ListEditor label="求职状态" hint="例如：正职、实习" values={profile.job_search_status} onChange={(value) => onChange({ job_search_status: value })} rows={3} />
          <ListEditor label="海外派遣意向" hint="仅作为职业偏好记录" values={profile.overseas_assignment} onChange={(value) => onChange({ overseas_assignment: value })} rows={3} />
        </div>
        <label className="toggle-line">
          <span><strong>仅考虑远程岗位</strong><small>开启后，未明确支持远程的岗位会被排除</small></span>
          <Switch checked={profile.remote_only} onCheckedChange={(value) => onChange({ remote_only: value })} aria-label="仅考虑远程岗位" />
        </label>
      </section>
      <section className="panel form-panel">
        <div className="panel-heading"><div><h2>职业叙述与薪资参考</h2><p>保留分岗位参考，不设置统一硬性薪资下限</p></div></div>
        <label className="field-block"><span className="field-label">毕业与求职状态说明</span><input className="text-input" value={profile.graduation_profile} onChange={(event) => onChange({ graduation_profile: event.target.value })} /></label>
        <label className="field-block"><span className="field-label">职业重点</span><textarea className="text-input" rows={4} value={profile.career_focus} onChange={(event) => onChange({ career_focus: event.target.value })} /></label>
        <div className="salary-grid">
          {Object.entries(profile.salary_references).map(([key, value]) => (
            <label className="field-block" key={key}><span className="field-label">{key === "sfk_note" ? "薪资原则" : key}</span><input className="text-input" value={value} onChange={(event) => onChange({ salary_references: { ...profile.salary_references, [key]: event.target.value } })} /></label>
          ))}
        </div>
      </section>
      <details className="details-panel">
        <summary><span><Filter />更多筛选与研究偏好</span><ChevronRight /></summary>
        <div className="two-column-form">
          <ListEditor label="排除关键词" hint="命中后岗位不参与推荐" values={profile.excluded_keywords} onChange={(value) => onChange({ excluded_keywords: value })} rows={4} />
          <ListEditor label="排除公司" hint="命中后公司不参与推荐" values={profile.excluded_companies} onChange={(value) => onChange({ excluded_companies: value })} rows={4} />
          <ListEditor label="研究兴趣" hint="用于长期职业方向记录" values={profile.research_interests} onChange={(value) => onChange({ research_interests: value })} rows={4} />
          <div className="role-family-note"><span>聊天历史扩展方向</span>{profile.discovered_role_families.map((family) => <div key={family.family}><strong>{family.family}</strong><p>{family.note}</p></div>)}</div>
        </div>
      </details>
    </div>
  )
}

function ScoreDetail({ item }: { item: Recommendation }) {
  const components = [
    ["岗位方向", item.score_components.role, 20],
    ["技能（取高）", item.score_components.skills, 20],
    ["关键词", item.score_components.keywords, 10],
    ["地点", item.score_components.location, 10],
    ["职责适配", item.score_components.responsibilities, 20],
    ["项目领域", item.score_components.domain, 10],
    ["经验条件", item.score_components.experience, 10],
  ] as const
  return (
    <aside className="score-detail" aria-live="polite">
      <div className="detail-top"><span>评分拆解</span><span className={cn("recommendation-badge", item.recommended && "recommended")}>{item.semantic_status === "missing" ? "待语义评估" : item.recommended ? "达到收藏线" : "未达收藏线"}</span></div>
      <h3>{item.title}</h3><p className="detail-company">{item.company}</p>
      <div className="score-equation"><span><strong>{item.base_score}</strong>原评分</span><b>+</b><span><strong>{item.related_role_bonus}</strong>关联加权</span><b>=</b><span className="total"><strong>{item.score}</strong>新版总分</span></div>
      <div className="score-subnote">规则分 {item.rule_score} · 语义分 {item.semantic_score}（技能取高，避免重复计分）</div>
      <div className="component-list">
        {components.map(([label, value, max]) => <div key={label}><span>{label}</span><div className="score-track"><i style={{ width: `${Math.min(100, (value / max) * 100)}%` }} /></div><strong>{value}<small> / {max}</small></strong></div>)}
      </div>
      <p className="score-note">候选范围由 Profile 中的岗位方向和偏好池驱动，全国搜索不按城市过滤；城市在岗位详情后加权，公司或 HR 同名不加分。</p>
      {item.preference_evidence.length > 0 && <div className="reason-block semantic-block"><h4>关联岗位加权依据</h4><ul>{item.preference_evidence.map((evidence) => <li key={`${evidence.source_job_title}-${evidence.matched_role}-${evidence.match_type}`}><Check />{evidence.source_company} · {evidence.source_job_title} → {evidence.matched_role}（{evidence.match_type === "source_exact" ? "原岗位精确" : evidence.match_type === "exact" ? "关联精确" : "关联同义"}，+{evidence.score}）</li>)}</ul></div>}
      {item.semantic_analysis ? <>
        <div className="reason-block semantic-block"><h4>简历语义适配</h4><p>{item.semantic_analysis.summary}</p><ul>{item.semantic_analysis.evidence.map((evidence) => <li key={evidence}><Check />{evidence}</li>)}</ul></div>
        {item.semantic_analysis.gaps.length > 0 && <div className="reason-block excluded"><h4>经历缺口</h4><ul>{item.semantic_analysis.gaps.map((gap) => <li key={gap}><X />{gap}</li>)}</ul></div>}
      </> : <p className="semantic-missing">尚未提供基于真实简历的语义评估，因此本岗位暂不能被推荐。</p>}
      {item.reasons.length > 0 && <div className="reason-block"><h4>匹配理由</h4><ul>{item.reasons.map((reason) => <li key={reason}><Check />{reason}</li>)}</ul></div>}
      {item.ineligible_reasons.length > 0 && <div className="reason-block excluded"><h4>排除原因</h4><ul>{item.ineligible_reasons.map((reason) => <li key={reason}><X />{reason}</li>)}</ul></div>}
      {item.matched_skills.length > 0 && <div className="tag-row">{item.matched_skills.map((skill) => <span className="plain-tag" key={skill}>{skill}</span>)}</div>}
      {item.url && <a className="text-link" href={item.url} target="_blank" rel="noreferrer">打开原始岗位<ExternalLink /></a>}
    </aside>
  )
}

function Jobs({ data, onImported, onScored }: { data: AppData; onImported: (jobs: JobItem[]) => Promise<void>; onScored: () => Promise<void> }) {
  const [jsonText, setJsonText] = useState("")
  const [busy, setBusy] = useState<"import" | "score" | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [showImport, setShowImport] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)
  const selected = data.recommendations.find((item, index) => String(item.job_id ?? index) === selectedId) || data.recommendations[0]

  const importValue = async (value: unknown) => {
    if (!Array.isArray(value) || value.some((item) => !item || typeof item !== "object" || Array.isArray(item))) {
      throw new Error("岗位文件必须是 JSON 对象数组")
    }
    setBusy("import")
    try {
      await onImported(value as JobItem[])
      setJsonText("")
      setShowImport(false)
      setSelectedId(null)
      toast.success(`已保存并评分 ${value.length} 个岗位`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "岗位导入失败")
    } finally { setBusy(null) }
  }

  const handleFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ""
    if (!file) return
    try { await importValue(JSON.parse(await file.text())) } catch (error) { toast.error(error instanceof Error ? error.message : "无法读取 JSON 文件") }
  }

  const runScore = async () => {
    setBusy("score")
    try { await onScored(); setSelectedId(null); toast.success(`评分完成，共 ${data.jobs.length} 个岗位`) } catch (error) { toast.error(error instanceof Error ? error.message : "评分失败") } finally { setBusy(null) }
  }

  const exportResults = () => {
    const blob = new Blob([JSON.stringify(data.recommendations, null, 2)], { type: "application/json" })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement("a")
    anchor.href = url
    anchor.download = "岗位评分结果.json"
    anchor.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="page-stack">
      <PageHeading title="岗位评分" description="PC Web 与手机 App 共用规则、语义和偏好加权；达到分数线只表示推荐，不会自动收藏。" action={<div className="button-group"><Button variant="outline" className="min-h-11" onClick={() => setShowImport(!showImport)}><FileJson />导入岗位</Button><Button className="primary-button min-h-11" disabled={busy !== null} onClick={runScore}>{busy === "score" ? <LoaderCircle className="animate-spin" /> : <Play />}重新评分</Button></div>} />
      <section className="sync-note"><Database /><div><strong>双通道，同一套评分</strong><p>PC Web 和手机 App 都按 Profile 目标岗位与账号期望岗位纯推荐发现岗位；偏好池只在审核阶段加权。两端按真实岗位 ID 去重，来源本身不加分。</p></div></section>
      {showImport && <section className="panel import-panel">
        <div className="panel-heading"><div><h2>导入岗位 JSON</h2><p>数组字段建议包含 title、company、description、location、salary、hr_name、job_id、url</p></div><Button variant="ghost" size="icon" onClick={() => setShowImport(false)} aria-label="关闭导入"><X /></Button></div>
        <textarea className="text-input code-input" rows={7} placeholder={'[\n  {\n    "title": "岗位名称",\n    "company": "公司名称",\n    "description": "完整 JD",\n    "location": "北京",\n    "salary": "15-25K"\n  }\n]'} value={jsonText} onChange={(event) => setJsonText(event.target.value)} spellCheck={false} />
        <div className="import-actions"><input ref={fileRef} type="file" accept=".json,application/json" className="sr-only" onChange={handleFile} /><Button variant="outline" className="min-h-11" disabled={busy !== null} onClick={() => fileRef.current?.click()}><FileJson />选择 JSON 文件</Button><Button className="primary-button min-h-11" disabled={!jsonText.trim() || busy !== null} onClick={() => { try { void importValue(JSON.parse(jsonText)) } catch { toast.error("JSON 格式不正确，请检查逗号与引号") } }}>{busy === "import" ? <LoaderCircle className="animate-spin" /> : <CheckCircle2 />}保存并评分</Button></div>
      </section>}
      {data.recommendations.length === 0 ? (
        <section className="panel"><EmptyState icon={Inbox} title={data.jobs.length ? "岗位已保存，尚未评分" : "还没有岗位数据"} description={data.jobs.length ? `本地已有 ${data.jobs.length} 个岗位，点击“重新评分”生成可解释结果。` : "请先通过插件对话同步，或导入真实岗位 JSON。这里不会生成示例岗位。"} action={data.jobs.length ? <Button className="primary-button" onClick={runScore} disabled={busy !== null}><Play />运行评分</Button> : <Button variant="outline" onClick={() => setShowImport(true)}><FileJson />导入真实岗位</Button>} /></section>
      ) : (
        <>
          <div className="result-summary"><span><strong>{data.recommendations.length}</strong> 个岗位已评分</span><span><strong>{data.recommendations.filter((item) => item.recommended).length}</strong> 个达到收藏线</span><Button variant="ghost" size="sm" onClick={exportResults}><Download />导出结果</Button></div>
          <div className="jobs-layout">
            <section className="panel table-panel">
              <div className="table-scroll"><table className="data-table jobs-table"><thead><tr><th>岗位 / 公司</th><th>原评分</th><th>关联加权</th><th>新版总分</th><th>状态</th></tr></thead><tbody>{data.recommendations.map((item, index) => {
                const id = String(item.job_id ?? index)
                const channels = item.channels?.length ? item.channels : [item.channel || "pc_web"]
                return <tr key={id} className={selected === item ? "selected-row" : ""}><td><button className="job-title-button" onClick={() => setSelectedId(id)}><strong>{item.title || "未命名岗位"}</strong><span>{item.company || "公司未填写"}</span><span>{channels.map((channel) => <span className="source-badge" key={channel}>{channel === "mobile_app" ? "手机 App" : "PC Web"}</span>)}</span></button></td><td>{item.base_score}</td><td className={item.related_role_bonus > 0 ? "bonus-text" : ""}>{item.related_role_bonus > 0 ? `+${item.related_role_bonus}` : "—"}</td><td><strong className="score-number">{item.score}</strong></td><td><span className={cn("status-dot-label", item.recommended && "positive")}>{item.recommended ? "推荐" : item.semantic_status === "missing" ? "待评估" : item.eligible ? "未达线" : "已排除"}</span></td></tr>
              })}</tbody></table></div>
            </section>
            {selected && <ScoreDetail item={selected} />}
          </div>
        </>
      )}
    </div>
  )
}

function HistoryWorkspace({ history, profile }: { history: AppData["history"]; profile: Profile }) {
  const [query, setQuery] = useState("")
  const [kind, setKind] = useState<"全部" | InteractionType>("全部")
  const filtered = history.filter((item) => (kind === "全部" || item.interaction_type === kind) && `${item.company} ${item.hr_name} ${item.hr_title}`.toLowerCase().includes(query.toLowerCase()))
  return (
    <div className="page-stack">
      <PageHeading title="聊天画像" description="Profile 决定候选范围；聊天历史形成的偏好池补充关联搜索并参与加权。这里仅展示元数据，不读取或保存聊天正文。" />
      <section className="panel weight-panel">
        <div className="panel-heading"><div><h2>画像使用规则</h2><p>原始聊天不直接加分，岗位池关联方向参与搜索与加权</p></div><span className="cap-note">关联加权封顶 <strong>{profile.related_role_scoring.max_bonus}</strong> 分</span></div>
        <div className="discovery-rule-grid">
          <div><History /><span><strong>仅沟通 · 低优先级线索</strong><p>保留公司与岗位方向作为弱画像线索，不进入偏好岗位池，也不生成关联搜索或加权。</p></span></div>
          <div><Sparkles /><span><strong>有交换 · 高优先级线索</strong><p>归入偏好岗位池并提取关联岗位，补充搜索方向；标题匹配时再追加关联加权。</p></span></div>
        </div>
      </section>
      <section className="panel preferred-pool-panel">
        <div className="panel-heading"><div><h2>偏好岗位池</h2><p>扩展关联发现方向；具体岗位仍先按真实 JD 与简历评分，再合成关联加权</p></div><span className="cap-note">{profile.preferred_job_pool.length} 条画像线索</span></div>
        {profile.preferred_job_pool.map((job) => <article className="preferred-job" key={`${job.company}-${job.job_title}`}>
          <div className="preferred-job-heading"><Building2 /><div><strong>{job.company} · {job.job_title}</strong><p>{job.role_family}{job.location ? ` · ${job.location}` : ""}</p></div><span className="interaction-badge exchanged">{job.interaction_type}</span></div>
          <div className="preferred-job-body"><span>关联岗位</span><div className="tag-row">{job.related_roles.map((role) => <span className="plain-tag" key={role}>{role}</span>)}</div><p>{job.note}</p></div>
        </article>)}
      </section>
      <section className="panel table-panel">
        <div className="table-toolbar"><div className="search-box"><Search /><input aria-label="搜索公司或 HR" placeholder="搜索公司、HR 或职位" value={query} onChange={(event) => setQuery(event.target.value)} />{query && <button onClick={() => setQuery("")} aria-label="清空搜索"><X /></button>}</div><div className="segmented-control">{(["全部", "仅沟通", "有交换"] as const).map((value) => <button key={value} className={kind === value ? "active" : ""} onClick={() => setKind(value)}>{value}<span>{value === "全部" ? history.length : history.filter((item) => item.interaction_type === value).length}</span></button>)}</div></div>
        {filtered.length ? <div className="table-scroll"><table className="data-table"><thead><tr><th>公司</th><th>HR / 职位</th><th>互动类型</th><th>关联岗位</th><th>页面日期</th></tr></thead><tbody>{filtered.map((item, index) => <tr key={`${item.company}-${item.hr_name}-${index}`}><td><strong>{item.company}</strong></td><td><span>{item.hr_name}</span><small>{item.hr_title}</small></td><td><span className={cn("interaction-badge", item.interaction_type === "有交换" && "exchanged")}>{item.interaction_type}</span></td><td>{item.job_title || <span className="muted-text">未记录</span>}</td><td><span className="date-cell"><Clock3 />{item.updated_at}</span></td></tr>)}</tbody></table></div> : <EmptyState icon={Search} title="没有匹配记录" description="调整关键词或互动类型后再查看。" action={<Button variant="outline" onClick={() => { setQuery(""); setKind("全部") }}>清除筛选</Button>} />}
        <div className="table-footer">显示 {filtered.length} / {history.length} 条记录<span>日期为 BOSS 页面原样显示，未推测完整年份</span></div>
      </section>
    </div>
  )
}

function ResumeWorkspace({ data, onSave }: { data: AppData & { onResumeChange: (name: string, value: string) => void }; onSave: (name: string, value: string) => Promise<void> }) {
  const [active, setActive] = useState<"master" | "projects" | "source-notes">("master")
  const [saving, setSaving] = useState(false)
  const documents = {
    master: { label: "母版简历", description: "真实经历与能力的核心事实来源" },
    projects: { label: "项目素材", description: "按岗位选择项目，不堆砌无关经历" },
    "source-notes": { label: "来源说明", description: "记录资料来源、冲突和使用边界" },
  }
  const save = async () => {
    setSaving(true)
    try { await onSave(active, data.resumes[active]); toast.success(`${documents[active].label}已保存`) } catch (error) { toast.error(error instanceof Error ? error.message : "文档保存失败") } finally { setSaving(false) }
  }
  const copyLink = async (value: string) => {
    try { await navigator.clipboard.writeText(value); toast.success("作品入口已复制") } catch { toast.error("复制失败，请打开链接后复制地址") }
  }
  return (
    <div className="page-stack">
      <PageHeading title="简历与作品" description="维护唯一事实库；岗位定制简历由插件对话基于这些资料生成。" action={<SaveButton saving={saving} onClick={save} label="保存当前文档" />} />
      <section className="portfolio-strip"><div><Link2 /><span><strong>作品入口</strong><small>根据岗位类型选择正确入口</small></span></div><div className="portfolio-links">{Object.entries(data.profile.portfolio_links).map(([label, value]) => <div className="portfolio-link" key={label}><span><small>{label}</small><strong>{value.replace("https://", "").replace("/", "")}</strong></span><Button variant="ghost" size="icon" onClick={() => copyLink(value)} aria-label={`复制${label}作品入口`}><Clipboard /></Button><a href={value} target="_blank" rel="noreferrer" aria-label={`打开${label}作品入口`}><ExternalLink /></a></div>)}</div></section>
      <section className="panel document-panel">
        <div className="document-tabs" role="tablist" aria-label="简历资料文档">{(Object.keys(documents) as Array<keyof typeof documents>).map((key) => <button role="tab" aria-selected={active === key} className={active === key ? "active" : ""} key={key} onClick={() => setActive(key)}><FileText />{documents[key].label}{key === "source-notes" && <span>6</span>}</button>)}</div>
        <div className="document-meta"><div><h2>{documents[active].label}</h2><p>{documents[active].description}</p></div><span>{data.resumes[active].length.toLocaleString()} 字符 · Markdown</span></div>
        <textarea aria-label={documents[active].label} className="document-editor" value={data.resumes[active]} onChange={(event) => data.onResumeChange(active, event.target.value)} spellCheck={false} />
        <div className="editor-footer"><span><ShieldCheck />保存只修改当前白名单文档</span><span>Ctrl / ⌘ + S 可保存</span></div>
      </section>
      {active === "source-notes" && <section className="notice-banner compact"><CircleAlert /><div><strong>这些差异不会被界面自动消解</strong><p>请在确认真实情况后编辑对应资料；插件生成简历时仍需遵循来源说明。</p></div></section>}
    </div>
  )
}

function Rules({ profile, onChange, onSave, saving }: { profile: Profile; onChange: (patch: Partial<Profile>) => void; onSave: () => void; saving: boolean }) {
  const favorite = profile.auto_favorite
  return (
    <div className="page-stack">
      <PageHeading title="收藏规则" description="这里只编辑插件使用的规则，不会连接 BOSS 页面或立即执行收藏。" action={<SaveButton saving={saving} onClick={onSave} label="保存规则" />} />
      <section className="panel rules-panel">
        <div className="rule-hero"><div className="rule-icon"><FolderHeart /></div><div><h2>自动收藏适配岗位</h2><p>启用后仍需在插件对话中运行收藏流程，并逐条确认执行结果。</p></div><Switch checked={favorite.enabled} onCheckedChange={(value) => onChange({ auto_favorite: { ...favorite, enabled: value } })} aria-label="启用自动收藏规则" /></div>
        <div className={cn("rule-status", favorite.enabled && "enabled")}><span /><strong>{favorite.enabled ? "规则已配置为启用" : "规则当前关闭"}</strong><p>{favorite.enabled ? "保存后，插件可按此规则执行；本页面不会触发收藏。" : "保持关闭时，评分与推荐仍可正常使用。"}</p></div>
        <div className="rule-controls">
          <label className="threshold-field"><span className="field-label">最低推荐分数 <strong>{favorite.minimum_score}</strong></span><span className="field-hint">总分达到此值且没有排除原因，才会进入推荐范围</span><input type="range" min="0" max="100" step="1" value={favorite.minimum_score} onChange={(event) => onChange({ auto_favorite: { ...favorite, minimum_score: Number(event.target.value) } })} /><div className="range-labels"><span>0</span><span>50</span><span>100</span></div></label>
          <label className="field-block"><span className="field-label">单批收藏上限</span><span className="field-hint">限制一次流程最多处理的岗位数量，1–50</span><div className="unit-input"><input className="text-input" type="number" min="1" max="50" step="1" value={favorite.batch_limit} onChange={(event) => onChange({ auto_favorite: { ...favorite, batch_limit: Number(event.target.value) } })} /><span>个 / 批</span></div></label>
        </div>
      </section>
      <section className="safety-grid">
        <div><ShieldCheck /><h3>收藏前</h3><p>先运行评分，检查排除原因、技能匹配和互动证据，不只看总分。</p></div>
        <div><Target /><h3>收藏中</h3><p>实际写操作由插件在 BOSS 页面执行，应控制批量并保留人工确认。</p></div>
        <div><CheckCircle2 /><h3>收藏后</h3><p>核对成功与失败记录；页面评分结果本身不等于已收藏或已投递。</p></div>
      </section>
      <section className="notice-banner"><CircleAlert /><div><strong>当前界面没有“同步”或“立即收藏”按钮</strong><p>这是刻意保留的安全边界。请回到插件对话执行 BOSS 页面读取、岗位简历生成和收藏操作。</p></div></section>
    </div>
  )
}

function LoadingScreen() {
  return <div className="loading-screen"><div className="brand-mark"><BriefcaseBusiness /></div><LoaderCircle className="animate-spin" /><h1>正在打开求职工作台</h1><p>读取本地偏好、简历与岗位资料…</p></div>
}

export default function App() {
  const [data, setData] = useState<AppData | null>(null)
  const [active, setActive] = useState<Workspace>("overview")
  const [loadingError, setLoadingError] = useState("")
  const [saving, setSaving] = useState("")
  const [detectingMobile, setDetectingMobile] = useState(false)

  const refresh = async () => {
    setLoadingError("")
    try { setData(await loadData()) } catch (error) { setLoadingError(error instanceof Error ? error.message : "无法读取本地资料") }
  }
  useEffect(() => { void refresh() }, [])

  useEffect(() => {
    const listener = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
        event.preventDefault()
        const saveButton = document.querySelector<HTMLButtonElement>(".page-heading .primary-button")
        saveButton?.click()
      }
    }
    window.addEventListener("keydown", listener)
    return () => window.removeEventListener("keydown", listener)
  }, [])

  const profileChange = (patch: Partial<Profile>) => setData((current) => current ? { ...current, profile: { ...current.profile, ...patch } } : current)
  const handleProfileSave = async () => {
    if (!data) return
    setSaving("profile")
    try {
      const profile = await saveProfile(data.profile)
      setData((current) => current ? { ...current, profile } : current)
      toast.success("求职偏好与规则已保存")
    } catch (error) { toast.error(error instanceof Error ? error.message : "保存失败") } finally { setSaving("") }
  }
  const handleImported = async (jobs: JobItem[]) => {
    if (!data) return
    const saved = await saveJobs(jobs)
    const result = await scoreJobs()
    setData((current) => current ? { ...current, jobs: saved, recommendations: result.recommendations } : current)
  }
  const handleScore = async () => {
    const result = await scoreJobs()
    setData((current) => current ? { ...current, recommendations: result.recommendations } : current)
  }
  const handleResumeSave = async (name: string, value: string) => {
    const saved = await saveResume(name, value)
    setData((current) => current ? { ...current, resumes: { ...current.resumes, [name]: saved } } : current)
  }
  const resumeChange = (name: string, value: string) => setData((current) => current ? { ...current, resumes: { ...current.resumes, [name]: value } } : current)
  const handleDetectMobile = async () => {
    setDetectingMobile(true)
    try {
      const result = await detectMobileChannel()
      setData((current) => current ? { ...current, mobileChannel: result.config } : current)
      toast.success(mobileStatusLabels[result.config.status])
    } catch (error) { toast.error(error instanceof Error ? error.message : "手机通道检测失败") } finally { setDetectingMobile(false) }
  }

  const renderContent = () => {
    if (!data) return null
    if (active === "overview") return <Overview data={data} navigate={setActive} onDetectMobile={() => void handleDetectMobile()} detectingMobile={detectingMobile} />
    if (active === "preferences") return <Preferences profile={data.profile} onChange={profileChange} onSave={handleProfileSave} saving={saving === "profile"} />
    if (active === "jobs") return <Jobs data={data} onImported={handleImported} onScored={handleScore} />
    if (active === "history") return <HistoryWorkspace history={data.history} profile={data.profile} />
    if (active === "resume") return <ResumeWorkspace data={{ ...data, onResumeChange: resumeChange } as AppData & { onResumeChange: typeof resumeChange }} onSave={handleResumeSave} />
    return <Rules profile={data.profile} onChange={profileChange} onSave={handleProfileSave} saving={saving === "profile"} />
  }
  const content = renderContent()

  if (loadingError) return <div className="loading-screen"><CircleAlert /><h1>本地资料连接失败</h1><p>{loadingError}</p><Button className="primary-button" onClick={() => void refresh()}><RefreshCw />重新连接</Button><small>请通过 Kimi Work 预览入口启动本地控制台。</small></div>
  if (!data) return <LoadingScreen />

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand"><div className="brand-mark"><BriefcaseBusiness /></div><div><strong>BOSS 求职助手</strong><span>Career workspace</span></div></div>
        <nav className="main-nav" aria-label="工作台导航">{navItems.map((item) => <button key={item.id} className={active === item.id ? "active" : ""} onClick={() => setActive(item.id)} aria-current={active === item.id ? "page" : undefined}><item.icon /><span>{item.label}</span>{active === item.id && <ChevronRight className="nav-arrow" />}</button>)}</nav>
        <div className="sidebar-bottom">
          <div className="local-card"><div><Database /><strong>本地资料库</strong><span className="connected-dot" /></div><p>所有编辑直接写回插件资料，不创建第二份副本。</p><code>boss-career-data</code></div>
          <div className="sidebar-status"><span>自动收藏规则</span><strong className={data.profile.auto_favorite.enabled ? "on" : ""}>{data.profile.auto_favorite.enabled ? "已启用" : "已关闭"}</strong></div>
          <small className="version-label">LOCAL CONSOLE · 0.1</small>
        </div>
      </aside>
      <div className="mobile-nav"><div className="brand"><div className="brand-mark"><BriefcaseBusiness /></div><strong>求职助手</strong></div><div className="mobile-nav-scroll">{navItems.map((item) => <button key={item.id} className={active === item.id ? "active" : ""} onClick={() => setActive(item.id)}><item.icon />{item.label}</button>)}</div></div>
      <main className="main-area">
        <header className="topbar"><div><span>工作台</span><ChevronRight /><strong>{pageNames[active]}</strong></div><div className="connection-status"><span /><strong>本地资料已连接</strong><small>{data.jobs.length} 岗位 · {data.history.length} 会话</small></div></header>
        <div className="content-wrap">{content}</div>
      </main>
      <Toaster position="bottom-right" closeButton toastOptions={{ className: "app-toast" }} />
    </div>
  )
}
