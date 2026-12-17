export type InteractionType = "仅沟通" | "有交换"

export interface PreferredJob {
  company: string
  job_title: string
  job_id?: string | null
  location?: string
  interaction_type: InteractionType
  priority: "high" | "normal" | "low"
  role_family: string
  related_roles: string[]
  related_keywords: string[]
  source: string
  note?: string
}

export interface Profile {
  target_roles: string[]
  target_keywords: string[]
  skills: string[]
  preferred_locations: string[]
  acceptable_locations: string[]
  remote_only: boolean
  min_salary_k: number | null
  experience_years: number | null
  excluded_keywords: string[]
  excluded_companies: string[]
  job_search_status: string[]
  graduation_profile: string
  salary_references: Record<string, string>
  portfolio_links: Record<string, string>
  preferred_companies: string[]
  discovered_role_families: Array<{
    family: string
    source: string
    examples: string[]
    note: string
  }>
  research_interests: string[]
  overseas_assignment: string[]
  english_working_language: boolean
  career_focus: string
  chat_history_discovery: Record<InteractionType, {
    priority: "high" | "normal" | "low"
    include_in_preferred_job_pool: boolean
    expand_related_roles: boolean
  }>
  candidate_discovery: {
    source: "profile_roles_and_boss_expected_recommendations"
    preferred_job_pool_affects_scope: false
    expected_job_recommendations: {
      enabled: true
      keywordless: true
      expected_jobs: "read_all_from_account"
    }
    location_scope: "nationwide_keyword_search_plus_account_recommendations"
    city_filter_at_search: false
    search_offset: number
    max_searches_per_run: number
    keyword_expansion: boolean
    shortlist_per_query: number
    detail_limit: number
  }
  large_company_scoring: {
    enabled: boolean
    bonus: number
    max_bonus: number
    companies_source: "preferred_companies"
    requires_complete_semantic_assessment: true
  }
  related_role_scoring: {
    enabled: boolean
    max_bonus: number
    source_job_exact: number
    related_role_exact: number
    related_role_synonym: number
  }
  preferred_job_pool: PreferredJob[]
  auto_favorite: {
    enabled: boolean
    minimum_score: number
    batch_limit: number
  }
}

export interface ChatItem {
  company: string
  hr_name: string
  hr_title: string
  interaction_type: InteractionType
  updated_at: string
  job_id: string | null
  job_title?: string
}

export type JobChannel = "pc_web" | "mobile_app"

export interface JobItem {
  job_id?: string | null
  title: string
  company: string
  description?: string
  location?: string
  salary?: string
  hr_name?: string
  url?: string
  channel?: JobChannel
  channels?: JobChannel[]
  source?: string
  sources?: string[]
  queries?: string[]
  expected_job?: string
  collected?: boolean | null
  applied?: boolean | null
}

export interface MobileChannel {
  enabled: boolean
  channel: "mobile_app"
  transport: "adb_uiautomator"
  readOnly: true
  status: "connected" | "disabled" | "adb_not_found" | "waiting_for_device" | "device_selection_required" | "needs_user_action" | "capture_failed" | "connection_error"
  lastCheckedAt?: string | null
  lastCaptureAt?: string | null
  lastImportAt?: string | null
  lastImportCount?: number
  lastError?: string | null
}

export interface SemanticAnalysis {
  status: "complete"
  skill_evidence: number
  responsibilities: number
  domain: number
  experience: number
  summary: string
  evidence: string[]
  gaps: string[]
  resume_sources: string[]
}

export interface Recommendation {
  job_id?: string | null
  title: string
  company: string
  hr_name?: string
  url?: string
  location?: string
  channel?: JobChannel
  channels?: JobChannel[]
  source?: string
  sources?: string[]
  queries?: string[]
  expected_job?: string
  eligible: boolean
  ineligible_reasons: string[]
  rule_score: number
  semantic_score: number
  base_score: number
  related_role_bonus: number
  large_company_bonus?: number
  score: number
  recommended: boolean
  semantic_status: "complete" | "missing"
  score_components: {
    role: number
    lexical_skills: number
    semantic_skill_evidence: number
    skills: number
    keywords: number
    location: number
    responsibilities: number
    domain: number
    experience: number
  }
  match_details: {
    roles: { exact: string[]; synonyms: string[] }
    skills: { exact: string[]; synonyms: string[] }
    keywords: { exact: string[]; synonyms: string[] }
  }
  matched_skills: string[]
  matched_keywords: string[]
  semantic_analysis: SemanticAnalysis | null
  discovery_signals: Array<{
    scope: "company" | "hr"
    interaction_type: InteractionType
    company: string
    hr_name?: string
    job_title?: string
    updated_at?: string
    used_for: string
  }>
  preference_evidence: Array<{
    source_company: string
    source_job_title: string
    role_family?: string
    interaction_type: InteractionType
    matched_role: string
    match_type: "source_exact" | "exact" | "synonym"
    score: number
  }>
  reasons: string[]
  already_collected: boolean
  already_applied: boolean | null
}

export interface AppData {
  profile: Profile
  history: ChatItem[]
  jobs: JobItem[]
  recommendations: Recommendation[]
  resumes: Record<"master" | "projects" | "source-notes", string>
  mobileChannel: MobileChannel
}

export type Workspace = "overview" | "preferences" | "jobs" | "history" | "resume" | "rules"
