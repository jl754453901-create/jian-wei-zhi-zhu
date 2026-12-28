"""不调用外部模型的第七层结构测试。"""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from 报告生成.证据包构建器 import build_evidence_pack
from 报告生成.报告提纲规划器 import build_outline
from 报告生成.报告事实校验器 import validate_report


def main() -> None:
    pack = build_evidence_pack(
        "哪家公司2025年收入增长最快？",
        {"分析步骤": [{"工具": "增长率分析"}]},
        {"数据源": "测试CSV", "字段": ["营业收入_2025", "营业收入_2024"], "行数": 4, "数据": []},
        [{"工具": "增长率分析", "结果": {"增长率": "12.11%"}}],
        [],
    )
    outline = build_outline(pack)
    validation = validate_report("收入增长率为12.11%。", pack)
    assert len(outline) == 7
    assert validation["通过"] is True
    print("第七层结构测试通过")


if __name__ == "__main__":
    main()

