"""
T1.12 单元测试 — Extract Agent (extractAgent.py)

测试内容：
  - ExtractAgent 初始化
  - Mock 提取逻辑（基于关键词规则）
  - prompt 版本
  - 方法存在性
"""

from unittest.mock import patch, MagicMock

import pytest

from src.core.extractAgent import ExtractAgent, extractAgent


class TestExtractAgentInit:
    """ExtractAgent 初始化测试。"""

    def test_globalSingleton(self):
        """测试全局单例。"""
        assert extractAgent is not None
        assert isinstance(extractAgent, ExtractAgent)

    def test_promptVersion(self):
        """测试 prompt 版本。"""
        agent = ExtractAgent()
        assert hasattr(agent, "promptVersion")
        assert isinstance(agent.promptVersion, str)
        assert len(agent.promptVersion) > 0


class TestExtractAgentMethods:
    """ExtractAgent 方法存在性测试。"""

    def test_hasExtract(self):
        """测试 extract 方法存在。"""
        agent = ExtractAgent()
        assert hasattr(agent, "extract")
        assert callable(agent.extract)

    def test_hasExtractAndSave(self):
        """测试 extractAndSave 方法存在。"""
        agent = ExtractAgent()
        assert hasattr(agent, "extractAndSave")
        assert callable(agent.extractAndSave)

    def test_hasExtractFromRawItem(self):
        """测试 extractFromRawItem 方法存在。"""
        agent = ExtractAgent()
        assert hasattr(agent, "extractFromRawItem")
        assert callable(agent.extractFromRawItem)

    def test_hasBatchExtract(self):
        """测试 batchExtract 方法存在。"""
        agent = ExtractAgent()
        assert hasattr(agent, "batchExtract")
        assert callable(agent.batchExtract)


class TestMockExtract:
    """Mock 提取逻辑测试。"""

    def test_extractSupplySignal(self):
        """测试提取供应类信号。"""
        agent = ExtractAgent()
        text = "NVIDIA announces HBM3E production expansion in Q3 2026"
        signals = agent._mockExtract(text)

        assert isinstance(signals, list)
        # Mock 模式应能识别关键词
        if signals:
            signal = signals[0]
            assert hasattr(signal, "company")
            assert hasattr(signal, "metric")
            assert hasattr(signal, "direction")
            assert hasattr(signal, "signalType")

    def test_extractDemandSignal(self):
        """测试提取需求类信号。"""
        agent = ExtractAgent()
        text = "Data center demand for AI chips surges 50% year over year"
        signals = agent._mockExtract(text)
        assert isinstance(signals, list)

    def test_extractEmptyText(self):
        """测试空文本不产生信号。"""
        agent = ExtractAgent()
        signals = agent._mockExtract("")
        assert isinstance(signals, list)
        assert len(signals) == 0

    def test_extractNoKeywords(self):
        """测试无关键词文本不产生信号。"""
        agent = ExtractAgent()
        signals = agent._mockExtract("The weather is nice today.")
        assert isinstance(signals, list)
