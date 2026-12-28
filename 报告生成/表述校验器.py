"""研报表述校验器：生成后自动扫，违规即回炉。

规则见 生成报告/研报写作规范.md。可直接扫 Markdown 文本，也可扫 PDF。

用法：
    py 报告生成/表述校验器.py 生成报告/见微知著_研报_xxx.pdf
    py 报告生成/表述校验器.py --text some.md
"""
from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

LONG_DECIMAL = re.compile(r"\d+\.\d{4,}")
META_WORDS = re.compile(r"本报告要回答|把.{0,6}分开是必要的|需要强调的是|综上所述|如前所述|本文将")
SOFT_WORDS = re.compile(r"可能|或许|也许|大概|似乎|有待观察|仅供参考|存在一定风险|建议关注|值得一提的是")
CLAIM_WORDS = re.compile(r"明显高于|显著优于|大幅领先")
EVIDENCE_WORDS = re.compile(r"检验|置信|显著性|p\s*[<=]")
DISCLAIMER = re.compile(r"不能外推|仅限样本|不构成投资建议|不能扩展为|不等同于")
# R9：结论自我否决。研报可以限定适用范围，但不能把自己的结论判成无效。
SELF_DENIAL = re.compile(
    r"不适合作为[^。；，]{0,12}(?:答案|结论|依据)|不足以作为[^。；，]{0,12}(?:答案|结论|依据)|"
    r"不能据此(?:判断|下结论|认定)|难以作为[^。；，]{0,8}(?:答案|结论)|"
    r"不应被视为[^。；，]{0,8}(?:答案|结论)|无法作为[^。；，]{0,8}(?:答案|结论)")
BARE_MONEY = re.compile(r"(?<![\d.])\d{10,}(?![\d.]*\s*(?:亿|万))")
# R10：结论悬置。禁止把"谁是答案"推给未来数据，或把结论章写成待办清单。
SUSPENDED = re.compile(
    r"待验证指标|待验证清单|待验证项目|待补指标|"
    r"(?:后续|未来|新增|补充|进一步)[^。；，]{0,8}数据[^。；，]{0,8}(?:会|将)[^。；，]{0,6}(?:决定|确定)|"
    r"哪一(?:组|个|种|类)[^。；，]{0,12}(?:更能代表|更接近|更符合|才算)|"
    r"(?:结论|答案|排序)[^。；，]{0,8}(?:有待|尚需|仍需|尚待)[^。；，]{0,6}(?:验证|确认|判断)|"
    r"(?:有待|尚需|仍需|尚待)[^。；，]{0,10}(?:数据|披露)[^。；，]{0,8}(?:才能|方能)[^。；，]{0,4}(?:判断|下结论|定论)")
HEADING = re.compile(r"^(#{1,6}\s|\d+、|\d+\.\d+、|[一二三四五六]、)")


def read_text(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        import pymupdf
        doc = pymupdf.open(path)
        try:
            return "\n".join(page.get_text() for page in doc)
        finally:
            doc.close()
    return path.read_text(encoding="utf-8")


def paragraphs(text: str) -> list[str]:
    """PDF 文本按视觉行换行，需先把连续行合并成真实段落。"""
    blocks, buffer = [], []
    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            if buffer:
                blocks.append("".join(buffer)); buffer = []
            continue
        if HEADING.match(line) or len(line) < 12:
            if buffer:
                blocks.append("".join(buffer)); buffer = []
            if HEADING.match(line):
                continue
        buffer.append(line)
    if buffer:
        blocks.append("".join(buffer))
    return [b for b in blocks if len(b) >= 40]


def check(text: str) -> dict:
    chars = len(text)
    issues = []

    for match in LONG_DECIMAL.finditer(text):
        issues.append({"规则": "R1 超长小数", "片段": match.group(0)[:30],
                       "位置": max(0, match.start() - 20)})

    meta = len(META_WORDS.findall(text))
    if chars and meta / (chars / 1000) > 1:
        issues.append({"规则": "R2 元话语超标", "片段": f"{meta} 处 / {chars} 字", "位置": 0})

    soft = Counter(SOFT_WORDS.findall(text))
    if soft:
        issues.append({"规则": "R3 软化词", "片段": "、".join(f"{k}×{v}" for k, v in soft.most_common(6)), "位置": 0})

    claim = CLAIM_WORDS.findall(text)
    if claim and not EVIDENCE_WORDS.search(text):
        issues.append({"规则": "R4 结论强度无检验", "片段": "、".join(claim[:5]), "位置": 0})

    disc = len(DISCLAIMER.findall(text))
    if chars and disc / (chars / 1000) > 0.3:
        issues.append({"规则": "R5 免责过密", "片段": f"{disc} 处 / {chars} 字", "位置": 0})

    bare = BARE_MONEY.findall(text)
    if bare:
        issues.append({"规则": "R6 裸金额未转亿/万", "片段": f"{len(bare)} 处，如 {bare[0][:16]}", "位置": 0})

    denial = SELF_DENIAL.findall(text)
    if denial:
        issues.append({"规则": "R9 结论自我否决", "片段": "、".join(denial[:3]), "位置": 0})

    suspended = SUSPENDED.findall(text)
    if suspended:
        issues.append({"规则": "R10 结论悬置", "片段": "、".join(suspended[:3]), "位置": 0})

    for block in paragraphs(text):
        digits = len(re.findall(r"\d", block))
        if len(block) > 150:
            issues.append({"规则": "R7 段落超长", "片段": f"{len(block)} 字", "位置": 0})
        if digits > 12:
            issues.append({"规则": "R8 段落数字过密", "片段": f"{digits} 个数字字符", "位置": 0})

    return {"字符数": chars, "段落数": len(paragraphs(text)), "违规": issues}


def score(result: dict) -> int:
    """每条规则按严重度扣分并封顶，避免同类问题刷分到 0。"""
    cap = {"R1 超长小数": 30, "R2 元话语超标": 12, "R3 软化词": 12, "R4 结论强度无检验": 10,
           "R5 免责过密": 10, "R6 裸金额未转亿/万": 8, "R7 段落超长": 10, "R8 段落数字过密": 8,
           "R9 结论自我否决": 12, "R10 结论悬置": 12}
    per = {"R1 超长小数": 1.5, "R3 软化词": 3, "R9 结论自我否决": 6, "R10 结论悬置": 6}
    counts = Counter(item["规则"] for item in result["违规"])
    total = sum(min(cap.get(rule, 6), per.get(rule, 6) * count) for rule, count in counts.items())
    return max(0, round(100 - total))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("target", nargs="?", help="PDF 或 Markdown 路径")
    parser.add_argument("--text", help="直接传文本文件")
    args = parser.parse_args()
    path = Path(args.text or args.target)
    if not path or not path.is_file():
        parser.error("需要指定可读文件")

    text = read_text(path)
    result = check(text)
    print(f"文件：{path.name}")
    print(f"字符 {result['字符数']:,} | 段落 {result['段落数']} | 得分 {score(result)}/100")
    if not result["违规"]:
        print("未发现违规")
        return 0
    by_rule = Counter(item["规则"] for item in result["违规"])
    print("\n违规统计：")
    for rule, count in by_rule.most_common():
        print(f"  {rule:<20}{count:>4} 处")
    print("\n样例：")
    for item in result["违规"][:8]:
        print(f"  [{item['规则']}] {item['片段']}")
    return 1 if score(result) < 70 else 0


if __name__ == "__main__":
    raise SystemExit(main())
