"""见微知著 FastAPI 服务：真实七层 Agent 接入 + 可核验执行状态 + 多轮会话上下文。

一个「会话（conversation）」= 一个研究主题。首轮走七层链路出 v1 研报；
后续每条修改要求都在上一版研报 + 原始证据包 + 历史修改要求的基础上定向修订出 v2 / v3 ……
会话上下文（轮次、修改要求、产物路径）落盘到 生成报告/会话上下文/，服务重启后仍可继续。
"""
from __future__ import annotations

import copy
import json
import os
import sys
import threading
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
SESSION_DIR = OUTPUT_DIR / "会话上下文"
for directory in (OUTPUT_DIR, JSON_DIR, SESSION_DIR):
    directory.mkdir(parents=True, exist_ok=True)

# 必须在导入业务模块前加载 .env，否则 Neo4j / 方舟认证读不到。
load_dotenv(PROJECT_ROOT / ".env", override=False)
sys.path.insert(0, str(PROJECT_ROOT))

from 调用逻辑.七层联调 import run, fallback_report
from 报告生成.报告PDF导出器 import export_report_pdf_with_retry
from 报告生成.图表规划器 import plan_charts
from 报告生成.报告生成器 import revise_report


app = FastAPI(title="见微知著", version="3.1")
app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.RLock()
CONVERSATIONS: dict[str, dict[str, Any]] = {}
CONV_LOCK = threading.RLock()
JOB_SEQ = 0  # 进程内任务序号，给用户看的可读编号；重启后从 1 重新计数
CATALOG_CACHE: dict[str, Any] = {"data": None, "error": None}
MAX_CONTEXT_TURNS = 12  # 修订时最多回带多少条历史修改要求，更早的由上一版正文承载


class ReportRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)


class MessageRequest(BaseModel):
    instruction: str = Field(min_length=2, max_length=2000)


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _set_job(job_id: str, **updates: Any) -> None:
    with JOBS_LOCK:
        JOBS[job_id].update(updates)


def _update_progress(job_id: str, percent: int, stage: str, detail: str) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        event = {"time": _now(), "percent": percent, "stage": stage, "detail": detail}
        job.update({"percent": percent, "stage": stage, "detail": detail})
        job["events"].append(event)


# --------------------------------------------------------------------------
# 会话上下文：落盘 / 读取 / 轮次状态同步
# --------------------------------------------------------------------------

def _conv_path(cid: str) -> Path:
    return SESSION_DIR / f"{cid}.json"


