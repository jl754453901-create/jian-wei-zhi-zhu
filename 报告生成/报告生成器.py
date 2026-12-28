"""第七层入口：证据包 -> 提纲 -> 分章节生成 -> 基础校验。"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
from 大模型适配.ark_client import get_client
from 报告生成.报告提纲规划器 import build_outline
from 报告生成.报告事实校验器 import validate_report
from 报告生成.研报样本库 import retrieve_style
from 报告生成.表述校验器 import check as check_style, score as score_style

STYLE_GUIDE_PATH = PROJECT_ROOT / "生成报告" / "研报写作规范.md"

# 图文表硬指标：放在提示词靠前位置，避免被长规范截断吞掉。
VISUAL_RULE = (
    "【硬性要求·图文表】内容详实，有图有表有文字，详略得当。每个二级章节（##）视为一页，"
    "每页至少有一个图或一个表，且图表内容必须与该页的具体分析要求强相关——图表要论证的正是本页的结论，"
    "不得放无关表格充数。用「图表N」连续编号 + 结论式标题（事实+判断）+ Markdown 表格表达；"
    "PDF 导出器会依据表格自动绘图。所有数字与事实只能来自证据包，不得编造或引用证据包之外的来源；"
    "出处在证据包留痕，报告正文一律不写「来源：」「数据来源」等标注行。"
)


# 篇幅目标：用户要求研报主体约 1.5 万字，按章节分配而不是让模型自由伸缩。
TARGET_HAN = int(os.getenv("REPORT_TARGET_HAN", "15000"))
CHAPTER_QUOTA = [
    ("摘要与研究问题", 0.09), ("事实基础与研究设计", 0.13), ("现象：行业与公司表现", 0.20),
    ("机制：为什么会出现这种表现", 0.19), ("比较与替代解释", 0.16),
    ("研究结论与跟踪框架", 0.13), ("风险、局限与数据需求", 0.10),
]
LENGTH_RULE = (
    f"【硬性要求·篇幅】全文目标 {TARGET_HAN:,} 字（按汉字计，不含标点与表格符号），"
    "按章节配额写作："
    + "、".join(f"{name} {int(TARGET_HAN * ratio):,} 字" for name, ratio in CHAPTER_QUOTA)
    + "。每个判断都要跟一到两个具体论据或数据条目，论据不足时补充口径说明、可比公司对照或反例讨论来把论证写透，"
    "禁止用重复句、空泛形容词和同义改写凑字数；也不得为凑字数编造数据。"
)


def _load_style_guide() -> str:
    """读取研报写作规范；文件缺失时用最小约束兜底，保证报告链路不中断。"""
    try:
        return STYLE_GUIDE_PATH.read_text(encoding="utf-8").strip()[:12000]
    except OSError:
        return ("写作要求：先结论后证据；段落不超过150字，每段首句是判断句；"
                "金额写成X.XX亿元或万元，比率保留一位小数；删除软化词与元话语；"
                "单段数字不超过6个；风险写机制不写套话。")


STYLE_GUIDE = _load_style_guide()

REWRITE_PROMPT = """下面这份研报存在表述问题，请只修正表述，不改动任何数字、事实与结论。

这是**编辑任务，不是重写任务**：
- 输出字数不得少于原文的 90%，删段、合并章节、丢弃表格都算违规；
- 必须保留全部 `##` 二级章节、「图表N」编号与每一个表格行，只允许逐句改写；
- 只删软化词、拆长段、把裸金额换成亿元/万元，不允许删掉论据或例子。

必须修正的项：
{violations}

修正规则：
1. 金额一律写成 X.XX 亿元或 X.XX 万元，两位小数；比率一位小数带正负号。
2. 保留三位小数以内的得分与相关系数，其余四舍五入。
3. 段落超过 150 字的拆成两段，每段首句是判断句。
4. 删除软化词（可能、或许、似乎、仅供参考、存在一定风险）。
5. 单段数字超过 6 个的改为分点。
6. 遇到「不适合作为……答案」「不能据此判断」「不足以作为结论」这类自我否决句，改写成
   「主判断 + 成立条件」两句：先给出该口径下的明确结论（谁最高/谁更低/差多少），
   再说明这个结论在什么条件下偏移。改写时必须保留原有数字与事实，不得新增免责话术，
   也不得把结论改成模棱两可。
