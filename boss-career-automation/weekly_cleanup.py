"""Kimi Work 周任务入口：默认真实执行；手动验证可传 apply=false。"""
import json
from pathlib import Path
import subprocess
import sys


def run(ctx):
    payload = (ctx.get("input") if isinstance(ctx, dict) else getattr(ctx, "input", None)) or {}
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        raise ValueError("输入必须是 JSON 对象")
    workspace = Path(payload.get("workspacePath") or Path(__file__).resolve().parents[1]).expanduser().resolve()
    if (workspace / "boss-career-assistant").is_dir():
        workspace = workspace / "boss-career-assistant"
    apply = payload.get("apply", True)
    if not isinstance(apply, bool):
        raise ValueError("apply 必须是布尔值")
    script = workspace / "plugin" / "skills" / "boss-career-assistant" / "scripts" / "weekly_recommendation_cleanup.py"
    if not script.is_file():
        raise FileNotFoundError(f"缺少周清理脚本：{script}")
    completed = subprocess.run(
        [sys.executable, str(script), "apply" if apply else "preview", "--workspace", str(workspace)],
        cwd=str(workspace), capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=900, check=False,
    )
    try:
        report = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"周清理未返回有效报告：{(completed.stderr or completed.stdout)[-3000:]}") from exc
    artifact = {
        "ok": bool(report.get("ok")),
        "status": report.get("status", "blocked"),
        "summary": report.get("summary") or report.get("error") or "未生成清理摘要",
        "generatedAt": report.get("generatedAt"),
        "dryRun": bool(report.get("dryRun")),
        "schedule": "每周日 14:17",
        "timezone": "Asia/Shanghai",
        "firstApplyAt": report.get("firstApplyAt"),
        "nextEligibleAt": report.get("nextEligibleAt"),
        "exchangeCount": report.get("exchangeCount", 0),
        "preferenceAddedCount": report.get("preferenceAddedCount", 0),
        "historyAddedCount": report.get("historyAddedCount", 0),
        "retainedCount": report.get("retainedCount", 0),
        "removedCount": report.get("removedCount", 0),
        "error": report.get("error"),
        "reportPath": str(workspace / "boss-career-data" / "weekly-recommendation-cleanup-report.json"),
        "evidencePath": report.get("evidencePath"),
        "preserved": report.get("preserved", []),
    }
    return {"artifact": artifact}


if __name__ == "__main__":
    payload = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {"apply": False}
    print(json.dumps(run({"input": payload}), ensure_ascii=False, indent=2))
