"""
T12.6 反馈记录归档测试

测试覆盖：
    - FeedbackRecord / FeedbackStats / ArchiveResult 数据类
    - FeedbackLogger 核心方法
    - logFeedback / logBatch 记录方法
    - createRecord 创建记录对象
    - getRecords / getRecordById 查询方法
    - getStats 统计方法
    - archiveOldRecords 归档方法
    - updateStatus 状态更新
    - deleteRecords 删除记录
    - exportRecords 导出记录
    - 模块级便捷函数
    - 常量验证
"""

import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from feedback.feedback_logger import (
    DEFAULT_ARCHIVE_DAYS,
    DEFAULT_QUERY_LIMIT,
    STATUS_APPLIED,
    STATUS_ARCHIVED,
    STATUS_PENDING,
    STATUS_ROLLED_BACK,
    VALID_STATUSES,
    ArchiveResult,
    FeedbackLogger,
    FeedbackRecord,
    FeedbackStats,
    archiveOldFeedbackRecords,
    getFeedbackStats,
    logFeedback,
)
from feedback.db import initFeedbackDb


# =============================================================================
# 测试夹具
# =============================================================================

@pytest.fixture
def tempDb():
    """创建临时测试数据库。"""
    fd, dbPath = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(dbPath)

    initFeedbackDb(dbPath)

    yield dbPath

    if os.path.exists(dbPath):
        os.unlink(dbPath)


@pytest.fixture
def logger(tempDb):
    """创建 FeedbackLogger 实例。"""
    return FeedbackLogger(dbPath=tempDb)