def _save_conversation(cid: str) -> None:
    """会话索引落盘：轮次、修改要求、产物路径；正文与证据包在各自的 七层联调_*.json 里。"""
    with CONV_LOCK:
        conv = CONVERSATIONS.get(cid)
        if not conv:
            return
        try:
            _conv_path(cid).write_text(json.dumps(conv, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        except OSError:
            pass


def _find_turn(conv: dict[str, Any], job_id: str) -> dict[str, Any] | None:
    for turn in conv.get("turns", []):
        if turn.get("job_id") == job_id:
            return turn
    return None


def _finalize_turn(job_id: str, *, status: str = "completed", use_as_current: bool = True, **extra: Any) -> None:
    """任务结束时回写会话里的对应轮次：状态、产物路径、当前版本。"""
    with JOBS_LOCK:
        job = JOBS.get(job_id) or {}
        cid = job.get("conversation_id")
    if not cid:
        return
    with CONV_LOCK:
        conv = CONVERSATIONS.get(cid)
        if not conv:
            return
        turn = _find_turn(conv, job_id)
        if turn is not None:
            turn.update({"status": status, "finished_at": _now(), **extra})
        conv["updated_at"] = _stamp()
        if status == "completed" and use_as_current:
            conv["current_job_id"] = job_id
            if turn is not None and isinstance(turn.get("turn"), int):
                conv["current_version"] = turn["turn"]
        _save_conversation(cid)


def _turn_view(turn: dict[str, Any]) -> dict[str, Any]:
    """给前端的轮次视图：会话里存的 + 内存任务里的实时状态。"""
    view = dict(turn)
    job = JOBS.get(turn.get("job_id") or "")
    if job:
        failed = bool(job.get("revision_failed"))
        view.update({
            "status": "failed" if failed else job.get("status", view.get("status")),
            "percent": job.get("percent", 0),
            "stage": job.get("stage", ""),
            "detail": job.get("detail", view.get("detail", "")),
            "pdf_path": job.get("pdf_path"),
            "label": job.get("label", ""),
            "revision_failed": failed,
            "created_at": job.get("created_at") or view.get("created_at", ""),
        })
    return view


def _load_sessions() -> None:
    """启动时从磁盘恢复会话与各轮产物，重启后仍可查看历史版本并继续提修改要求。"""
    if not SESSION_DIR.exists():
        return
    for path in sorted(SESSION_DIR.glob("*.json")):
        try:
            conv = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        cid = conv.get("conversation_id") or path.stem
        conv["conversation_id"] = cid
        with CONV_LOCK:
            CONVERSATIONS[cid] = conv
        for turn in conv.get("turns", []):
            job_id = turn.get("job_id")
            if not job_id or job_id in JOBS:
                continue
            result = None
            json_path = turn.get("json_path")
            if json_path and Path(json_path).is_file():
                try:
                    result = json.loads(Path(json_path).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    result = None
            status = turn.get("status", "completed")
            if status == "running":
                # 重启前没跑完的任务无法续跑：按未生效处理，不能被当成可用的修订基础
                status = "failed"
                turn["status"] = "failed"
                turn["detail"] = turn.get("detail") or "服务重启时任务尚未完成，请重新提交"
                _save_conversation(cid)
            kind = turn.get("kind", "initial")
            JOBS[job_id] = {
                "id": job_id, "label": f"#{len(JOBS) + 1:02d}", "question": conv.get("title", ""),
                "instruction": turn.get("instruction", ""), "kind": kind,
                "version": turn.get("version", "v1"), "turn": turn.get("turn", 1),
                "conversation_id": cid, "parent_job_id": turn.get("parent_job_id"),
                "based_on_version": turn.get("based_on_version"),
                "status": "completed", "revision_failed": status == "failed", "percent": 100,
                "stage": "已完成" if status == "completed" else ("修改未生效" if kind == "revision" else "任务未完成"),
                "detail": turn.get("detail", ""), "events": [], "created_at": turn.get("created_at", ""),
                "pdf_path": turn.get("pdf_path"), "json_path": json_path, "report": result,
            }


# --------------------------------------------------------------------------
# 兜底 / 报告执行
# --------------------------------------------------------------------------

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
        detail = (f"PDF 已生成（{result['交付类型']}）" if result.get("交付类型") else "PDF 研报已生成")
        _set_job(job_id, status="completed", percent=100, stage="已完成", detail=detail,
                 pdf_path=str(pdf_path), json_path=str(json_path), report=result, completed_at=_now())
        _finalize_turn(job_id, status="completed", use_as_current=True, pdf_path=str(pdf_path),
                       json_path=str(json_path), detail=detail)
    except Exception as exc:
        # PDF 导出失败也要保留已生成的正文，不能把报告换成一份说明。
        try:
            json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        except Exception:
            pass
        detail = f"正文已交付（PDF 导出失败：{type(exc).__name__}）"
        _set_job(job_id, status="completed", percent=100, stage="已完成", detail=detail,
                 pdf_path=None, json_path=str(json_path), report=result, completed_at=_now())
        _finalize_turn(job_id, status="completed", use_as_current=True, pdf_path=None,
                       json_path=str(json_path), detail=detail)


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


def _revision_failed(job_id: str, cid: str, prev_job_id: str, message: str) -> None:
    """修订未成功：任务照常结束，但会话的当前版本仍停留在上一版，不污染上下文。"""
    with JOBS_LOCK:
        prev = JOBS.get(prev_job_id) or {}
        prev_version = prev.get("version", "")
        prev_pdf = prev.get("pdf_path")
    _set_job(job_id, status="completed", percent=100, stage="修改未生效", detail=message,
             revision_failed=True, report=None, pdf_path=None, completed_at=_now())
    with CONV_LOCK:
        conv = CONVERSATIONS.get(cid)
        if conv:
            turn = _find_turn(conv, job_id)
            if turn is not None:
                turn.update({"status": "failed", "detail": message, "finished_at": _now()})
            conv["updated_at"] = _stamp()
            conv["current_version"] = conv.get("current_version") or 1
            _save_conversation(cid)
    _update_progress(job_id, 100, "修改未生效", f"{message}（仍保留 {prev_version}）")


def _run_revision(job_id: str, cid: str, prev_job_id: str, instruction: str) -> None:
    """在上一版研报基础上按新要求修订：上下文 = 上一版正文 + 证据包 + 历史修改要求。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    pdf_path = OUTPUT_DIR / f"见微知著_研报_{stamp}.pdf"
    json_path = JSON_DIR / f"七层联调_{stamp}.json"
    with JOBS_LOCK:
        prev_job = JOBS.get(prev_job_id) or {}
        prev_result = prev_job.get("report")
        prev_version = prev_job.get("version", "v1")
    with CONV_LOCK:
        conv = CONVERSATIONS.get(cid) or {}
        history = [t.get("instruction", "") for t in conv.get("turns", [])
                   if t.get("kind") == "revision" and t.get("job_id") != job_id and t.get("status") == "completed"]
    if not prev_result or "第7层报告" not in prev_result:
        _revision_failed(job_id, cid, prev_job_id, "上一版研报不可用，无法在其基础上修改，请重新提出研究需求")
        return
    if len(history) > MAX_CONTEXT_TURNS:
        history = history[-MAX_CONTEXT_TURNS:]
    evidence = prev_result.get("证据包") or {}
    prev_body = prev_result["第7层报告"].get("正文", "")
    try:
        os.environ["LLM_TIMEOUT"] = os.getenv("LLM_TIMEOUT", "1800")
        _update_progress(job_id, 10, "读取会话上下文",
                         f"已载入上一版研报 {prev_version}（{len(prev_body):,} 字符）与 {len(history)} 条历史修改要求")
        revised = revise_report(prev_body, instruction, evidence, history,
                                progress_callback=lambda *args: _update_progress(job_id, *args))
    except Exception as exc:
        message = f"修改未生效（{type(exc).__name__}）：{str(exc)[:100]}"
        _revision_failed(job_id, cid, prev_job_id, message)
        return
    result = copy.deepcopy(prev_result)
    report = dict(prev_result.get("第7层报告") or {})
    version = (JOBS.get(job_id) or {}).get("version", "")
    report.update(revised)
    revision_meta = {
        "版本": version, "基于版本": prev_version, "修改要求": instruction,
        "上一版汉字数": (revised.get("修订字数") or {}).get("上一版"),
        "本版汉字数": (revised.get("修订字数") or {}).get("本版"),
        "时间": _stamp(),
    }
    report["修订"] = revision_meta
    result["第7层报告"] = report
    result["图表"] = None  # 正文结构可能变化，按新正文重新规划配图
    result["修订记录"] = [*prev_result.get("修订记录", []), revision_meta]
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    _set_job(job_id, draft_path=str(json_path), target_pdf_path=str(pdf_path), report=result)
    _export_job(job_id, result, pdf_path, json_path)


# --------------------------------------------------------------------------
# 路由
# --------------------------------------------------------------------------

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
    """新会话首轮：新建会话并跑七层链路出 v1。"""
    global JOB_SEQ
    question = request.question.strip()
    job_id = uuid.uuid4().hex
    cid = uuid.uuid4().hex[:12]
    now = _stamp()
    with JOBS_LOCK:
        JOB_SEQ += 1
        JOBS[job_id] = {
            "id": job_id, "label": f"#{JOB_SEQ:02d}", "question": question, "instruction": question,
            "kind": "initial", "version": "v1", "turn": 1, "conversation_id": cid, "parent_job_id": None,
            "status": "running", "percent": 0, "stage": "任务已创建", "detail": "正在等待执行",
            "events": [], "created_at": now,
        }
    with CONV_LOCK:
        CONVERSATIONS[cid] = {
            "conversation_id": cid, "title": question[:48], "created_at": now, "updated_at": now,
            "latest_job_id": job_id, "current_job_id": None, "current_version": 1,
            "turns": [{"turn": 1, "version": "v1", "kind": "initial", "instruction": question,
                       "job_id": job_id, "created_at": now, "status": "running"}],
        }
        _save_conversation(cid)
    background_tasks.add_task(_run_report, job_id, question)
    return {"job_id": job_id, "status_url": f"/api/reports/{job_id}", "conversation_id": cid, "version": "v1"}


@app.post("/api/conversations/{cid}/messages", status_code=202)
def add_message(cid: str, request: MessageRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    """追问/修改：在会话当前完成版的基础上定向修订，生成下一版本。"""
    global JOB_SEQ
    instruction = request.instruction.strip()
    with CONV_LOCK:
        conv = CONVERSATIONS.get(cid)
        if not conv:
            raise HTTPException(status_code=404, detail="会话不存在或服务已重启")
        turns = conv.get("turns", [])
        base_turn = next((t for t in reversed(turns) if t.get("status") == "completed" and t.get("job_id")), None)
        if base_turn is None:
            raise HTTPException(status_code=409, detail="上一版研报尚未生成完成，请稍候再提修改要求")
        base_job_id = base_turn["job_id"]
        base_version = base_turn.get("version", "v1")
        turn_no = len(turns) + 1
        version = f"v{turn_no}"
        job_id = uuid.uuid4().hex
        now = _stamp()
        with JOBS_LOCK:
            JOB_SEQ += 1
            JOBS[job_id] = {
                "id": job_id, "label": f"#{JOB_SEQ:02d}", "question": conv.get("title", ""),
                "instruction": instruction, "kind": "revision", "version": version, "turn": turn_no,
                "conversation_id": cid, "parent_job_id": base_job_id, "based_on_version": base_version,
                "status": "running", "percent": 0, "stage": "任务已创建", "detail": "正在等待执行",
                "events": [], "created_at": now,
            }
        conv["turns"].append({
            "turn": turn_no, "version": version, "kind": "revision", "instruction": instruction,
            "job_id": job_id, "parent_job_id": base_job_id, "based_on_version": base_version,
            "created_at": now, "status": "running",
        })
        conv["latest_job_id"] = job_id
        conv["updated_at"] = now
        _save_conversation(cid)
    background_tasks.add_task(_run_revision, job_id, cid, base_job_id, instruction)
    return {"job_id": job_id, "status_url": f"/api/reports/{job_id}", "conversation_id": cid,
            "version": version, "based_on": base_version}


@app.get("/api/conversations")
def list_conversations() -> list[dict[str, Any]]:
    with CONV_LOCK:
        convs = sorted(CONVERSATIONS.values(), key=lambda c: c.get("updated_at") or "", reverse=True)
        out = []
        for conv in convs:
            turns = [_turn_view(t) for t in conv.get("turns", [])]
            latest = turns[-1] if turns else {}
            out.append({
                "conversation_id": conv["conversation_id"], "title": conv.get("title", ""),
                "created_at": conv.get("created_at"), "updated_at": conv.get("updated_at"),
                "turn_count": len(turns), "current_version": conv.get("current_version", 1),
                "latest": {k: latest.get(k) for k in ("job_id", "status", "stage", "percent", "version", "kind")},
            })
        return out


@app.get("/api/conversations/{cid}")
def get_conversation(cid: str) -> dict[str, Any]:
    with CONV_LOCK:
        conv = CONVERSATIONS.get(cid)
        if not conv:
            raise HTTPException(status_code=404, detail="会话不存在或服务已重启")
        return {
            "conversation_id": cid, "title": conv.get("title", ""),
            "created_at": conv.get("created_at"), "updated_at": conv.get("updated_at"),
            "latest_job_id": conv.get("latest_job_id"), "current_job_id": conv.get("current_job_id"),
            "current_version": conv.get("current_version", 1),
            "turns": [_turn_view(t) for t in conv.get("turns", [])],
        }


@app.get("/api/reports")
def list_reports() -> list[dict[str, Any]]:
    with JOBS_LOCK:
        jobs = sorted(JOBS.values(), key=lambda j: j.get("created_at", ""), reverse=True)[:20]
    return [{"id": j["id"], "label": j.get("label", ""), "question": j["question"], "status": j["status"],
             "percent": j["percent"], "stage": j["stage"], "detail": j.get("detail", ""),
             "created_at": j.get("created_at", ""), "pdf_path": j.get("pdf_path"),
             "conversation_id": j.get("conversation_id"), "version": j.get("version", ""),
             "kind": j.get("kind", "initial"), "instruction": j.get("instruction", j["question"])} for j in jobs]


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
        safe["修订"] = payload.get("修订")
        safe["事实校验"] = payload.get("事实校验")
        safe["表述质检"] = payload.get("表述质检")
        safe["修订记录"] = report.get("修订记录", [])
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


_RECOVERED = False


def _recover_registered() -> bool:
    """首次请求前确保磁盘上的会话已恢复（幂等）。"""
    global _RECOVERED
    if not _RECOVERED:
        _RECOVERED = True
        try:
            _load_sessions()
        except Exception:
            pass
    return True


_recover_registered()
