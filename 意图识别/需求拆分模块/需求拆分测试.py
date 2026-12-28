"""运行意图识别+需求拆分测试集。"""
from __future__ import annotations

import json
from pathlib import Path

from 需求拆分器 import split_request


BASE_DIR = Path(__file__).resolve().parents[1]
TESTS = json.loads((BASE_DIR / "意图测试集.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    print(json.dumps([{"问题": item["问题"], "结果": split_request(item["问题"])} for item in TESTS], ensure_ascii=False, indent=2))