def insertRecord(
    dbPath: str,
    feedbackId: str,
    feedbackType: str = "source",
    targetSystem: str = "s3",
    targetId: str = "src_001",
    action: str = "weight_adjust",
    status: str = STATUS_APPLIED,
    daysAgo: int = 0,
    beforeValue: float = 0.7,
    afterValue: float = 0.75,
) -> None:
    """直接插入反馈记录。"""
    now = datetime.now(timezone.utc)
    appliedAt = (now - timedelta(days=daysAgo)).isoformat()

    conn = sqlite3.connect(dbPath)
    try:
        conn.execute(
            """
            INSERT INTO feedback_records
                (feedbackId, predictionId, feedbackType, targetSystem, targetId,
                 action, beforeValue, afterValue, reason, accuracyScore, appliedAt, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                feedbackId, None, feedbackType, targetSystem, targetId,
                action, beforeValue, afterValue, "test", 0.85, appliedAt, status,
            ),
        )
        conn.commit()
    finally:
        conn.close()


# =============================================================================
# 数据类测试
# =============================================================================

class TestFeedbackRecord:
    """FeedbackRecord 数据类测试。"""

    def test_creation(self):
        """测试创建。"""
        r = FeedbackRecord(
            feedbackId="fb_001",
            feedbackType="source",
            targetSystem="s3",
            action="weight_adjust",
            appliedAt="2026-01-01",
        )
        assert r.feedbackId == "fb_001"
        assert r.feedbackType == "source"
        assert r.status == STATUS_APPLIED

    def test_defaults(self):
        """测试默认值。"""
        r = FeedbackRecord(
            feedbackId="fb_001",
            feedbackType="source",
            targetSystem="s3",
            action="weight_adjust",
            appliedAt="2026-01-01",
        )
        assert r.predictionId == ""
        assert r.targetId == ""
        assert r.beforeValue is None
        assert r.afterValue is None
        assert r.reason == ""
        assert r.accuracyScore is None

    def test_toDict(self):
        """测试 toDict。"""
        r = FeedbackRecord(
            feedbackId="fb_001",
            feedbackType="graph",
            targetSystem="kg",
            action="edge_calibrate",
            appliedAt="2026-01-01",
            targetId="edge_001",
            beforeValue=0.5,
            afterValue=0.55,
        )
        d = r.toDict()
        assert d["feedbackId"] == "fb_001"
        assert d["feedbackType"] == "graph"
        assert d["targetSystem"] == "kg"
        assert d["beforeValue"] == 0.5
        assert d["afterValue"] == 0.55


class TestFeedbackStats:
    """FeedbackStats 数据类测试。"""

    def test_defaults(self):
        """测试默认值。"""
        s = FeedbackStats()
        assert s.totalRecords == 0
        assert s.byType == {}
        assert s.bySystem == {}
        assert s.byStatus == {}
        assert s.byAction == {}
        assert s.dateRange == {}

    def test_toDict(self):
        """测试 toDict。"""
        s = FeedbackStats(
            totalRecords=10,
            byType={"source": 5, "graph": 5},
            bySystem={"s3": 5, "kg": 5},
        )
        d = s.toDict()
        assert d["totalRecords"] == 10
        assert d["byType"] == {"source": 5, "graph": 5}
        assert d["bySystem"] == {"s3": 5, "kg": 5}


class TestArchiveResult:
    """ArchiveResult 数据类测试。"""

    def test_defaults(self):
        """测试默认值。"""
        r = ArchiveResult()
        assert r.totalArchived == 0
        assert r.archivedByType == {}
        assert r.archivedAt == ""

    def test_toDict(self):
        """测试 toDict。"""
        r = ArchiveResult(
            totalArchived=5,
            archivedByType={"source": 3, "graph": 2},
            archivedAt="2026-01-01",
        )
        d = r.toDict()
        assert d["totalArchived"] == 5
        assert d["archivedByType"] == {"source": 3, "graph": 2}


# =============================================================================
# createRecord 测试
# =============================================================================

class TestCreateRecord:
    """createRecord 方法测试。"""

    def test_createRecord(self, logger):
        """测试创建记录对象。"""
        record = logger.createRecord(
            feedbackType="source",
            targetSystem="s3",
            action="weight_adjust",
            reason="准确率高",
            targetId="src_001",
            beforeValue=0.7,
            afterValue=0.75,
        )
        assert record.feedbackId.startswith("fb_")
        assert record.feedbackType == "source"
        assert record.targetSystem == "s3"
        assert record.action == "weight_adjust"
        assert record.reason == "准确率高"
        assert record.beforeValue == 0.7
        assert record.afterValue == 0.75
        assert record.status == STATUS_APPLIED
        assert record.appliedAt != ""

    def test_createRecord_defaultStatus(self, logger):
        """测试默认状态。"""
        record = logger.createRecord(
            feedbackType="graph",
            targetSystem="kg",
            action="edge_calibrate",
        )
        assert record.status == STATUS_APPLIED

    def test_createRecord_customStatus(self, logger):
        """测试自定义状态。"""
        record = logger.createRecord(
            feedbackType="prompt",
            targetSystem="layer3",
            action="prompt_iterate",
            status=STATUS_PENDING,
        )
        assert record.status == STATUS_PENDING


# =============================================================================
# logFeedback / logBatch 测试
# =============================================================================

class TestLogFeedback:
    """logFeedback 和 logBatch 方法测试。"""

    def test_logFeedback_success(self, logger, tempDb):
        """测试成功记录。"""
        record = logger.createRecord(
            feedbackType="source",
            targetSystem="s3",
            action="weight_adjust",
        )
        success = logger.logFeedback(record)
        assert success is True

        # 验证记录已写入
        records = logger.getRecords()
        assert len(records) == 1

    def test_logFeedback_withAllFields(self, logger, tempDb):
        """测试带所有字段的记录。"""
        record = FeedbackRecord(
            feedbackId="fb_001",
            feedbackType="source",
            targetSystem="s3",
            action="weight_adjust",
            appliedAt=datetime.now(timezone.utc).isoformat(),
            targetId="src_001",
            beforeValue=0.7,
            afterValue=0.75,
            reason="准确率高",
            accuracyScore=0.85,
        )
        success = logger.logFeedback(record)
        assert success is True

        records = logger.getRecords()
        assert records[0]["targetId"] == "src_001"
        assert records[0]["beforeValue"] == 0.7
        assert records[0]["afterValue"] == 0.75

    def test_logBatch(self, logger, tempDb):
        """测试批量记录。"""
        records = [
            logger.createRecord(
                feedbackType="source",
                targetSystem="s3",
                action="weight_adjust",
            )
            for _ in range(5)
        ]
        count = logger.logBatch(records)
        assert count == 5

        allRecords = logger.getRecords()
        assert len(allRecords) == 5

    def test_logBatch_emptyList(self, logger, tempDb):
        """测试空列表。"""
        count = logger.logBatch([])
        assert count == 0


# =============================================================================
# 查询方法测试
# =============================================================================

class TestQueryMethods:
    """查询方法测试。"""

    def test_getRecords_empty(self, logger, tempDb):
        """空数据库返回空列表。"""
        records = logger.getRecords()
        assert records == []

    def test_getRecords_all(self, logger, tempDb):
        """获取所有记录。"""
        for i in range(3):
            insertRecord(tempDb, f"fb_{i}")
        records = logger.getRecords()
        assert len(records) == 3

    def test_getRecords_filterByType(self, logger, tempDb):
        """按类型过滤。"""
        insertRecord(tempDb, "fb_001", feedbackType="source")
        insertRecord(tempDb, "fb_002", feedbackType="graph")
        records = logger.getRecords(feedbackType="source")
        assert len(records) == 1
        assert records[0]["feedbackType"] == "source"

    def test_getRecords_filterBySystem(self, logger, tempDb):
        """按系统过滤。"""
        insertRecord(tempDb, "fb_001", targetSystem="s3")
        insertRecord(tempDb, "fb_002", targetSystem="kg")
        records = logger.getRecords(targetSystem="kg")
        assert len(records) == 1
        assert records[0]["targetSystem"] == "kg"

    def test_getRecords_filterByStatus(self, logger, tempDb):
        """按状态过滤。"""
        insertRecord(tempDb, "fb_001", status=STATUS_APPLIED)
        insertRecord(tempDb, "fb_002", status=STATUS_ARCHIVED)
        records = logger.getRecords(status=STATUS_ARCHIVED)
        assert len(records) == 1
        assert records[0]["status"] == STATUS_ARCHIVED

    def test_getRecords_limit(self, logger, tempDb):
        """limit 参数。"""
        for i in range(10):
            insertRecord(tempDb, f"fb_{i}")
        records = logger.getRecords(limit=5)
        assert len(records) == 5

    def test_getRecordById_found(self, logger, tempDb):
        """按 ID 获取记录。"""
        insertRecord(tempDb, "fb_001")
        record = logger.getRecordById("fb_001")
        assert record is not None
        assert record["feedbackId"] == "fb_001"

    def test_getRecordById_notFound(self, logger, tempDb):
        """ID 不存在返回 None。"""
        record = logger.getRecordById("nonexistent")
        assert record is None


# =============================================================================
# getStats 测试
# =============================================================================

class TestGetStats:
    """getStats 方法测试。"""

    def test_emptyDb(self, logger, tempDb):
        """空数据库统计。"""
        stats = logger.getStats()
        assert stats.totalRecords == 0

    def test_withRecords(self, logger, tempDb):
        """有记录的统计。"""
        insertRecord(tempDb, "fb_001", feedbackType="source", targetSystem="s3")
        insertRecord(tempDb, "fb_002", feedbackType="graph", targetSystem="kg")
        stats = logger.getStats()
        assert stats.totalRecords == 2
        assert stats.byType == {"source": 1, "graph": 1}
        assert stats.bySystem == {"s3": 1, "kg": 1}

    def test_byStatus(self, logger, tempDb):
        """按状态统计。"""
        insertRecord(tempDb, "fb_001", status=STATUS_APPLIED)
        insertRecord(tempDb, "fb_002", status=STATUS_APPLIED)
        insertRecord(tempDb, "fb_003", status=STATUS_ARCHIVED)
        stats = logger.getStats()
        assert stats.byStatus == {STATUS_APPLIED: 2, STATUS_ARCHIVED: 1}

    def test_byAction(self, logger, tempDb):
        """按动作统计。"""
        insertRecord(tempDb, "fb_001", action="weight_adjust")
        insertRecord(tempDb, "fb_002", action="edge_calibrate")
        stats = logger.getStats()
        assert stats.byAction == {"weight_adjust": 1, "edge_calibrate": 1}

    def test_dateRange(self, logger, tempDb):
        """日期范围。"""
        insertRecord(tempDb, "fb_001", daysAgo=10)
        insertRecord(tempDb, "fb_002", daysAgo=1)
        stats = logger.getStats()
        assert "start" in stats.dateRange
        assert "end" in stats.dateRange


# =============================================================================
# archiveOldRecords 测试
# =============================================================================

class TestArchiveOldRecords:
    """archiveOldRecords 方法测试。"""

    def test_archiveOldRecords(self, logger, tempDb):
        """测试归档旧记录。"""
        # 插入旧记录（100 天前）
        insertRecord(tempDb, "fb_old", daysAgo=100)
        # 插入新记录（1 天前）
        insertRecord(tempDb, "fb_new", daysAgo=1)

        result = logger.archiveOldRecords(days=90)
        assert result.totalArchived == 1
        assert "source" in result.archivedByType

        # 验证旧记录已归档
        oldRecord = logger.getRecordById("fb_old")
        assert oldRecord["status"] == STATUS_ARCHIVED

        # 验证新记录未归档
        newRecord = logger.getRecordById("fb_new")
        assert newRecord["status"] == STATUS_APPLIED

    def test_archiveNoOldRecords(self, logger, tempDb):
        """没有旧记录时归档 0 条。"""
        insertRecord(tempDb, "fb_001", daysAgo=1)
        result = logger.archiveOldRecords(days=90)
        assert result.totalArchived == 0

    def test_archiveAlreadyArchived(self, logger, tempDb):
        """已归档的记录不重复归档。"""
        insertRecord(tempDb, "fb_001", daysAgo=100, status=STATUS_ARCHIVED)
        result = logger.archiveOldRecords(days=90)
        assert result.totalArchived == 0

    def test_archiveByType(self, logger, tempDb):
        """按类型统计归档。"""
        insertRecord(tempDb, "fb_001", daysAgo=100, feedbackType="source")
        insertRecord(tempDb, "fb_002", daysAgo=100, feedbackType="graph")
        result = logger.archiveOldRecords(days=90)
        assert result.totalArchived == 2
        assert result.archivedByType.get("source") == 1
        assert result.archivedByType.get("graph") == 1


# =============================================================================
# updateStatus 测试
# =============================================================================

class TestUpdateStatus:
    """updateStatus 方法测试。"""

    def test_updateStatus_success(self, logger, tempDb):
        """测试成功更新状态。"""
        insertRecord(tempDb, "fb_001")
        success = logger.updateStatus("fb_001", STATUS_ROLLED_BACK)
        assert success is True

        record = logger.getRecordById("fb_001")
        assert record["status"] == STATUS_ROLLED_BACK

    def test_updateStatus_invalidStatus(self, logger, tempDb):
        """无效状态抛出异常。"""
        insertRecord(tempDb, "fb_001")
        with pytest.raises(ValueError):
            logger.updateStatus("fb_001", "invalid_status")


# =============================================================================
# deleteRecords 测试
# =============================================================================

class TestDeleteRecords:
    """deleteRecords 方法测试。"""

    def test_deleteAll(self, logger, tempDb):
        """删除所有记录。"""
        for i in range(5):
            insertRecord(tempDb, f"fb_{i}")
        count = logger.deleteRecords()
        assert count == 5
        assert logger.getRecords() == []

    def test_deleteByType(self, logger, tempDb):
        """按类型删除。"""
        insertRecord(tempDb, "fb_001", feedbackType="source")
        insertRecord(tempDb, "fb_002", feedbackType="graph")
        count = logger.deleteRecords(feedbackType="source")
        assert count == 1
        records = logger.getRecords()
        assert len(records) == 1
        assert records[0]["feedbackType"] == "graph"

    def test_deleteByStatus(self, logger, tempDb):
        """按状态删除。"""
        insertRecord(tempDb, "fb_001", status=STATUS_ARCHIVED)
        insertRecord(tempDb, "fb_002", status=STATUS_APPLIED)
        count = logger.deleteRecords(status=STATUS_ARCHIVED)
        assert count == 1
        records = logger.getRecords()
        assert len(records) == 1

    def test_deleteBeforeDate(self, logger, tempDb):
        """按日期删除。"""
        insertRecord(tempDb, "fb_001", daysAgo=100)
        insertRecord(tempDb, "fb_002", daysAgo=1)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=50)).isoformat()
        count = logger.deleteRecords(beforeDate=cutoff)
        assert count == 1
        records = logger.getRecords()
        assert len(records) == 1


# =============================================================================
# exportRecords 测试
# =============================================================================

class TestExportRecords:
    """exportRecords 方法测试。"""

    def test_exportEmpty(self, logger, tempDb):
        """导出空数据库。"""
        result = logger.exportRecords()
        data = json.loads(result)
        assert data == []

    def test_exportAll(self, logger, tempDb):
        """导出所有记录。"""
        insertRecord(tempDb, "fb_001")
        insertRecord(tempDb, "fb_002")
        result = logger.exportRecords()
        data = json.loads(result)
        assert len(data) == 2

    def test_exportByType(self, logger, tempDb):
        """按类型导出。"""
        insertRecord(tempDb, "fb_001", feedbackType="source")
        insertRecord(tempDb, "fb_002", feedbackType="graph")
        result = logger.exportRecords(feedbackType="source")
        data = json.loads(result)
        assert len(data) == 1
        assert data[0]["feedbackType"] == "source"


# =============================================================================
# 模块级便捷函数测试
# =============================================================================

class TestModuleLevelFunctions:
    """模块级便捷函数测试。"""

    def test_logFeedback(self, tempDb):
        """测试 logFeedback 函数。"""
        success = logFeedback(
            feedbackType="source",
            targetSystem="s3",
            action="weight_adjust",
            reason="测试",
            dbPath=tempDb,
            targetId="src_001",
        )
        assert success is True

        logger = FeedbackLogger(dbPath=tempDb)
        records = logger.getRecords()
        assert len(records) == 1

    def test_getFeedbackStats(self, tempDb):
        """测试 getFeedbackStats 函数。"""
        insertRecord(tempDb, "fb_001")
        stats = getFeedbackStats(dbPath=tempDb)
        assert isinstance(stats, FeedbackStats)
        assert stats.totalRecords == 1

    def test_archiveOldFeedbackRecords(self, tempDb):
        """测试 archiveOldFeedbackRecords 函数。"""
        insertRecord(tempDb, "fb_001", daysAgo=100)
        result = archiveOldFeedbackRecords(days=90, dbPath=tempDb)
        assert isinstance(result, ArchiveResult)
        assert result.totalArchived == 1


# =============================================================================
# 常量测试
# =============================================================================

class TestConstants:
    """常量验证测试。"""

    def test_statusValues(self):
        """状态常量。"""
        assert STATUS_APPLIED == "applied"
        assert STATUS_ROLLED_BACK == "rolled_back"
        assert STATUS_PENDING == "pending"
        assert STATUS_ARCHIVED == "archived"

    def test_validStatuses(self):
        """有效状态集合。"""
        assert len(VALID_STATUSES) == 4
        assert STATUS_APPLIED in VALID_STATUSES
        assert STATUS_ARCHIVED in VALID_STATUSES

    def test_defaultArchiveDays(self):
        """默认归档天数。"""
        assert DEFAULT_ARCHIVE_DAYS == 90

    def test_defaultQueryLimit(self):
        """默认查询限制。"""
        assert DEFAULT_QUERY_LIMIT == 100
