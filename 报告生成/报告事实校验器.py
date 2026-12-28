"""对报告正文做基础事实校验，重点检查数字、年份和证据来源标记。"""
from __future__ import annotations

import re
from typing import Any


NUMBER_RE = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?%?")


def validate_report(report: str, evidence: dict[str, Any]) -> dict[str, Any]:
    allowed_numbers = set()
    for section in (evidence.get("分析结果", []), evidence.get("数据检索结果", {}).get("数据", [])):
        text = str(section)
        allowed_numbers.update(NUMBER_RE.findall(text))
    allowed_float_values = []
    for value in allowed_numbers:
        try:
            allowed_float_values.append(float(value.rstrip("%")))
        except ValueError:
            continue
    # Markdown 的有序列表编号不是事实数字，先去掉行首的 ``1.`` / ``2)``。
    report_for_numbers = re.sub(r"(?m)^\s*\d+[.)]\s+", "", report)
    report_numbers = NUMBER_RE.findall(report_for_numbers)
    def supported_number(value: str) -> bool:
        if value in allowed_numbers:
            return True
        if value.startswith("20") or (value.isdigit() and 1 <= int(value) <= 9):
            return True
        try:
            numeric = float(value.rstrip("%"))
        except ValueError:
            return False
        # 报告常把工具的小数比例格式化为百分比，例如 0.12109 -> 12.1091%。
        candidates = [numeric / 100.0, -numeric / 100.0] if value.endswith("%") else [numeric, -numeric]
        return any(abs(candidate - allowed) <= 1e-4 for candidate in candidates for allowed in allowed_float_values)

    unsupported = sorted({n for n in report_numbers if not supported_number(n)})
    source_markers = bool(evidence.get("文本证据"))
    warnings = []
    if unsupported:
        warnings.append({"类型": "可能存在未在证据包中出现的数字", "数字": unsupported[:30]})
    if source_markers and "来源" not in report and "证据" not in report:
        warnings.append({"类型": "文本证据引用缺失", "说明": "报告应标出外部文本来源"})
    if any(word in report for word in ["一定会", "必然", "保证"]):
        warnings.append({"类型": "过度确定表述", "说明": "建议改为基于证据的限定性表述"})
    return {"通过": not warnings, "警告": warnings, "报告数字数": len(report_numbers), "证据数字数": len(allowed_numbers)}

