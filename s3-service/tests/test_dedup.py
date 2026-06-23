"""
T1.12 单元测试 — 去重引擎 (dedup.py)

测试内容：
  - buildEmbeddingText: 文本拼接逻辑
  - DedupEngine 初始化
  - 阈值配置
"""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from src.core.dedup import DedupEngine, buildEmbeddingText, _getThreshold
from src.schemas.signal import ExtractedSignal


def _makeSignal(**kwargs):
    """创建测试用 ExtractedSignal。"""
    defaults = {
        "company": "NVIDIA",
        "metric": "HBM3E 量产",
        "direction": "expansion",
        "confidence": 0.85,
        "signalType": "supply",
        "timestamp": datetime.now(timezone.utc),
    }
    defaults.update(kwargs)
    return ExtractedSignal(**defaults)


class TestBuildEmbeddingText:
    """buildEmbeddingText 函数测试。"""

    def test_basicSignal(self):
        """测试基本信号文本拼接。"""
        signal = _makeSignal()
        text = buildEmbeddingText(signal)
        assert "NVIDIA" in text
        assert "HBM3E" in text
        assert "expansion" in text
        assert "supply" in text

    def test_withRegion(self):
        """测试带区域的拼接。"""
        signal = _makeSignal(region="US")
        text = buildEmbeddingText(signal)
        assert "US" in text

    def test_withValueAndMagnitude(self):
        """测试带 value 和 magnitude 的拼接。"""
        signal = _makeSignal(value="surge 50%", magnitude="high")
        text = buildEmbeddingText(signal)
        assert "surge 50%" in text
        assert "high" in text

    def test_withEntitiesAndTags(self):
        """测试带 entities 和 tags 的拼接。"""
        signal = _makeSignal(
            entities=["MI300X", "data center"],
            tags=["AI", "GPU"],
        )
        text = buildEmbeddingText(signal)
        assert "MI300X" in text
        assert "AI" in text

    def test_unknownCompanyExcluded(self):
        """测试 Unknown 公司名被排除。"""
        signal = _makeSignal(company="Unknown")
        text = buildEmbeddingText(signal)
        assert "Unknown" not in text

    def test_emptyOptionalFields(self):
        """测试空可选字段不导致异常。"""
        signal = _makeSignal(region=None, value=None, magnitude=None)
        text = buildEmbeddingText(signal)
        assert isinstance(text, str)
        assert len(text) > 0

    def test_entitiesLimitedTo3(self):
        """测试 entities 最多取前 3 个。"""
        signal = _makeSignal(entities=["e1", "e2", "e3", "e4", "e5"])
        text = buildEmbeddingText(signal)
        assert "e1" in text
        assert "e2" in text
        assert "e3" in text
        assert "e4" not in text


class TestDedupEngineInit:
    """DedupEngine 初始化测试。"""

    def test_defaultThreshold(self):
        """测试默认阈值从配置读取。"""
        engine = DedupEngine()
        assert engine.threshold > 0
        assert engine.threshold <= 1.0

    def test_customThreshold(self):
        """测试自定义阈值。"""
        engine = DedupEngine(threshold=0.85)
        assert engine.threshold == 0.85

    def test_mockModeAttribute(self):
        """测试 mockMode 属性存在。"""
        engine = DedupEngine()
        assert hasattr(engine, "mockMode")
        assert isinstance(engine.mockMode, bool)


class TestGetThreshold:
    """_getThreshold 函数测试。"""

    def test_returnsFloat(self):
        """测试返回浮点数。"""
        threshold = _getThreshold()
        assert isinstance(threshold, float)
        assert 0 < threshold <= 1.0
