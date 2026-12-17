import path from "path"
import { promises as fs } from "fs"
import { spawn } from "child_process"
import react from "@vitejs/plugin-react"
import { defineConfig, type Plugin } from "vite"
import { inspectAttr } from "kimi-plugin-inspect-react"
import type { IncomingMessage, ServerResponse } from "http"

const workspaceRoot = path.resolve(__dirname, "..")
const dataRoot = path.join(workspaceRoot, "boss-career-data")
const pluginScripts = path.join(
  workspaceRoot,
  "plugin",
  "skills",
  "boss-career-assistant",
  "scripts",
)
const scoreScript = path.join(pluginScripts, "assistant_data.py")
const mobileScript = path.join(pluginScripts, "boss_mobile.py")
const resumeFiles: Record<string, string> = {
  master: "master.md",
  projects: "projects.md",
  "source-notes": "source-notes.md",
}

function sendJson(response: ServerResponse, status: number, value: unknown) {
  response.statusCode = status
  response.setHeader("Content-Type", "application/json; charset=utf-8")
  response.setHeader("Cache-Control", "no-store")
  response.end(JSON.stringify(value))
}

async function readJson(filePath: string) {
  return JSON.parse(await fs.readFile(filePath, "utf8"))
}

async function readBody(request: IncomingMessage) {
  let body = ""
  for await (const chunk of request) {
    body += chunk
    if (Buffer.byteLength(body, "utf8") > 3_000_000) {
      throw new Error("请求内容超过 3 MB 限制")
    }
  }
  return body ? JSON.parse(body) : null
}

function cleanStringList(value: unknown) {
  if (!Array.isArray(value)) return []
  return [...new Set(value.map((item) => String(item).trim()).filter(Boolean))]
}

function validateProfile(value: unknown) {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("求职偏好必须是 JSON 对象")
  }
  const profile = value as Record<string, unknown>
  for (const key of ["target_roles", "target_keywords", "skills", "preferred_locations", "acceptable_locations", "excluded_keywords", "excluded_companies", "preferred_companies", "research_interests", "overseas_assignment"]) {
    if (!Array.isArray(profile[key])) throw new Error(`${key} 必须是数组`)
    profile[key] = cleanStringList(profile[key])
  }
  const favorite = profile.auto_favorite as Record<string, unknown> | undefined
  const discovery = profile.chat_history_discovery as Record<string, unknown> | undefined
  if (!favorite || typeof favorite !== "object") throw new Error("缺少自动收藏规则")
  const minimumScore = Number(favorite.minimum_score)
  const batchLimit = Number(favorite.batch_limit)
  favorite.enabled = Boolean(favorite.enabled)
  favorite.minimum_score = minimumScore
  favorite.batch_limit = batchLimit
  if (!Number.isFinite(minimumScore) || minimumScore < 0 || minimumScore > 100) {
    throw new Error("收藏分数线必须在 0–100 之间")
  }
  if (!Number.isInteger(batchLimit) || batchLimit < 1 || batchLimit > 50) {
    throw new Error("单批上限必须是 1–50 的整数")
  }
  if (!discovery || typeof discovery !== "object") throw new Error("缺少聊天历史画像规则")
  for (const kind of ["仅沟通", "有交换"]) {
    const rule = discovery[kind] as Record<string, unknown> | undefined
    if (!rule || !["high", "normal", "low"].includes(String(rule.priority))) {
      throw new Error(`${kind}的画像优先级配置无效`)
    }
    rule.include_in_preferred_job_pool = Boolean(rule.include_in_preferred_job_pool)
    rule.expand_related_roles = Boolean(rule.expand_related_roles)
  }
  const candidate = profile.candidate_discovery as Record<string, unknown> | undefined
  if (!candidate || candidate.source !== "profile_roles_and_boss_expected_recommendations" || candidate.preferred_job_pool_affects_scope !== false) {
    throw new Error("候选范围必须由 Profile 与 BOSS 期望岗位纯推荐驱动，偏好池不得扩展搜索")
  }
  if (candidate.location_scope !== "nationwide_keyword_search_plus_account_recommendations" || candidate.city_filter_at_search !== false) {
    throw new Error("岗位必须在全国范围搜索，城市只能在读取具体岗位后参与加权")
  }
  const expected = candidate.expected_job_recommendations as Record<string, unknown> | undefined
  if (!expected || expected.enabled !== true || expected.keywordless !== true) {
    throw new Error("必须启用账号全部期望岗位的无关键词纯推荐")
  }
  const searchOffset = Number(candidate.search_offset)
  const maxSearches = Number(candidate.max_searches_per_run)
  if (!Number.isInteger(searchOffset) || searchOffset < 0) throw new Error("搜索起点必须是大于等于 0 的整数")
  if (!Number.isInteger(maxSearches) || maxSearches < 1 || maxSearches > 100) throw new Error("单轮搜索数必须是 1–100 的整数")
  candidate.search_offset = searchOffset
  candidate.max_searches_per_run = maxSearches
  candidate.keyword_expansion = Boolean(candidate.keyword_expansion)
  const related = profile.related_role_scoring as Record<string, unknown> | undefined
  if (!related || typeof related !== "object") throw new Error("缺少关联岗位加权规则")
  related.enabled = Boolean(related.enabled)
  for (const key of ["max_bonus", "source_job_exact", "related_role_exact", "related_role_synonym"]) {
    const value = Number(related[key])
    if (!Number.isFinite(value) || value < 0 || value > 20) throw new Error(`${key} 必须在 0–20 之间`)
    related[key] = value
  }
  const company = profile.large_company_scoring as Record<string, unknown> | undefined
  if (!company || typeof company !== "object") throw new Error("缺少大厂／意向公司加权规则")
  company.enabled = Boolean(company.enabled)
  company.requires_complete_semantic_assessment = true
  for (const key of ["bonus", "max_bonus"]) {
    const value = Number(company[key])
    if (!Number.isFinite(value) || value < 0 || value > 20) throw new Error(`${key} 必须在 0–20 之间`)
    company[key] = value
  }
  if (!Array.isArray(profile.preferred_job_pool)) throw new Error("偏好岗位池必须是数组")
  return profile
}

