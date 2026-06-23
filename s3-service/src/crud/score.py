"""
S3 Service — 评分 CRUD 操作

提供 SignalScore 表的数据库操作方法，包括：
  - upsert: 插入或更新评分（ON CONFLICT）
  - getBySignalId: 根据信号 ID 查询评分
  - list: 分页查询评分列表
  - getHighScore: 获取高分信号
  - getStats: 获取评分统计
  - delete: 删除评分
"""

from datetime import datetime
from typing import Optional, List, Dict, Any
from sqlalchemy import select, func, delete, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.db.models import SignalScore, Signal


class ScoreCrud:
    """
    信号评分 CRUD 操作类。

    所有方法均为异步，接受 AsyncSession 参数。
    """

    async def upsert(
        self,
        db: AsyncSession,
        *,
        signalId: str,
        authorityScore: float,
        freshnessScore: float,
        specificityScore: float,
        corroborationScore: float,
        conflictScore: float,
        extractionScore: float,
        compositeScore: float,
        effectiveWeight: float,
        decayedAt: Optional[datetime] = None,
    ) -> SignalScore:
        """
        插入或更新评分（PostgreSQL ON CONFLICT 语义）。

        Args:
            db: 异步数据库会话
            signalId: 信号 ID
            authorityScore: 权威性评分
            freshnessScore: 时效性评分
            specificityScore: 具体性评分
            corroborationScore: 佐证度评分
            conflictScore: 冲突度评分
            extractionScore: 提取置信度评分
            compositeScore: 综合分
            effectiveWeight: 有效权重
            decayedAt: 衰减计算时间

        Returns:
            SignalScore: 评分对象
        """
        stmt = (
            pg_insert(SignalScore)
            .values(
                signalId=signalId,
                authorityScore=authorityScore,
                freshnessScore=freshnessScore,
                specificityScore=specificityScore,
                corroborationScore=corroborationScore,
                conflictScore=conflictScore,
                extractionScore=extractionScore,
                compositeScore=compositeScore,
                effectiveWeight=effectiveWeight,
                decayedAt=decayedAt,
            )
            .on_conflict_do_update(
                index_elements=["signalId"],
                set_={
                    "authorityScore": authorityScore,
                    "freshnessScore": freshnessScore,
                    "specificityScore": specificityScore,
                    "corroborationScore": corroborationScore,
                    "conflictScore": conflictScore,
                    "extractionScore": extractionScore,
                    "compositeScore": compositeScore,
                    "effectiveWeight": effectiveWeight,
                    "decayedAt": decayedAt,
                },
            )
            .returning(SignalScore)
        )
        result = await db.execute(stmt)
        await db.flush()
        return result.scalar_one()

    async def getBySignalId(self, db: AsyncSession, signalId: str) -> Optional[SignalScore]:
        """
        根据信号 ID 查询评分。

        Args:
            db: 异步数据库会话
            signalId: 信号 ID

        Returns:
            Optional[SignalScore]: 评分对象，不存在则返回 None
        """
        result = await db.execute(
            select(SignalScore).where(SignalScore.signalId == signalId)
        )
        return result.scalar_one_or_none()

    async def list(
        self,
        db: AsyncSession,
        *,
        minScore: Optional[float] = None,
        maxScore: Optional[float] = None,
        page: int = 1,
        pageSize: int = 20,
    ) -> tuple[List[SignalScore], int]:
        """
        分页查询评分列表。

        Args:
            db: 异步数据库会话
            minScore: 最低综合分过滤
            maxScore: 最高综合分过滤
            page: 页码
            pageSize: 每页大小

        Returns:
            tuple[List[SignalScore], int]: (评分列表, 总数)
        """
        conditions = []
        if minScore is not None:
            conditions.append(SignalScore.compositeScore >= minScore)
        if maxScore is not None:
            conditions.append(SignalScore.compositeScore <= maxScore)

        # 查询总数
        countStmt = select(func.count()).select_from(SignalScore)
        if conditions:
            countStmt = countStmt.where(*conditions)
        totalResult = await db.execute(countStmt)
        total = totalResult.scalar_one()

        # 查询分页数据
        offset = (page - 1) * pageSize
        listStmt = select(SignalScore).order_by(SignalScore.compositeScore.desc())
        if conditions:
            listStmt = listStmt.where(*conditions)
        listStmt = listStmt.offset(offset).limit(pageSize)

        result = await db.execute(listStmt)
        items = list(result.scalars().all())

        return items, total

    async def getHighScore(
        self,
        db: AsyncSession,
        *,
        minScore: float = 70.0,
        limit: int = 20,
    ) -> List[SignalScore]:
        """
        获取高分信号评分列表。

        Args:
            db: 异步数据库会话
            minScore: 最低综合分阈值
            limit: 返回上限

        Returns:
            List[SignalScore]: 高分评分列表
        """
        stmt = (
            select(SignalScore)
            .where(SignalScore.compositeScore >= minScore)
            .order_by(SignalScore.compositeScore.desc())
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def getStats(self, db: AsyncSession) -> Dict[str, Any]:
        """
        获取评分统计信息。

        Args:
            db: 异步数据库会话

        Returns:
            Dict: 统计数据
        """
        # 总数
        totalStmt = select(func.count()).select_from(SignalScore)
        totalResult = await db.execute(totalStmt)
        totalScored = totalResult.scalar_one()

        if totalScored == 0:
            return {
                "totalScored": 0,
                "avgComposite": 0.0,
                "avgAuthority": 0.0,
                "avgFreshness": 0.0,
                "avgSpecificity": 0.0,
                "avgCorroboration": 0.0,
                "avgConflict": 0.0,
                "avgExtraction": 0.0,
                "highScoreCount": 0,
            }

        # 平均分
        avgStmt = select(
            func.avg(SignalScore.compositeScore).label("avgComposite"),
            func.avg(SignalScore.authorityScore).label("avgAuthority"),
            func.avg(SignalScore.freshnessScore).label("avgFreshness"),
            func.avg(SignalScore.specificityScore).label("avgSpecificity"),
            func.avg(SignalScore.corroborationScore).label("avgCorroboration"),
            func.avg(SignalScore.conflictScore).label("avgConflict"),
            func.avg(SignalScore.extractionScore).label("avgExtraction"),
        )
        avgResult = await db.execute(avgStmt)
        avgRow = avgResult.one()

        # 高分信号数
        highStmt = select(func.count()).select_from(SignalScore).where(
            SignalScore.compositeScore >= 70
        )
        highResult = await db.execute(highStmt)
        highScoreCount = highResult.scalar_one()

        return {
            "totalScored": totalScored,
            "avgComposite": round(float(avgRow.avgComposite or 0), 2),
            "avgAuthority": round(float(avgRow.avgAuthority or 0), 2),
            "avgFreshness": round(float(avgRow.avgFreshness or 0), 2),
            "avgSpecificity": round(float(avgRow.avgSpecificity or 0), 2),
            "avgCorroboration": round(float(avgRow.avgCorroboration or 0), 2),
            "avgConflict": round(float(avgRow.avgConflict or 0), 2),
            "avgExtraction": round(float(avgRow.avgExtraction or 0), 2),
            "highScoreCount": highScoreCount,
        }

    async def delete(self, db: AsyncSession, signalId: str) -> bool:
        """
        删除评分。

        Args:
            db: 异步数据库会话
            signalId: 信号 ID

        Returns:
            bool: True 表示删除成功
        """
        stmt = delete(SignalScore).where(SignalScore.signalId == signalId)
        result = await db.execute(stmt)
        await db.flush()
        return result.rowcount > 0


# 全局 CRUD 单例
scoreCrud = ScoreCrud()
