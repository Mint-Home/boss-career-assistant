import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "skills" / "boss-career-assistant" / "scripts" / "assistant_data.py"
sys.path.insert(0, str(MODULE_PATH.parent))
SPEC = importlib.util.spec_from_file_location("assistant_data", MODULE_PATH)
assistant_data = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(assistant_data)


class AssistantDataTests(unittest.TestCase):
    def setUp(self):
        self.profile = {
            "target_roles": ["视觉设计师"],
            "target_keywords": ["品牌", "视觉"],
            "skills": ["Figma", "Photoshop"],
            "preferred_locations": ["上海"],
            "acceptable_locations": ["远程"],
            "remote_only": False,
            "min_salary_k": 15,
            "excluded_keywords": ["销售"],
            "excluded_companies": [],
            "preferred_job_pool": [{
                "company": "示例公司",
                "job_title": "视觉设计实习生",
                "interaction_type": "有交换",
                "priority": "high",
                "related_roles": ["视觉设计", "品牌设计"],
            }],
            "auto_favorite": {"minimum_score": 60},
        }
        self.job = {
            "job_id": "job-1",
            "title": "资深视觉设计师",
            "company": "示例公司",
            "hr_name": "王女士",
            "description": "负责品牌视觉，使用 Figma 和 Photoshop。",
            "location": "上海",
            "salary": "18-25K",
            "url": "https://example.invalid/job-1",
        }
        self.assessment = {
            "status": "complete",
            "skill_evidence": 20,
            "responsibilities": 20,
            "domain": 10,
            "experience": 10,
            "summary": "真实作品覆盖岗位核心职责。",
            "evidence": ["真实项目证据"],
            "gaps": [],
        }

    def test_history_changes_profile_metadata_not_score(self):
        history = [
            {"company": "示例公司", "interaction_type": "仅沟通"},
            {"company": "示例公司", "interaction_type": "有交换"},
            {"company": "示例公司", "hr_name": "王女士", "interaction_type": "有交换"},
        ]
        without_history = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        with_history = assistant_data.score_job(self.job, self.profile, history, self.assessment)
        self.assertEqual(with_history["score"], without_history["score"])
        self.assertEqual(with_history["base_score"], 96.5)
        self.assertEqual(with_history["related_role_bonus"], 4)
        self.assertEqual(with_history["score"], 100.5)
        self.assertEqual(with_history["history_bonus"], 0)
        self.assertEqual(with_history["history_evidence"], [])
        self.assertTrue(with_history["discovery_signals"])
        self.assertTrue(with_history["preference_evidence"])

    def test_company_alone_does_not_add_related_role_bonus(self):
        self.job["title"] = "运营专员"
        self.profile["target_roles"] = []
        self.profile["target_keywords"] = []
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["related_role_bonus"], 0)
        self.assertEqual(result["preference_evidence"], [])

    def test_related_role_synonym_bonus_is_lower_and_capped(self):
        self.job["title"] = "UX 设计实习生"
        self.profile["preferred_job_pool"][0]["related_roles"] = ["交互设计", "品牌设计"]
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["related_role_bonus"], 2)
        self.assertEqual(result["score"], result["base_score"] + 2)
        self.assertLessEqual(result["related_role_bonus"], 6)

    def test_synonym_match_and_semantic_skill_do_not_double_count(self):
        self.profile["target_roles"] = ["交互设计"]
        self.profile["skills"] = ["Unreal"]
        self.job["title"] = "UX 设计师"
        self.job["description"] = "使用虚幻引擎制作交互原型。"
        self.assessment["skill_evidence"] = 12
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["score_components"]["role"], 16)
        self.assertEqual(result["score_components"]["lexical_skills"], 3)
        self.assertEqual(result["score_components"]["skills"], 12)
        self.assertEqual(result["match_details"]["roles"]["synonyms"], ["交互设计"])

    def test_total_score_is_not_capped_at_100(self):
        self.job["title"] = "视觉设计实习生"
        self.profile["target_roles"] = ["视觉设计实习生"]
        self.profile["preferred_companies"] = ["示例公司"]
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["related_role_bonus"], 6)
        self.assertEqual(result["large_company_bonus"], 3)
        self.assertGreater(result["score"], 100)
        self.assertEqual(result["score"], result["base_score"] + 9)

    def test_balanced_weights_preserve_raw_diagnostics_and_weighted_components(self):
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["rule_score"], 41)
        self.assertEqual(result["semantic_score"], 60)
        self.assertEqual(result["scoring_weights"], assistant_data.DEFAULT_SCORING_WEIGHTS)
        self.assertEqual(result["weighted_score_components"], {
            "role": 15,
            "skills": 25,
            "keywords": 1.5,
            "location": 5,
            "responsibilities": 25,
            "domain": 15,
            "experience": 10,
        })
        self.assertEqual(result["base_score"], 96.5)

    def test_custom_balanced_weights_are_applied_without_changing_raw_scores(self):
        self.profile["scoring_weights"] = {
            "role": 0,
            "skills": 30,
            "keywords": 0,
            "location": 0,
            "responsibilities": 30,
            "domain": 20,
            "experience": 20,
        }
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["base_score"], 100)
        self.assertEqual(result["rule_score"], 41)
        self.assertEqual(result["semantic_score"], 60)
        self.assertEqual(result["weighted_score_components"]["skills"], 30)

    def test_scoring_weight_must_be_nonnegative_number(self):
        for invalid in (-1, "15", True, float("nan"), float("inf")):
            with self.subTest(invalid=invalid):
                self.profile["scoring_weights"] = dict(assistant_data.DEFAULT_SCORING_WEIGHTS, role=invalid)
                with self.assertRaisesRegex(ValueError, "role"):
                    assistant_data.score_job(self.job, self.profile, [], self.assessment)

    def test_scoring_weights_must_total_100(self):
        self.profile["scoring_weights"] = dict(assistant_data.DEFAULT_SCORING_WEIGHTS, role=16)
        with self.assertRaisesRegex(ValueError, "合计必须为 100"):
            assistant_data.score_job(self.job, self.profile, [], self.assessment)

    def test_scoring_weights_reject_unknown_components(self):
        self.profile["scoring_weights"] = dict(assistant_data.DEFAULT_SCORING_WEIGHTS, unknown=0)
        with self.assertRaisesRegex(ValueError, "未知评分项"):
            assistant_data.score_job(self.job, self.profile, [], self.assessment)

    def test_legacy_gaps_produce_auditable_graduated_penalty(self):
        self.assessment["gaps"] = [
            "JD 明确限定 2027 年毕业，与个人资料存在资格不匹配。",
            "核心技能尚未证实。",
            "每周出勤条件尚未由本人确认。",
            "开放世界游玩清单未提供。",
        ]
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["base_score"], 96.5)
        self.assertEqual(result["score_before_gap_penalty"], 100.5)
        self.assertEqual(result["gap_penalty"], 15)
        self.assertEqual(result["score"], 85.5)
        self.assertEqual(result["score_components"]["gap_penalty"], -15)
        self.assertEqual([item["severity"] for item in result["gap_penalty_details"]], ["critical", "major", "unconfirmed", "minor"])
        self.assertTrue(any("缺口扣分 -15" in reason for reason in result["reasons"]))
        self.assertEqual(assistant_data.GAP_SCORING.classify_legacy_gap("毕业资格需本人确认。")[0], "unconfirmed")

    def test_explicit_gap_assessment_overrides_legacy_text(self):
        self.assessment["gaps"] = ["这段旧文本包含不匹配，但不应覆盖新的逐条审核。"]
        self.assessment["gap_assessments"] = [{
            "gap": "未证实交互 SDK 经验",
            "requirement": "JD 要求交互 SDK 经验",
            "severity": "major",
            "rationale": "主简历和项目库均没有该工具链证据",
        }]
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["gap_penalty"], 4)
        self.assertEqual(result["gap_penalty_details"][0]["source"], "explicit_gap_assessment")
        self.assertEqual(result["score"], 96.5)

    def test_gap_penalty_is_deduplicated_and_capped(self):
        self.assessment["gap_assessments"] = [
            {"gap": gap, "requirement": "明确资格", "severity": "critical", "rationale": "个人资料与要求冲突"}
            for gap in ["资格冲突 A", "资格冲突 A", "资格冲突 B", "资格冲突 C"]
        ]
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["gap_penalty_raw"], 24)
        self.assertEqual(result["gap_penalty"], 20)
        self.assertEqual([item["score"] for item in result["gap_penalty_details"]], [8, 8, 4])
        self.assertEqual(result["score"], 80.5)

    def test_gap_penalty_requires_complete_semantic_assessment(self):
        incomplete = dict(self.assessment, status="draft", gaps=["明确资格不匹配"])
        result = assistant_data.score_job(self.job, self.profile, [], incomplete)
        self.assertEqual(result["gap_penalty"], 0)
        self.assertEqual(result["gap_penalty_details"], [])
        self.assertFalse(result["recommended"])

    def test_invalid_explicit_gap_assessment_is_rejected(self):
        self.assessment["gap_assessments"] = [{
            "gap": "缺口", "requirement": "要求", "severity": "severe", "rationale": "原因",
        }]
        with self.assertRaisesRegex(ValueError, "severity"):
            assistant_data.score_job(self.job, self.profile, [], self.assessment)

    def test_missing_semantic_assessment_blocks_recommendation(self):
        result = assistant_data.score_job(self.job, self.profile, [], None)
        self.assertEqual(result["semantic_status"], "missing")
        self.assertFalse(result["recommended"])

    def test_non_intern_salary_floor_blocks_only_jobs_below_threshold(self):
        self.profile["min_salary_k"] = None
        self.profile["salary_policy"] = {"non_intern_min_salary_k": 10, "internship_exempt": True}
        self.job["salary"] = "5-8K"
        blocked = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertFalse(blocked["eligible"])
        self.assertFalse(blocked["recommended"])
        self.assertIn("非实习岗位薪资上限 8K 低于 10K 投递下限", blocked["ineligible_reasons"])

        self.job["salary"] = "8-12K"
        allowed = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertTrue(allowed["eligible"])

        self.job["title"] = "视觉设计实习生"
        self.job["salary"] = "5-8K"
        internship = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertTrue(internship["eligible"])
        self.assertTrue(internship["is_internship"])

    def test_non_intern_salary_floor_does_not_guess_unknown_salary(self):
        self.profile["min_salary_k"] = None
        self.profile["salary_policy"] = {"non_intern_min_salary_k": 10}
        self.job["salary"] = "面议"
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertTrue(result["eligible"])

    def test_excluded_keyword_blocks_recommendation(self):
        self.job["description"] += " 此岗位包含销售职责。"
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertFalse(result["eligible"])
        self.assertFalse(result["recommended"])

    def test_init_preserves_existing_private_data(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            first = assistant_data.init_data(workspace)
            master = workspace / "boss-career-data" / "resume-library" / "master.md"
            master.write_text("真实简历", encoding="utf-8")
            second = assistant_data.init_data(workspace)
            self.assertTrue(first["created"])
            self.assertIn(str(master), second["preserved"])
            self.assertEqual(master.read_text(encoding="utf-8"), "真实简历")

    def test_score_command_writes_recommendations(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            root = workspace / "boss-career-data"
            (root / "profile.json").write_text(json.dumps(self.profile, ensure_ascii=False), encoding="utf-8")
            (root / "jobs.json").write_text(json.dumps([self.job], ensure_ascii=False), encoding="utf-8")
            (root / "semantic-analysis.json").write_text(json.dumps({"job-1": self.assessment}, ensure_ascii=False), encoding="utf-8")
            result = assistant_data.score_jobs(workspace, None, None)
            self.assertEqual(result["count"], 1)
            self.assertEqual(result["semanticCompleteCount"], 1)
            self.assertTrue((root / "recommendations.json").exists())

    def test_discovery_combines_profile_and_expected_feed_without_pool_search(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            root = workspace / "boss-career-data"
            (root / "profile.json").write_text(json.dumps(self.profile, ensure_ascii=False), encoding="utf-8")
            result = assistant_data.discovery_plan(workspace)
            self.assertEqual(result["preferredJobPoolCount"], 1)
            self.assertEqual(result["candidateSource"], "profile_roles_and_boss_expected_recommendations")
            self.assertFalse(result["preferredPoolInfluencesDiscovery"])
            self.assertTrue(result["expectedJobRecommendationEnabled"])
            self.assertEqual(result["totalSearches"], 2)
            self.assertEqual(result["locationScope"], "nationwide_keyword_search_plus_account_recommendations")
            self.assertFalse(result["cityFilterAtSearch"])
            self.assertTrue(result["cityScoringAfterJobDetail"])
            self.assertEqual(result["searches"][0]["query"], "视觉设计师")
            self.assertIsNone(result["searches"][0]["city"])
            self.assertEqual(result["searches"][0]["locationScope"], "nationwide")
            self.assertIsNone(result["searches"][1]["query"])
            self.assertTrue(result["searches"][1]["keywordless"])
            self.assertEqual(result["searches"][1]["roleSource"], "boss_expected_job_recommendations")
            self.assertEqual([item["role"] for item in result["associationDirections"]], ["视觉设计", "品牌设计"])
            self.assertTrue(all("不生成搜索方向" in item["used_for"] for item in result["associationDirections"]))
            self.assertTrue((root / "discovery-plan.json").exists())

    def test_discovery_batches_and_wraps_without_losing_queue(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            root = workspace / "boss-career-data"
            self.profile["candidate_discovery"] = {
                "source": "profile_roles_and_boss_expected_recommendations",
                "preferred_job_pool_affects_scope": False,
                "expected_job_recommendations": {"enabled": True, "keywordless": True},
                "location_scope": "nationwide_keyword_search_plus_account_recommendations",
                "city_filter_at_search": False,
                "search_offset": 1,
                "max_searches_per_run": 2,
            }
            (root / "profile.json").write_text(json.dumps(self.profile, ensure_ascii=False), encoding="utf-8")
            result = assistant_data.discovery_plan(workspace)
            self.assertEqual(len(result["searches"]), 1)
            self.assertEqual(result["nextSearchOffset"], 0)
            self.assertFalse(result["hasMore"])
            self.assertEqual(len(result["searchQueue"]), 2)

    def test_acceptable_location_has_equal_configurable_weight(self):
        self.profile["preferred_locations"] = []
        self.profile["acceptable_locations"] = ["上海"]
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["score_components"]["location"], 10)

    def test_large_company_bonus_requires_complete_semantic_assessment(self):
        self.profile["preferred_companies"] = ["示例集团"]
        self.profile["preferred_job_pool"] = []
        self.job["company"] = "示例集团上海分公司"
        complete = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        missing = assistant_data.score_job(self.job, self.profile, [], None)
        self.assertEqual(complete["large_company_bonus"], 3)
        self.assertEqual(complete["score"], complete["base_score"] + 3)
        self.assertTrue(complete["large_company_evidence"])
        self.assertEqual(missing["large_company_bonus"], 0)
        self.assertEqual(missing["large_company_evidence"], [])

    def test_shortlist_does_not_penalize_senior_title_words(self):
        first = dict(self.job, experience="1-3年", queries=["视觉设计"])
        second = dict(self.job, job_id="job-2", title="视觉设计师", experience="1-3年", queries=["视觉设计"])
        _, shortlist = assistant_data.build_shortlist([first, second], self.profile, [], per_query=0, limit=2)
        self.assertEqual(len(shortlist), 2)
        self.assertEqual([job["shortlist_experience_penalty"] for job in shortlist], [0, 0])
        self.assertEqual(shortlist[0]["shortlist_priority"], shortlist[1]["shortlist_priority"])

    def test_excluded_headhunter_aliases_block_scoring(self):
        self.profile["excluded_companies"] = ["TekSystem", "Michael Page", "位来小猎", "猎头"]
        for company in ("TEKsystems", "MichaelPage", "位来小猎（上海）", "某某猎头公司"):
            with self.subTest(company=company):
                self.job["company"] = company
                result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
                self.assertFalse(result["eligible"])
                self.assertFalse(result["recommended"])
                self.assertTrue(any("命中排除公司" in reason for reason in result["ineligible_reasons"]))

    def test_shortlist_excludes_headhunters_before_detail_selection(self):
        self.profile["excluded_companies"] = ["TekSystem", "Michael Page", "位来小猎", "猎头"]
        excluded = dict(self.job, company="TEKsystems", queries=["视觉设计"])
        direct = dict(self.job, job_id="job-2", company="直接招聘公司", queries=["视觉设计"])
        listings, shortlist = assistant_data.build_shortlist(
            [excluded, direct], self.profile, [], per_query=1, limit=2
        )
        self.assertEqual([job["job_id"] for job in shortlist], ["job-2"])
        excluded_listing = next(job for job in listings if job["job_id"] == "job-1")
        self.assertTrue(excluded_listing["shortlist_excluded"])
        self.assertEqual(excluded_listing["shortlist_company_exclusions"], ["TekSystem"])
        self.assertEqual(excluded_listing["shortlist_exclusion_reasons"], ["命中排除公司：TekSystem"])

    def test_preferred_resume_queue_waits_for_jd_and_detects_existing_output(self):
        self.profile["portfolio_links"] = {
            "技术类岗位（含游戏公司）": "https://design.example.com/",
            "游戏公司非技术岗位": "https://games.example.com/",
            "非游戏公司设计类岗位": "https://design.example.com/",
        }
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            root = workspace / "boss-career-data"
            (root / "profile.json").write_text(json.dumps(self.profile, ensure_ascii=False), encoding="utf-8")
            (root / "resume-library" / "master.md").write_text("真实主简历", encoding="utf-8")
            (root / "resume-library" / "projects.md").write_text("真实项目素材", encoding="utf-8")
            (root / "jobs.json").write_text("[]", encoding="utf-8")
            missing = assistant_data.preferred_resume_queue(workspace)
            self.assertEqual(missing["needsJobDetailCount"], 1)
            self.assertEqual(missing["queue"][0]["status"], "needs_job_detail")
            job = dict(self.job, title="视觉设计实习生", description="完整 JD")
            (root / "jobs.json").write_text(json.dumps([job], ensure_ascii=False), encoding="utf-8")
            ready = assistant_data.preferred_resume_queue(workspace)
            self.assertEqual(ready["readyCount"], 1)
            output_dir = Path(ready["queue"][0]["output_dir"])
            output_dir.mkdir(parents=True)
            (output_dir / "定制简历.docx").write_bytes(b"existing")
            completed = assistant_data.preferred_resume_queue(workspace)
            self.assertEqual(completed["alreadyGeneratedCount"], 1)

    def test_title_middle_dot_variants_match_game_planning_role(self):
        self.profile["target_roles"] = ["游戏策划"]
        self.profile["target_keywords"] = []
        self.profile["preferred_job_pool"] = []
        for separator in ("·", "•", "・", "･"):
            with self.subTest(separator=separator):
                self.job["title"] = f"游戏{separator}策划实习生（AI+游戏）"
                result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
                self.assertEqual(result["match_details"]["roles"]["exact"], ["游戏策划"])
                self.assertEqual(result["score_components"]["role"], 20)

    def test_target_ai_game_planning_job_matches_general_role_family(self):
        self.profile["target_roles"] = ["Unity", "游戏策划"]
        self.profile["target_keywords"] = ["AI", "大模型", "人机交互"]
        self.profile["skills"] = ["AI"]
        self.profile["preferred_job_pool"] = []
        self.job.update({
            "title": "游戏·策划实习生（AI+游戏）",
            "description": "参与 AI＋游戏创意、头脑风暴与大模型、人机交互方向探索。",
        })
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["match_details"]["roles"]["exact"], ["游戏策划"])
        self.assertEqual(result["match_details"]["keywords"]["exact"], ["AI", "大模型", "人机交互"])
        self.assertEqual(result["score_components"]["role"], 20)
        self.assertEqual(result["score_components"]["keywords"], 4.5)

    def test_ai_and_large_model_keywords_count_once_each(self):
        self.profile["target_keywords"] = ["AI", "大模型", "AI产品"]
        self.job["description"] = "AI AI 大模型 大模型，重复出现不重复计分。"
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["match_details"]["keywords"]["exact"], ["AI", "大模型"])
        self.assertEqual(result["score_components"]["keywords"], 3)

    def test_ai_product_keyword_behavior_is_preserved(self):
        self.profile["target_keywords"] = ["AI产品"]
        self.job["description"] = "负责 AI产品 的需求分析与方案验证。"
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["match_details"]["keywords"]["exact"], ["AI产品"])
        self.assertEqual(result["match_details"]["keywords"]["synonyms"], [])
        self.assertEqual(result["score_components"]["keywords"], 1.5)

    def test_title_keyword_fallback_defaults_to_target_keywords(self):
        self.profile["target_roles"] = []
        self.profile["target_keywords"] = ["AI产品"]
        self.job["title"] = "AI产品经理（校招）"
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["score_components"]["role"], 10)

    def test_general_ai_keywords_do_not_count_as_role_direction_when_separated(self):
        self.profile["target_roles"] = []
        self.profile["target_keywords"] = ["AI", "大模型"]
        self.profile["target_title_keywords"] = ["AI产品"]
        self.job["title"] = "AI 创作者"
        self.job["description"] = "使用 AI 与大模型进行内容创作。"
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["score_components"]["role"], 0)
        self.assertEqual(result["score_components"]["keywords"], 3)

    def test_general_keywords_do_not_create_discovery_directions(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            root = workspace / "boss-career-data"
            self.profile["target_roles"] = ["游戏策划"]
            self.profile["target_keywords"] = ["AI产品", "AI", "大模型"]
            (root / "profile.json").write_text(json.dumps(self.profile, ensure_ascii=False), encoding="utf-8")
            result = assistant_data.discovery_plan(workspace)
            self.assertFalse(result["searchQueue"][0]["keywordless"])
            self.assertEqual([item["query"] for item in result["searchQueue"]], ["游戏策划", None])
            self.assertEqual(result["roleCount"], 1)

    def test_general_game_planning_adds_exactly_one_discovery_direction(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            root = workspace / "boss-career-data"
            self.profile["target_roles"] = ["Unity"]
            self.profile["target_keywords"] = ["AI产品", "AI", "大模型"]
            (root / "profile.json").write_text(json.dumps(self.profile, ensure_ascii=False), encoding="utf-8")
            before = assistant_data.discovery_plan(workspace)
            self.profile["target_roles"].append("游戏策划")
            (root / "profile.json").write_text(json.dumps(self.profile, ensure_ascii=False), encoding="utf-8")
            after = assistant_data.discovery_plan(workspace)
            self.assertEqual(after["totalSearches"] - before["totalSearches"], 1)
            self.assertEqual([item["query"] for item in after["searchQueue"]], ["Unity", "游戏策划", None])

    def test_technical_planning_and_3d_content_roles_match_exactly(self):
        cases = (
            ("技术策划", "AI游戏产品 技术策划"),
            ("3D内容生产", "AI 3D 内容生产实习生(A136257)"),
        )
        for role, title in cases:
            with self.subTest(role=role):
                self.profile["target_roles"] = [role]
                self.job["title"] = title
                result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
                self.assertEqual(result["match_details"]["roles"]["exact"], [role])
                self.assertEqual(result["score_components"]["role"], 20)

    def test_general_data_strategy_product_manager_maps_to_ai_data_strategy_synonym(self):
        self.profile["target_roles"] = ["AI数据策略"]
        self.job["title"] = "通用数据策略产品经理（创作/知识/情感）"
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["match_details"]["roles"]["exact"], [])
        self.assertEqual(result["match_details"]["roles"]["synonyms"], ["AI数据策略"])
        self.assertEqual(result["score_components"]["role"], 16)

    def test_ai_data_strategy_does_not_match_generic_product_manager(self):
        self.profile["target_roles"] = ["AI数据策略"]
        self.job["title"] = "AI产品经理"
        result = assistant_data.score_job(self.job, self.profile, [], self.assessment)
        self.assertEqual(result["match_details"]["roles"], {"exact": [], "synonyms": []})
        self.assertEqual(result["score_components"]["role"], 0)

    def test_three_new_role_families_add_exactly_three_discovery_directions(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            assistant_data.init_data(workspace)
            root = workspace / "boss-career-data"
            self.profile["target_roles"] = ["Unity"]
            (root / "profile.json").write_text(json.dumps(self.profile, ensure_ascii=False), encoding="utf-8")
            before = assistant_data.discovery_plan(workspace)
            new_roles = ["技术策划", "3D内容生产", "AI数据策略"]
            self.profile["target_roles"].extend(new_roles)
            (root / "profile.json").write_text(json.dumps(self.profile, ensure_ascii=False), encoding="utf-8")
            after = assistant_data.discovery_plan(workspace)
            self.assertEqual(after["totalSearches"] - before["totalSearches"], 3)
            self.assertEqual([item["query"] for item in after["searchQueue"]], ["Unity", *new_roles, None])

    def test_save_json_preserves_previous_file_when_serialization_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "state.json"
            assistant_data.save_json(target, {"ok": True})
            with self.assertRaises(TypeError):
                assistant_data.save_json(target, {"invalid": {1, 2}})
            self.assertEqual(assistant_data.load_json(target), {"ok": True})
            self.assertEqual(list(Path(directory).glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
