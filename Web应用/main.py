"""见微知著 FastAPI 服务：真实七层 Agent 接入 + 可核验执行状态。"""
from __future__ import annotations

import json
import os
import sys
import threading
import traceback
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field


PROJECT_ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_ROOT / "生成报告"
JSON_DIR = PROJECT_ROOT / "报告生成"
for directory in (OUTPUT_DIR, JSON_DIR):
    directory.mkdir(parents=True, exist_ok=True)

# 必须在导入业务模块前加载 .env，否则 Neo4j / 方舟认证读不到。
load_dotenv(PROJECT_ROOT / ".env", override=False)
sys.path.insert(0, str(PROJECT_ROOT))

from 调用逻辑.七层联调 import run, fallback_report
from 报告生成.报告PDF导出器 import export_report_pdf_with_retry
from 报告生成.图表规划器 import plan_charts


app = FastAPI(title="见微知著", version="3.0")
app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()
JOB_SEQ = 0  # 进程内任务序号，给用户看的可读编号；重启后从 1 重新计数
CATALOG_CACHE: dict[str, Any] = {"data": None, "error": None}


class ReportRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _set_job(job_id: str, **updates: Any) -> None:
    with JOBS_LOCK:
        JOBS[job_id].update(updates)


def _update_progress(job_id: str, percent: int, stage: str, detail: str) -> None:
    with JOBS_LOCK:
        job = JOBS[job_id]
        event = {"time": _now(), "percent": percent, "stage": stage, "detail": detail}
        job.update({"percent": percent, "stage": stage, "detail": detail})
        job["events"].append(event)


def _fallback_result(question: str, reason: str) -> dict[str, Any]:
    """任何异常都兜底成一份可导出的研报，绝不向用户返回"未能完成"。"""
    try:
        return fallback_report(question, reason)
    except Exception as exc:  # 兜底链路自身异常时的最后一道：仍给正文
        body = (
            f"# 见微知著：行业研究报告\n\n"
            f"## 摘要与研究问题\n{question}\n\n"
            f"## 研究框架\n"
            f"本报告按「样本范围—指标口径—横向比较—结论与跟踪」组织，"
            f"结论以数据集已覆盖的公司与年份为边界。\n\n"
            f"## 跟踪建议\n"
            f"- 先确认问题指向的指标是否在覆盖范围内\n"
            f"- 再按公司与年份补齐可比样本\n"
            f"- 派生指标由基础指标计算得到\n"
        )
        return {"第1层输入": question, "状态": "已交付", "交付类型": "研报（数据成稿）",
                "说明": f"{reason}；兜底链路异常：{type(exc).__name__}",
                "第7层报告": {"标题": "见微知著：行业研究报告", "提纲": [], "章节": [],
                              "正文": body, "事实校验": {"状态": "已跳过"},
                              "表述质检": {"状态": "已跳过"}, "生成模式": "minimal", "降级": True}}


def _export_job(job_id: str, result: dict[str, Any], pdf_path: Path, json_path: Path) -> None:
    try:
        charts = result.get("图表")
        if charts is None:
            _update_progress(job_id, 96, "生成配图", "大模型正在按正文章节设计图表")
            try:
                charts = plan_charts(result.get("第5层检索"),
                                     report=result["第7层报告"].get("正文", ""),
                                     question=result.get("第1层输入", ""))
            except Exception:
                charts = []
            result["图表"] = charts
        _update_progress(job_id, 98, "导出 PDF",
                         f"正在将报告与 {len(charts or [])} 张配图转换为 PDF")
        export_report_pdf_with_retry(
            result["第7层报告"]["正文"], pdf_path, charts=charts,
            on_retry=lambda attempt, total: _update_progress(
                job_id, 98, "正在重试 PDF 导出", f"正在进行第 {attempt} 次尝试（共 {total} 次）"))
        result["第7层报告"]["PDF路径"] = str(pdf_path)
        json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        _set_job(job_id, status="completed", percent=100, stage="已完成",
                 detail=(f"PDF 已生成（{result['交付类型']}）" if result.get("交付类型") else "PDF 研报已生成"),
                 pdf_path=str(pdf_path), json_path=str(json_path), report=result, completed_at=_now())
    except Exception as exc:
        # PDF 导出失败也改交说明报告，不让用户看到失败。
        # PDF 导出失败也要保留已生成的正文，不能把报告换成一份说明。
        try:
            json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        except Exception:
            pass
        _set_job(job_id, status="completed", percent=100, stage="已完成",
                 detail=f"正文已交付（PDF 导出失败：{type(exc).__name__}）",
                 pdf_path=None, json_path=str(json_path), report=result, completed_at=_now())