7. 遇到「待验证指标」列或「后续数据会决定」「哪一组更能代表」这类悬置句，改写落地：
   结论章第一句必须直接点名答案（公司在哪个口径下第一、与次优差多少）；
   表格列「待验证指标」改为「结论定位与触发条件」，每行填「主结论／备选口径领先／排除」
   加一个可观测的触发条件（如「营运资金季度波动超过 20% 则降级」）；
   「后续数据会决定 X」改写为「X 已由当前数据确定为 A，若出现 B 则调整为 C」；
   需要补充哪些指标，只写在「风险、局限与数据需求」一节。

直接输出修改后的全文，不要解释改了什么。"""


HAN = re.compile(r"[\u4e00-\u9fff]")


def _han(text: str) -> int:
    """进度里报"字"要按汉字数，否则表格竖线、Markdown 符号会把字数抬高一半。"""
    return len(HAN.findall(text))


def _structure(text: str) -> dict[str, int]:
    """修订稿必须在体量与结构上守住初稿，否则视为删改内容而非改写表述。"""
    return {
        "字符": len(text),
        "汉字": len(re.findall(r"[\u4e00-\u9fff]", text)),
        "章节": len(re.findall(r"^##\s", text, flags=re.MULTILINE)),
        "图表": len(set(re.findall(r"图表\s*\d+", text))),
        "表格行": sum(1 for line in text.splitlines() if line.strip().startswith("|")),
    }


def _shrink_report(before: dict[str, int], after: dict[str, int]) -> str:
    """返回缩水说明；空串表示修订稿体量与结构合格。"""
    reasons = []
    if before["汉字"] and after["汉字"] / before["汉字"] < 0.80:
        reasons.append(f"正文缩水 {1 - after['汉字'] / before['汉字']:.0%}"
                       f"（{before['汉字']}→{after['汉字']} 汉字）")
    if after["章节"] < before["章节"]:
        reasons.append(f"章节 {before['章节']}→{after['章节']}")
    if after["图表"] < before["图表"]:
        reasons.append(f"图表 {before['图表']}→{after['图表']}")
    if before["表格行"] and after["表格行"] < before["表格行"] * 0.9:
        reasons.append(f"表格行 {before['表格行']}→{after['表格行']}")
    return "；".join(reasons)


def _rewrite(report: str, client, violations: str, extra: str = "") -> str:
    prompt = (REWRITE_PROMPT.format(violations=violations or "- 无重大违规，仅做语言层面的精炼")
              + extra + "\n\n原文：\n" + report)
    return client.generate_text("你是严格的研报编辑，只改表述不改事实。", prompt)


def _quality_gate(report: str, client) -> tuple[str, dict]:
    """两版对比：初稿 + 修订稿各打一次分，返回更好的那一版。

    修订稿必须同时满足两条才可能被采用：分数更高、体量与结构不缩水。
    缩水版一律不采用——否则"删内容"会稳定提分，质检反而鼓励少写。
    """
    first = check_style(report)
    first_score = score_style(first)
    before = _structure(report)
    detail = {"初稿得分": first_score, "终稿得分": first_score, "是否采用修订稿": False,
              "初稿": before, "违规": first["违规"]}
    if os.getenv("REPORT_AUTO_REWRITE", "1") == "0":
        return report, detail

    violations = "\n".join(f"- [{item['规则']}] {item['片段']}" for item in first["违规"][:24])
    try:
        fixed = _rewrite(report, client, violations)
    except Exception as exc:  # 改写失败不该连累已成稿的初稿
        detail["改写失败"] = f"{type(exc).__name__}: {exc}"[:200]
        return report, detail

    after = _structure(fixed)
    shrink = _shrink_report(before, after)
    if shrink:  # 给一次按"编辑不重写"重做的机会
        try:
            retry = _rewrite(report, client, violations,
                             f"\n\n上一次修改把正文从 {before['汉字']} 个汉字压到 {after['汉字']} 个，"
                             f"属于删改内容（{shrink}）。本次必须保留全部论据、章节、图表和表格行，"
                             f"字数不得少于原文 90%。")
            retry_struct = _structure(retry)
            if not _shrink_report(before, retry_struct):
                fixed, after = retry, retry_struct
            else:
                detail["未采用原因"] = _shrink_report(before, retry_struct) or shrink
                detail["修订结构"] = retry_struct
                return report, detail
        except Exception as exc:
            detail["改写失败"] = f"{type(exc).__name__}: {exc}"[:200]
            return report, detail

    detail["修订"] = after
    second = check_style(fixed)
    second_score = score_style(second)
    if second_score > first_score:  # 同分保留初稿，避免无收益改写
        detail.update({"终稿得分": second_score, "是否采用修订稿": True, "违规": second["违规"]})
        return fixed, detail
    return report, detail


def _chapter_prompt(evidence: dict[str, Any], outline_item: dict[str, Any],
                    style_reference: dict[str, Any]) -> str:
    """逐章模式的单章提示：只写本章，证据范围与写作规范同 single 模式一致。"""
    quota = dict(CHAPTER_QUOTA).get(str(outline_item.get("章节")), 1 / max(len(CHAPTER_QUOTA), 1))
    return (
        "你是严谨的金融研究报告撰写助手。只写下面这一章，不要写其他章节，也不要重复全文。\n"
        f"章节：{outline_item.get('章节')}\n"
        f"本章必须回答：{outline_item.get('必须回答')}\n"
        f"可用证据范围：{'、'.join(outline_item.get('证据范围', []))}\n"
        "只能使用证据包中的数据和事实，不得补造数字、原因或预测；数字必须保持原样。\n"
        f"本章目标篇幅约 {int(TARGET_HAN * quota):,} 字（汉字计），论据写透，不得用重复句凑字数。\n"
        f"{VISUAL_RULE}\n"
        f"{STYLE_GUIDE}\n"
        f"研报结构参考（只学章节组织与论证顺序，不复制句子与结论）："
        f"{json.dumps(style_reference, ensure_ascii=False)}\n"
        f"证据包：{json.dumps(evidence, ensure_ascii=False)}"
    )


def generate_report(evidence: dict[str, Any], progress_callback=None) -> dict[str, Any]:
    """生成报告。progress_callback(percent, stage, detail) 用于回报大模型实时写作进度。"""
    def _emit(percent: int, stage: str, detail: str) -> None:
        if progress_callback:
            progress_callback(percent, stage, detail)

    _emit(80, "第7层：规划报告提纲", "大模型正在分析问题边界、组织章节结构")
    outline = build_outline(evidence)

    def _emit_gate(quality: dict, final: str) -> None:
        """质检后的字数变化必须让用户看见，避免"写了 1.8 万字、PDF 只有 3 千字"的错觉。"""
        before = (quality.get("初稿") or {}).get("汉字", 0)
        tail = "采用修订稿" if quality.get("是否采用修订稿") else "保留初稿"
        _emit(85, "第7层：质检完成",
              f"初稿 {before:,} → 终稿 {_han(final):,} 字，{quality.get('初稿得分')}→"
              f"{quality.get('终稿得分')} 分，{tail}"
              + (f"（未采用修订稿：{quality['未采用原因']}）" if quality.get("未采用原因") else ""))

    _emit(81, "第7层：提纲已确定", f"共 {len(outline)} 章：{'、'.join(str(o.get('章节', '')) for o in outline[:4])}")
    style_reference = retrieve_style(evidence.get("用户问题", ""))
    client = get_client("report")
    if os.getenv("REPORT_GENERATION_MODE", "single") == "single":
        prompt = (
            "请根据证据包生成一篇有完整论证链的正式行业研究报告，而不是数据与结论的堆砌。严格按给定提纲组织章节。"
            "先提出研究问题和主判断，再用数据说明现象，提出有限的机制解释，讨论替代解释，最后给出可执行的结论："
            "结论章第一段必须点名答案并说明结论在什么条件下调整，不得把答案交给后续数据。"
            "只能使用证据包中的数据和事实，不得补造数字、原因或预测；数字必须保持原样。"
            f"{LENGTH_RULE}"
            f"{VISUAL_RULE}\n"
            f"{STYLE_GUIDE}\n"
            f"研报主题参考（用户原始需求）：{json.dumps(evidence.get('用户问题', ''), ensure_ascii=False)}\n"
            f"以下是从家电行业正式研报中提取的结构参考，只能学习章节组织、论证顺序和风险表达，不得复制其句子或结论：{json.dumps(style_reference, ensure_ascii=False)}\n"
            f"报告提纲：{json.dumps(outline, ensure_ascii=False)}\n"
            f"证据包：{json.dumps(evidence, ensure_ascii=False)}"
        )
        # 流式回报：模型每写出一个章节标题/满 400 字，实时同步一次写作进度。
        reported_headings: set[str] = set()
        last_chars = [0]

        def _on_chunk(so_far: str) -> None:
            headings = re.findall(r"^#{1,3}\s+(.+)$", so_far, flags=re.MULTILINE)
            for heading in headings:
                key = heading.strip()
                if key and key not in reported_headings:
                    reported_headings.add(key)
                    _emit(82, "第7层：大模型写作中", f"已写到「{key[:32]}」")
            if len(so_far) - last_chars[0] >= 400:
                last_chars[0] = len(so_far)
                _emit(82, "第7层：大模型写作中", f"已生成 {_han(so_far):,} 字，正在按证据包逐段论证")

        report = client.generate_text_stream(
            "你是严谨的金融研究报告撰写助手。", prompt, on_chunk=_on_chunk)
        _emit(84, "第7层：初稿完成", f"正文 {_han(report):,} 字，正在做表述质检与修订")
        report, quality = _quality_gate(report, client)
        _emit_gate(quality, report)
        validation = validate_report(report, evidence)
        return {"标题": "见微知著：数据驱动的行业研究报告", "提纲": outline, "章节": [], "正文": report,
                "事实校验": validation, "表述质检": quality, "研报结构参考": style_reference, "生成模式": "single"}
    chapters = []
    for idx, item in enumerate(outline, 1):
        chapter_name = item["章节"]
        _emit(82, "第7层：大模型逐章写作", f"正在撰写第 {idx}/{len(outline)} 章「{chapter_name}」")
        text = client.generate_text_stream(
            "你是严谨的金融研究报告撰写助手。",
            _chapter_prompt(evidence, item, style_reference),
            on_chunk=lambda so_far, n=idx: _emit(
                82, "第7层：大模型逐章写作",
                f"第 {n}/{len(outline)} 章已生成 {_han(so_far):,} 字") if len(so_far) % 600 < 100 else None)
        chapters.append({"章节": chapter_name, "正文": text})
        _emit(82, "第7层：章节完成", f"第 {idx}/{len(outline)} 章「{chapter_name}」已完成")
    report = "\n\n".join(f"## {item['章节']}\n{item['正文']}" for item in chapters)
    _emit(84, "第7层：初稿完成", f"正文 {_han(report):,} 字，正在做表述质检与修订")
    report, quality = _quality_gate(report, client)
    _emit_gate(quality, report)
    validation = validate_report(report, evidence)
    return {"标题": "见微知著：数据驱动的行业研究报告", "提纲": outline, "章节": chapters, "正文": report,
            "事实校验": validation, "表述质检": quality, "研报结构参考": style_reference, "生成模式": "chapter"}


REVISION_PROMPT = """你是严谨的金融研究报告撰写助手。现在要在上一版研报的基础上做定向修订，不是从头重写。