function validateObjectArray(value: unknown, label: string) {
  if (!Array.isArray(value) || value.some((item) => !item || typeof item !== "object" || Array.isArray(item))) {
    throw new Error(`${label}必须是 JSON 对象数组`)
  }
  return value
}

async function atomicWrite(filePath: string, content: string) {
  const temporary = `${filePath}.${process.pid}.${Date.now()}.tmp`
  await fs.writeFile(temporary, content, "utf8")
  await fs.rename(temporary, filePath)
}

async function readAllData() {
  const [profile, history, jobs, recommendations, mobileChannel] = await Promise.all([
    readJson(path.join(dataRoot, "profile.json")),
    readJson(path.join(dataRoot, "chat-history.json")),
    readJson(path.join(dataRoot, "jobs.json")),
    readJson(path.join(dataRoot, "recommendations.json")),
    readJson(path.join(dataRoot, "mobile-channel.json")).catch(() => ({
      enabled: true, channel: "mobile_app", transport: "adb_uiautomator", readOnly: true,
      status: "waiting_for_device", lastCaptureAt: null, lastImportAt: null, lastImportCount: 0, lastError: null,
    })),
  ])
  const resumes: Record<string, string> = {}
  for (const [key, filename] of Object.entries(resumeFiles)) {
    resumes[key] = await fs.readFile(path.join(dataRoot, "resume-library", filename), "utf8")
  }
  return { profile, history, jobs, recommendations, resumes, mobileChannel }
}

function runPython(script: string, command: string): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const child = spawn(process.env.PYTHON || (process.platform === "win32" ? "python" : "python3"), [script, command, "--workspace", workspaceRoot], {
      cwd: workspaceRoot,
      windowsHide: true,
      shell: false,
    })
    let stdout = ""
    let stderr = ""
    child.stdout.on("data", (chunk) => { stdout += chunk })
    child.stderr.on("data", (chunk) => { stderr += chunk })
    child.on("error", reject)
    child.on("close", (code) => {
      if (code !== 0) {
        reject(new Error(stderr.trim() || `本地脚本退出，代码 ${code}`))
        return
      }
      try {
        resolve(JSON.parse(stdout))
      } catch {
        reject(new Error("本地脚本返回了无法解析的结果"))
      }
    })
  })
}

function localDataApi(): Plugin {
  return {
    name: "boss-career-local-data-api",
    configureServer(server) {
      server.middlewares.use(async (request, response, next) => {
        const pathname = new URL(request.url || "/", "http://localhost").pathname
        if (!pathname.startsWith("/api/")) return next()
        if (request.headers.origin && !/^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(request.headers.origin)) {
          return sendJson(response, 403, { ok: false, error: "仅允许本地页面访问" })
        }
        try {
          if (pathname === "/api/data" && request.method === "GET") {
            return sendJson(response, 200, { ok: true, data: await readAllData() })
          }
          if (pathname === "/api/score" && request.method === "POST") {
            return sendJson(response, 200, await runPython(scoreScript, "score"))
          }
          if (pathname === "/api/mobile/status" && request.method === "POST") {
            return sendJson(response, 200, await runPython(mobileScript, "status"))
          }
          if (request.method === "PUT") {
            const body = await readBody(request)
            if (pathname === "/api/data/profile") {
              const value = validateProfile(body)
              await atomicWrite(path.join(dataRoot, "profile.json"), `${JSON.stringify(value, null, 2)}\n`)
              return sendJson(response, 200, { ok: true, value })
            }
            if (pathname === "/api/data/chat-history" || pathname === "/api/data/jobs") {
              const isJobs = pathname.endsWith("/jobs")
              const value = validateObjectArray(body, isJobs ? "岗位数据" : "聊天历史")
              await atomicWrite(path.join(dataRoot, isJobs ? "jobs.json" : "chat-history.json"), `${JSON.stringify(value, null, 2)}\n`)
              return sendJson(response, 200, { ok: true, value })
            }
            const resumeMatch = pathname.match(/^\/api\/data\/resume-library\/(master|projects|source-notes)$/)
            if (resumeMatch) {
              if (typeof body !== "string" || Buffer.byteLength(body, "utf8") > 1_000_000) {
                throw new Error("文档必须是 1 MB 以内的文本")
              }
              const filename = resumeFiles[resumeMatch[1]]
              await atomicWrite(path.join(dataRoot, "resume-library", filename), body)
              return sendJson(response, 200, { ok: true, value: body })
            }
          }
          return sendJson(response, 404, { ok: false, error: "接口不存在" })
        } catch (error) {
          const message = error instanceof Error ? error.message : "本地数据操作失败"
          return sendJson(response, 400, { ok: false, error: message })
        }
      })
    },
  }
}

export default defineConfig({
  base: "./",
  plugins: [inspectAttr(), react(), localDataApi()],
  server: { port: 3000 },
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
})