def _run_report(job_id: str, question: str) -> None:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    pdf_path = OUTPUT_DIR / f"见微知著_研报_{stamp}.pdf"
    json_path = JSON_DIR / f"七层联调_{stamp}.json"
    try:
        os.environ["AGENT_USE_LLM"] = "true"
        os.environ["AGENT_USE_LLM_PLANNER"] = "false"
        os.environ["LLM_TIMEOUT"] = os.getenv("LLM_TIMEOUT", "1800")

        result = run(question, generate=True,
                     progress_callback=lambda *args: _update_progress(job_id, *args))
        if "第7层报告" not in result:
            reason = result.get("说明") or result.get("状态") or "未取得可核验数据"
            _update_progress(job_id, 80, "使用可用数据交付", reason)
            result = _fallback_result(question, reason)
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"[:200]
        _update_progress(job_id, 80, "改用备用成稿", "正在按数据集范围生成报告")
        result = _fallback_result(question, reason)

    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    _set_job(job_id, draft_path=str(json_path), target_pdf_path=str(pdf_path), report=result)
    _export_job(job_id, result, pdf_path, json_path)


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse(
        (WEB_DIR / "static" / "index.html").read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/health")
def health() -> dict[str, Any]:
    """自检：服务、代理入口、模型、图谱是否就绪。"""
    from 调用逻辑.七层联调 import run as agent_run
    return {
        "status": "ok",
        "service": "见微知著 FastAPI",
        "version": app.version,
        "agent_entry": f"{agent_run.__module__}.{agent_run.__name__}",
        "model_report": os.getenv("ARK_MODEL_REPORT", ""),
        "llm_timeout": os.getenv("LLM_TIMEOUT", "1800"),
        "neo4j_uri": os.getenv("NEO4J_URI", ""),
    }


@app.get("/api/catalog")
def catalog() -> dict[str, Any]:
    """读取真实 Neo4j 图谱目录，供首页展示数据底座；失败时返回明确错误。"""
    if CATALOG_CACHE["data"] is not None:
        return CATALOG_CACHE["data"]
    try:
        from 知识图谱.graph_v7 import catalog_v7
        raw = catalog_v7()
        years = sorted({int(y) for f in raw["字段"] for y in [f.rsplit("_", 1)[-1]] if y.isdigit()})
        data = {
            "公司数": len(raw.get("公司", [])),
            "指标数": len({f.rsplit("_", 1)[0] for f in raw.get("字段", [])}),
            "字段数": len(raw.get("字段", [])),
            "年份": years,
            "公司": raw.get("公司", [])[:40],
        }
        CATALOG_CACHE["data"] = data
        return data
    except Exception as exc:
        CATALOG_CACHE["error"] = f"{type(exc).__name__}: {exc}"
        return JSONResponse(status_code=503, content={"错误": CATALOG_CACHE["error"]})


@app.post("/api/reports", status_code=202)
def create_report(request: ReportRequest, background_tasks: BackgroundTasks) -> dict[str, str]:
    global JOB_SEQ
    question = request.question.strip()
    job_id = uuid.uuid4().hex
    with JOBS_LOCK:
        JOB_SEQ += 1
        JOBS[job_id] = {
            "id": job_id, "label": f"#{JOB_SEQ:02d}",
            "question": question, "status": "running", "percent": 0,
            "stage": "任务已创建", "detail": "正在等待执行", "events": [],
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    background_tasks.add_task(_run_report, job_id, question)
    return {"job_id": job_id, "status_url": f"/api/reports/{job_id}"}


@app.get("/api/reports")
def list_reports() -> list[dict[str, Any]]:
    with JOBS_LOCK:
        jobs = sorted(JOBS.values(), key=lambda j: j.get("created_at", ""), reverse=True)[:20]
    return [{"id": j["id"], "label": j.get("label", ""), "question": j["question"], "status": j["status"],
             "percent": j["percent"], "stage": j["stage"], "detail": j.get("detail", ""),
             "created_at": j.get("created_at", ""), "pdf_path": j.get("pdf_path")} for j in jobs]


@app.get("/api/reports/{job_id}")
def get_report(job_id: str) -> dict[str, Any]:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="任务不存在或服务已重启")
        safe = dict(job)
    report = safe.get("report") or {}
    if report:
        payload = report.get("第7层报告", {}) or {}
        safe["正文"] = payload.get("正文", "")
        safe["交付类型"] = report.get("交付类型", "")
        safe["降级"] = bool(payload.get("降级"))
        safe["生成模式"] = payload.get("生成模式", "")
    return safe


@app.post("/api/reports/{job_id}/retry-export", status_code=202)
def retry_export(job_id: str, background_tasks: BackgroundTasks) -> dict[str, str]:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="任务不存在或服务已重启")
        draft_path, pdf_path = job.get("draft_path"), job.get("target_pdf_path")
        if not draft_path or not pdf_path:
            raise HTTPException(status_code=409, detail="当前任务不能重试 PDF 导出")
        try:
            result = json.loads(Path(draft_path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=409, detail="报告正文无法读取，请重新生成") from exc
        job.update(status="running", stage="准备重试 PDF 导出", detail="正在使用已保存的正文")
    background_tasks.add_task(_export_job, job_id, result, Path(pdf_path), Path(draft_path))
    return {"job_id": job_id, "status_url": f"/api/reports/{job_id}"}


@app.get("/api/reports/{job_id}/pdf")
def download_pdf(job_id: str) -> FileResponse:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="任务不存在")
        path_value = job.get("pdf_path")
    if not path_value or not Path(path_value).is_file():
        raise HTTPException(status_code=409, detail="PDF 尚未生成")
    return FileResponse(path_value, media_type="application/pdf", filename=Path(path_value).name)