【原始研究问题】{question}
【此前已生效的修改要求】（按时间顺序，全部仍需遵守；与本次要求冲突时以本次为准）
{history_text}
【本次修改要求】
{instruction}
【修订规则】
1. 以「上一版研报」为底稿，只改本次要求涉及的部分；未要求改动的章节、段落、图表、表格与数字保持原样，不得顺手删改或重写全文。
2. 所有数字与事实只能来自证据包或上一版研报中已有的数字，不得新增证据包之外的数字、来源或预测。若本次要求需要证据包之外的新数据，不要编造，改为在「风险、局限与数据需求」一节写明该数据缺口。
3. 输出仍是 Markdown 完整全文（保留 # 主标题、## 章节、「图表N」编号与所有表格），不要输出解释、不要输出修改说明、不要用代码块包裹。
4. 如果本次要求是压缩或扩写，按本次要求的目标篇幅执行；否则保持与上一版相当的篇幅。
5. 若本次要求调整了结构（加章节、删章节、换重点），要相应调整受影响的论述与前后呼应，但不得改动证据包之外的事实。
【证据包】
{evidence}
【上一版研报全文】
{previous_report}
直接输出修改后的研报全文。"""


def revise_report(previous_report: str, instruction: str, evidence: dict[str, Any],
                  history: list[str] | None = None, progress_callback=None) -> dict[str, Any]:
    """在上一版研报基础上按新要求定向修订，返回与 generate_report 同结构的第 7 层报告。"""
    def _emit(percent: int, stage: str, detail: str) -> None:
        if progress_callback:
            progress_callback(percent, stage, detail)

    history = [item.strip() for item in (history or []) if item and item.strip()]
    history_text = "\n".join(f"{i}. {item}" for i, item in enumerate(history, 1)) or "（无，这是第一次修改）"
    _emit(84, "第7层：读取会话上下文", f"已载入 {len(history)} 条历史修改要求与上一版正文（{_han(previous_report):,} 字）")
    prompt = REVISION_PROMPT.format(
        question=json.dumps(evidence.get("用户问题", ""), ensure_ascii=False),
        history_text=history_text,
        instruction=instruction,
        evidence=json.dumps(evidence, ensure_ascii=False),
        previous_report=previous_report,
    )
    client = get_client("report")
    reported_headings: set[str] = set()
    last_chars = [0]

    def _on_chunk(so_far: str) -> None:
        for heading in re.findall(r"^#{1,3}\s+(.+)$", so_far, flags=re.MULTILINE):
            key = heading.strip()
            if key and key not in reported_headings:
                reported_headings.add(key)
                _emit(86, "第7层：大模型修订中", f"已写到「{key[:32]}」")
        if len(so_far) - last_chars[0] >= 400:
            last_chars[0] = len(so_far)
            _emit(86, "第7层：大模型修订中", f"已修订 {_han(so_far):,} 字，新版正在成形")

    revised = client.generate_text_stream("你是严谨的金融研究报告撰写助手。", prompt, on_chunk=_on_chunk)
    revised = (revised or "").strip()
    # 模型偶尔会用 ```markdown 围栏包住全文，去掉围栏再落盘
    if revised.startswith("```"):
        revised = re.sub(r"^```[a-zA-Z]*\n?", "", revised)
        revised = re.sub(r"\n```\s*$", "", revised).strip()
    prev_han, new_han = _han(previous_report), _han(revised)
    if new_han < 200 or new_han < prev_han * 0.25:
        raise ValueError(f"修订稿过短（{new_han} 字，上一版 {prev_han} 字），判定为无效输出")
    _emit(90, "第7层：修订校验", f"上一版 {prev_han:,} 字 → 新版 {new_han:,} 字，正在校验数字与事实")
    validation = validate_report(revised, evidence)
    style_detail: dict[str, Any] = {"跳过自动改写": True}
    try:
        style_result = check_style(revised)
        style_detail.update({"得分": score_style(style_result), "检项": style_result})
    except Exception:
        pass
    return {"标题": "见微知著：数据驱动的行业研究报告", "提纲": [], "章节": [], "正文": revised,
            "事实校验": validation, "表述质检": style_detail, "生成模式": "revision",
            "修订字数": {"上一版": prev_han, "本版": new_han}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("evidence_json"); parser.add_argument("output_json")
    args = parser.parse_args(); evidence = json.loads(Path(args.evidence_json).read_text(encoding="utf-8")); result = generate_report(evidence); Path(args.output_json).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

