import type { AppData, ChatItem, JobItem, MobileChannel, Profile, Recommendation } from "@/types"

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...options,
    headers: { "Content-Type": "application/json", ...options?.headers },
  })
  const result = await response.json()
  if (!response.ok || result.ok === false) {
    throw new Error(result.error || `请求失败（${response.status}）`)
  }
  return result
}

export async function loadData(): Promise<AppData> {
  const result = await request<{ data: AppData }>("/api/data")
  return result.data
}

export async function detectMobileChannel(): Promise<{ status: string; config: MobileChannel; devices: string[] }> {
  return request("/api/mobile/status", { method: "POST", body: "{}" })
}

export async function saveProfile(profile: Profile): Promise<Profile> {
  const result = await request<{ value: Profile }>("/api/data/profile", {
    method: "PUT",
    body: JSON.stringify(profile),
  })
  return result.value
}

export async function saveJobs(jobs: JobItem[]): Promise<JobItem[]> {
  const result = await request<{ value: JobItem[] }>("/api/data/jobs", {
    method: "PUT",
    body: JSON.stringify(jobs),
  })
  return result.value
}

export async function saveHistory(history: ChatItem[]): Promise<ChatItem[]> {
  const result = await request<{ value: ChatItem[] }>("/api/data/chat-history", {
    method: "PUT",
    body: JSON.stringify(history),
  })
  return result.value
}

export async function saveResume(name: string, value: string): Promise<string> {
  const result = await request<{ value: string }>(`/api/data/resume-library/${name}`, {
    method: "PUT",
    body: JSON.stringify(value),
  })
  return result.value
}

export async function scoreJobs(): Promise<{ count: number; recommendedCount: number; recommendations: Recommendation[] }> {
  return request("/api/score", { method: "POST", body: "{}" })
}
