"""家电行业研报样本库：从公开 PDF 提取结构卡片，供第七层检索写作模式。"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from pypdf import PdfReader


PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = PROJECT_ROOT / "行研报告" / "家电行业"
INDEX_PATH = REPORT_DIR / "研报索引.csv"
CACHE_PATH = PROJECT_ROOT / "报告生成" / "研报样本库.json"

TYPE_RULES = (
    ("年度策略", ("年度策略", "年度投资策略")),
    ("中期策略", ("中期策略", "中期投资策略")),
    ("年报总结", ("年报", "财报综述", "业绩总结", "Q1总结")),
    ("行业深度", ("深度报告", "行业深度", "专题报告", "专题研究")),
)


def _report_type(title: str) -> str:
    for kind, keywords in TYPE_RULES:
        if any(keyword in title for keyword in keywords):
            return kind
    return "周报或其他"


def _extract_pages(path: Path, limit: int = 4) -> str:
    try:
        reader = PdfReader(str(path))
        return "\n".join((page.extract_text() or "") for page in reader.pages[:limit])
    except Exception as exc:
        return f"[PDF解析失败: {exc}]"


def _headings(text: str) -> list[str]:
    headings: list[str] = []
    for line in text.splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if not line or len(line) > 100:
            continue
        if re.match(r"^(?:\d+(?:\.\d+)*[、. ]|[一二三四五六七八九十]+、)", line):
            headings.append(line)
    return list(dict.fromkeys(headings))[:20]


def _card(row: dict[str, str]) -> dict[str, Any]:
    path = Path(row.get("本地文件", ""))
    text = _extract_pages(path) if path.is_file() else ""
    title = row.get("报告名称", "")
    pages = int(float(row.get("页数", 0) or 0))
    broker = row.get("证券公司", "")
    is_broker = "证券" in broker
    is_teacher = is_broker and pages >= 18 and _report_type(title) != "周报或其他"
    return {
        "报告ID": row.get("研报ID", ""),
        "报告名称": title,
        "证券公司": broker,
        "发布日期": row.get("发布日期", ""),
        "页数": pages,
        "报告类型": _report_type(title),
        "教师样本": is_teacher,
        "来源文件": str(path),
        "章节模式": _headings(text),
        "开头样本": text[:5000],
    }


def build_library(force: bool = False) -> dict[str, Any]:
    if CACHE_PATH.is_file() and not force:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    if not INDEX_PATH.is_file():
        return {"状态": "缺少研报索引", "报告": [], "教师样本": []}
    with INDEX_PATH.open("r", encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    reports = [_card(row) for row in rows if row.get("下载状态") == "成功"]
    library = {
        "版本": "1.0",
        "来源目录": str(REPORT_DIR),
        "报告数": len(reports),
        "教师样本数": sum(bool(item["教师样本"]) for item in reports),
        "报告": reports,
        "教师样本": [item for item in reports if item["教师样本"]],
    }
    CACHE_PATH.write_text(json.dumps(library, ensure_ascii=False, indent=2), encoding="utf-8")
    return library


def retrieve_style(question: str, limit: int = 3) -> dict[str, Any]:
    library = build_library()
    keywords = set(re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z]{3,}", question.lower()))
    candidates = []
    for item in library.get("教师样本", []):
        haystack = f"{item['报告名称']} {' '.join(item['章节模式'])} {item['开头样本']}".lower()
        score = sum(1 for keyword in keywords if keyword in haystack)
        score += 2 if item["报告类型"] in {"年度策略", "中期策略", "年报总结"} else 0
        candidates.append((score, item))
    candidates.sort(key=lambda pair: (pair[0], pair[1]["页数"]), reverse=True)
    selected = []
    for score, item in candidates[:limit]:
        selected.append({
            "报告类型": item["报告类型"],
            "报告名称": item["报告名称"],
            "证券公司": item["证券公司"],
            "页数": item["页数"],
            "章节模式": item["章节模式"],
            "写作样本": item["开头样本"][:2200],
            "匹配分": score,
        })
    return {
        "样本库状态": library.get("状态", "成功"),
        "教师样本总数": library.get("教师样本数", 0),
        "参考报告": selected,
        "共同结构": [
            "摘要或核心观点先行",
            "行业整体表现与细分板块拆解",
            "数据证据、情景测算或敏感性分析",
            "重点公司横向比较",
            "投资主线或重点跟踪对象",
            "风险提示与结论边界",
        ],
        "使用规则": [
            "只学习结构、论证顺序和表达方式，不复制研报原文",
            "研报观点不能替代本项目年报数据和工具结果",
            "没有证据的原因必须标记为假设或无法判断",
        ],
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--question", default="家电行业收入增长、海外业务和公司比较")
    args = parser.parse_args()
    if args.rebuild:
        build_library(force=True)
    print(json.dumps(retrieve_style(args.question), ensure_ascii=False, indent=2))
