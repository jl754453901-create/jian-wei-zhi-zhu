"""七层联调的关键失败路径回归测试。"""
from __future__ import annotations

import os
import sys
import unittest
import tempfile
from unittest.mock import patch
from pathlib import Path
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
load_dotenv(PROJECT_ROOT / ".env")
os.environ["AGENT_USE_LLM"] = "false"
os.environ["AGENT_USE_LLM_PLANNER"] = "false"

from 调用逻辑.七层联调 import run
from openai import APIConnectionError
import httpx


class SevenLayerIntegrationTest(unittest.TestCase):
    def test_langgraph_topology_and_degrade_route(self) -> None:
        from 调用逻辑.七层联调 import AGENT_GRAPH

        nodes = set(AGENT_GRAPH.get_graph().nodes)
        self.assertTrue({"load_catalog", "plan", "retrieve", "execute", "evidence",
                         "generate", "report_retry", "validate", "finish", "degrade"} <= nodes)

        with patch("调用逻辑.七层联调.graph_catalog", side_effect=RuntimeError("neo4j down")), \
             patch("调用逻辑.七层联调._retry_call", return_value=(None, RuntimeError("neo4j down"))), \
             patch("调用逻辑.七层联调.dataset_brief", return_value={}), \
             patch("调用逻辑.七层联调.offline_report", return_value={"正文": "离线成稿"}):
            result = run("测试问题", generate=False)
        self.assertEqual(result["状态"], "已交付")
        self.assertEqual(result["降级阶段"], "第5层：数据检索")
        self.assertEqual(result["交付类型"], "研报（数据成稿）")

    def test_ambiguous_growth_defaults_to_revenue(self) -> None:
        result = run("哪家公司2025年增长最快", generate=False)

        self.assertEqual(result["第6层统一结果"]["状态"], "成功")
        self.assertEqual(set(result["第5层检索"]["字段"]), {"公司名", "营业收入_2024", "营业收入_2025"})
        self.assertTrue(result["证据包"]["意图"]["分析假设"])

    def test_specific_revenue_growth_request_executes(self) -> None:
        result = run("比较格力电器、美的集团、海尔智家和海信家电2025年营业收入增长率", generate=False)

        self.assertEqual(result["第6层统一结果"]["状态"], "成功")
        self.assertEqual(result["第6层统一结果"]["成功步骤"], 2)

    @patch("调用逻辑.七层联调.time.sleep")
    @patch("调用逻辑.七层联调.generate_report")
    def test_transient_model_error_is_retried(self, generate, sleep) -> None:
        generate.side_effect = [APIConnectionError(request=httpx.Request("POST", "https://example.com")), {"正文": "测试"}]
        events = []
        result = run("比较格力电器、美的集团、海尔智家和海信家电2025年营业收入增长率", progress_callback=lambda *event: events.append(event))
        self.assertEqual(result["第7层报告"]["正文"], "测试")
        self.assertEqual(generate.call_count, 2)
        self.assertTrue(any(event[1] == "正在重试报告生成" for event in events))

    @patch("报告生成.报告PDF导出器.time.sleep")
    @patch("报告生成.报告PDF导出器.export_report_pdf")
    def test_pdf_write_error_is_retried(self, export, sleep) -> None:
        from 报告生成.报告PDF导出器 import export_report_pdf_with_retry
        export.side_effect = [PermissionError("temporary"), Path("result.pdf")]
        events = []
        self.assertEqual(export_report_pdf_with_retry("text", "result.pdf", lambda *event: events.append(event)), Path("result.pdf"))
        self.assertEqual(events, [(2, 3)])

    def test_web_clarification_and_export_retry(self) -> None:
        from fastapi.testclient import TestClient
        import Web应用.main as web
        client = TestClient(web.app)
        with patch.object(web, "run", return_value={"状态": "需要补充数据", "说明": "当前图谱缺少所需的海外收入"}):
            response = client.post("/api/reports", json={"question": "哪家公司2025年海外收入增长最快"})
        job_id = response.json()["job_id"]
        job = client.get(f"/api/reports/{job_id}").json()
        self.assertEqual(job["status"], "needs_input")
        self.assertIn("收入", job["detail"])

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            mock_report = {"第7层报告": {"正文": "# 测试"}}
            with patch.object(web, "OUTPUT_DIR", folder), patch.object(web, "JSON_DIR", folder), \
                 patch.object(web, "run", return_value=mock_report) as generate, \
                 patch.object(web, "export_report_pdf_with_retry", side_effect=[RuntimeError("写入失败"), None]) as export:
                job_id = client.post("/api/reports", json={"question": "测试报告"}).json()["job_id"]
                self.assertEqual(client.get(f"/api/reports/{job_id}").json()["status"], "export_failed")
                self.assertEqual(client.post(f"/api/reports/{job_id}/retry-export").status_code, 202)
                self.assertEqual(client.get(f"/api/reports/{job_id}").json()["status"], "completed")
                self.assertEqual(generate.call_count, 1)
                self.assertEqual(export.call_count, 2)


if __name__ == "__main__":
    unittest.main()
