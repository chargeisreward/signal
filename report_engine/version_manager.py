"""
Layer 4 报告引擎 — 报告版本管理器。

职责：
  - 创建报告新版本（修订/重发）
  - 查询版本历史
  - 恢复到历史版本
  - 版本对比（diff）
  - 自动版本号递增

版本管理流程：
  1. 报告首次归档 → version 1（隐式）
  2. 报告修订 → 创建 version 2（记录 changeReason）
  3. 报告重发 → 创建 version 3（记录 changeReason）
  4. 恢复历史版本 → 创建新版本（内容为历史版本内容）

使用示例：
    from report_engine.version_manager import VersionManager

    manager = VersionManager(dbPath)
    manager.createVersion("rpt_001", newMarkdown, "修正公司影响评分")
    versions = manager.listVersions("rpt_001")
    manager.restoreVersion("rpt_001", 2)
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog

from report_engine.db import DEFAULT_DB_PATH, getDb, initDb

logger = structlog.get_logger(__name__)


# =============================================================================
# 数据类
# =============================================================================
@dataclass
class ReportVersion:
    """报告版本。"""

    versionId: int
    reportId: str
    version: int
    markdown: str
    changeReason: str
    createdAt: str

    def toDict(self) -> Dict[str, Any]:
        """转为字典。"""
        return {
            "versionId": self.versionId,
            "reportId": self.reportId,
            "version": self.version,
            "markdown": self.markdown,
            "changeReason": self.changeReason,
            "createdAt": self.createdAt,
        }


@dataclass
class VersionDiff:
    """版本差异。"""

    fromVersion: int
    toVersion: int
    addedLines: List[str]
    removedLines: List[str]
    changedLines: List[str]
    summary: str


# =============================================================================
# 版本管理器
# =============================================================================
class VersionManager:
    """报告版本管理器。"""

    def __init__(self, dbPath: Optional[str] = None):
        """
        初始化版本管理器。

        Args:
            dbPath: 数据库路径（默认使用 DEFAULT_DB_PATH）
        """
        self.dbPath = dbPath or DEFAULT_DB_PATH
        initDb(self.dbPath)
        logger.info("version_manager_init", dbPath=self.dbPath)

    # =========================================================================
    # 创建版本
    # =========================================================================
    def createVersion(
        self,
        reportId: str,
        markdown: str,
        changeReason: str = "",
    ) -> Optional[ReportVersion]:
        """
        为报告创建新版本。

        Args:
            reportId: 报告 ID
            markdown: 新版本 Markdown 内容
            changeReason: 变更原因

        Returns:
            ReportVersion: 创建的版本（失败返回 None）
        """
        # 检查报告是否存在
        if not self._reportExists(reportId):
            logger.warning("version_create_failed", reason="report not found", reportId=reportId)
            return None

        # 获取当前最大版本号
        nextVersion = self._getNextVersion(reportId)

        now = datetime.now(timezone.utc).isoformat()

        with self._getDb() as conn:
            cursor = conn.execute(
                """
                INSERT INTO report_versions (reportId, version, markdown, changeReason, createdAt)
                VALUES (?, ?, ?, ?, ?)
                """,
                (reportId, nextVersion, markdown, changeReason, now),
            )
            conn.commit()
            versionId = cursor.lastrowid

        # 更新 reports 表的 markdown 为最新版本
        with self._getDb() as conn:
            conn.execute(
                "UPDATE reports SET markdown = ? WHERE reportId = ?",
                (markdown, reportId),
            )
            conn.commit()

        version = ReportVersion(
            versionId=versionId,
            reportId=reportId,
            version=nextVersion,
            markdown=markdown,
            changeReason=changeReason,
            createdAt=now,
        )

        logger.info(
            "version_created",
            reportId=reportId,
            version=nextVersion,
            changeReason=changeReason,
        )
        return version

    def createInitialVersion(
        self,
        reportId: str,
        markdown: str,
    ) -> Optional[ReportVersion]:
        """
        创建报告的初始版本（version 1）。

        Args:
            reportId: 报告 ID
            markdown: Markdown 内容

        Returns:
            ReportVersion: 创建的版本（已存在则返回 None）
        """
        # 检查是否已有版本
        existing = self.listVersions(reportId)
        if existing:
            logger.warning("initial_version_exists", reportId=reportId, version=existing[0].version)
            return None

        return self.createVersion(reportId, markdown, "初始版本")

    # =========================================================================
    # 查询版本
    # =========================================================================
    def listVersions(self, reportId: str) -> List[ReportVersion]:
        """
        列出报告的所有版本。

        Args:
            reportId: 报告 ID

        Returns:
            List[ReportVersion]: 版本列表（按版本号降序）
        """
        with self._getDb() as conn:
            rows = conn.execute(
                """
                SELECT * FROM report_versions
                WHERE reportId = ?
                ORDER BY version DESC
                """,
                (reportId,),
            ).fetchall()

        return [self._rowToVersion(row) for row in rows]

    def getVersion(self, reportId: str, version: int) -> Optional[ReportVersion]:
        """
        获取指定版本。

        Args:
            reportId: 报告 ID
            version: 版本号

        Returns:
            ReportVersion: 版本（不存在返回 None）
        """
        with self._getDb() as conn:
            row = conn.execute(
                """
                SELECT * FROM report_versions
                WHERE reportId = ? AND version = ?
                """,
                (reportId, version),
            ).fetchone()

        if not row:
            return None
        return self._rowToVersion(row)

    def getLatestVersion(self, reportId: str) -> Optional[ReportVersion]:
        """
        获取最新版本。

        Args:
            reportId: 报告 ID

        Returns:
            ReportVersion: 最新版本（无版本返回 None）
        """
        versions = self.listVersions(reportId)
        return versions[0] if versions else None

    def getVersionCount(self, reportId: str) -> int:
        """
        获取报告的版本数量。

        Args:
            reportId: 报告 ID

        Returns:
            int: 版本数量
        """
        with self._getDb() as conn:
            row = conn.execute(
                "SELECT COUNT(*) as cnt FROM report_versions WHERE reportId = ?",
                (reportId,),
            ).fetchone()
        return row["cnt"] if row else 0

    # =========================================================================
    # 恢复版本
    # =========================================================================
    def restoreVersion(
        self,
        reportId: str,
        version: int,
        changeReason: Optional[str] = None,
    ) -> Optional[ReportVersion]:
        """
        恢复到历史版本（创建新版本，内容为历史版本）。

        Args:
            reportId: 报告 ID
            version: 要恢复的历史版本号
            changeReason: 变更原因（默认自动生成）

        Returns:
            ReportVersion: 新创建的版本（失败返回 None）
        """
        historicalVersion = self.getVersion(reportId, version)
        if not historicalVersion:
            logger.warning("restore_failed", reason="version not found", reportId=reportId, version=version)
            return None

        reason = changeReason or f"恢复到版本 {version}"
        return self.createVersion(reportId, historicalVersion.markdown, reason)

    # =========================================================================
    # 版本对比
    # =========================================================================
    def diffVersions(
        self, reportId: str, fromVersion: int, toVersion: int
    ) -> Optional[VersionDiff]:
        """
        对比两个版本的差异。

        Args:
            reportId: 报告 ID
            fromVersion: 起始版本
            toVersion: 目标版本

        Returns:
            VersionDiff: 版本差异（失败返回 None）
        """
        fromVer = self.getVersion(reportId, fromVersion)
        toVer = self.getVersion(reportId, toVersion)

        if not fromVer or not toVer:
            return None

        fromLines = fromVer.markdown.split("\n")
        toLines = toVer.markdown.split("\n")

        addedLines: List[str] = []
        removedLines: List[str] = []
        changedLines: List[str] = []

        # 简单的逐行对比
        fromSet = set(fromLines)
        toSet = set(toLines)

        for line in toLines:
            if line not in fromSet and line.strip():
                addedLines.append(line)

        for line in fromLines:
            if line not in toSet and line.strip():
                removedLines.append(line)

        # 找出变化的行（位置相近但内容不同）
        maxLen = max(len(fromLines), len(toLines))
        for i in range(maxLen):
            fromLine = fromLines[i] if i < len(fromLines) else ""
            toLine = toLines[i] if i < len(toLines) else ""
            if fromLine and toLine and fromLine != toLine:
                if fromLine not in toSet and toLine not in fromSet:
                    changedLines.append(f"- {fromLine}")
                    changedLines.append(f"+ {toLine}")

        summary = f"版本 {fromVersion} → {toVersion}: +{len(addedLines)} -{len(removedLines)} ~{len(changedLines) // 2}"

        return VersionDiff(
            fromVersion=fromVersion,
            toVersion=toVersion,
            addedLines=addedLines,
            removedLines=removedLines,
            changedLines=changedLines,
            summary=summary,
        )

    # =========================================================================
    # 内部辅助方法
    # =========================================================================
    def _reportExists(self, reportId: str) -> bool:
        """检查报告是否存在。"""
        with self._getDb() as conn:
            row = conn.execute(
                "SELECT 1 FROM reports WHERE reportId = ?",
                (reportId,),
            ).fetchone()
        return row is not None

    def _getNextVersion(self, reportId: str) -> int:
        """获取下一个版本号。"""
        with self._getDb() as conn:
            row = conn.execute(
                "SELECT MAX(version) as maxVer FROM report_versions WHERE reportId = ?",
                (reportId,),
            ).fetchone()
        return (row["maxVer"] + 1) if row and row["maxVer"] else 1

    def _rowToVersion(self, row: sqlite3.Row) -> ReportVersion:
        """将数据库行转为版本对象。"""
        return ReportVersion(
            versionId=row["versionId"],
            reportId=row["reportId"],
            version=row["version"],
            markdown=row["markdown"],
            changeReason=row["changeReason"] or "",
            createdAt=row["createdAt"],
        )

    def _getDb(self) -> sqlite3.Connection:
        """获取数据库连接。"""
        conn = sqlite3.connect(self.dbPath)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn
