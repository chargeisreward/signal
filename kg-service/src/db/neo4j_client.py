"""
KG Service — Neo4j 连接与驱动管理模块。

提供异步 Neo4j 会话工厂和驱动管理。
所有 Cypher 操作通过 async session 进行，支持连接池和健康检查。

设计要点：
  - 使用 neo4j-driver 官方异步驱动
  - 全局单例驱动，懒加载
  - Mock 模式：无 Neo4j 服务时返回内存图，便于测试
  - 支持事务、批量写入、查询流式处理
"""

from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

import structlog

from src.config import settings

logger = structlog.get_logger(__name__)


# =============================================================================
# Mock 内存图（用于无 Neo4j 环境的测试）
# =============================================================================
class _MockGraph:
    """
    内存图模拟器，用于无 Neo4j 服务的环境。

    维护节点和边的内存结构，支持基本 Cypher 子集模拟。
    """

    def __init__(self):
        """初始化空内存图。"""
        self.nodes: Dict[str, Dict[str, Any]] = {}            # nodeId -> properties
        self.nodeLabels: Dict[str, List[str]] = {}            # nodeId -> labels
        self.edges: List[Dict[str, Any]] = []                 # [{fromId, toId, type, props}]
        self._nodeCounter: int = 0
        self._edgeCounter: int = 0

    def addNode(self, nodeId: str, labels: List[str], props: Dict[str, Any]) -> Dict[str, Any]:
        """
        添加或更新节点。

        Args:
            nodeId: 节点 ID
            labels: 节点标签列表
            props: 节点属性

        Returns:
            Dict: 节点完整属性
        """
        if nodeId not in self.nodes:
            self.nodes[nodeId] = {"nodeId": nodeId}
            self.nodeLabels[nodeId] = list(labels)
        self.nodes[nodeId].update(props)
        # 合并标签（去重）
        for label in labels:
            if label not in self.nodeLabels[nodeId]:
                self.nodeLabels[nodeId].append(label)
        return dict(self.nodes[nodeId])

    def getNode(self, nodeId: str) -> Optional[Dict[str, Any]]:
        """获取节点属性。"""
        return self.nodes.get(nodeId)

    def removeNode(self, nodeId: str) -> bool:
        """删除节点（同时删除相关边）。"""
        if nodeId not in self.nodes:
            return False
        del self.nodes[nodeId]
        del self.nodeLabels[nodeId]
        self.edges = [e for e in self.edges if e["fromId"] != nodeId and e["toId"] != nodeId]
        return True

    def addEdge(
        self,
        fromId: str,
        toId: str,
        edgeType: str,
        props: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        添加或更新边。

        Args:
            fromId: 起点节点 ID
            toId: 终点节点 ID
            edgeType: 边类型（如 SUPPLIED_BY）
            props: 边属性

        Returns:
            Dict: 边完整属性（含 edgeId）
        """
        props = props or {}
        # 查找已有边
        for edge in self.edges:
            if (
                edge["fromId"] == fromId
                and edge["toId"] == toId
                and edge["type"] == edgeType
            ):
                edge["props"].update(props)
                return dict(edge["props"])

        self._edgeCounter += 1
        edgeId = props.get("edgeId", f"edge_{self._edgeCounter:06d}")
        newEdge = {
            "edgeId": edgeId,
            "fromId": fromId,
            "toId": toId,
            "type": edgeType,
            "props": {"edgeId": edgeId, **props},
        }
        self.edges.append(newEdge)
        return dict(newEdge["props"])

    def getEdges(
        self,
        fromId: Optional[str] = None,
        toId: Optional[str] = None,
        edgeType: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        查询边。

        Args:
            fromId: 起点过滤（None 表示不过滤）
            toId: 终点过滤
            edgeType: 类型过滤

        Returns:
            List[Dict]: 匹配的边列表
        """
        result = []
        for edge in self.edges:
            if fromId is not None and edge["fromId"] != fromId:
                continue
            if toId is not None and edge["toId"] != toId:
                continue
            if edgeType is not None and edge["type"] != edgeType:
                continue
            result.append({
                "edgeId": edge["props"].get("edgeId"),
                "fromId": edge["fromId"],
                "toId": edge["toId"],
                "type": edge["type"],
                "props": dict(edge["props"]),
            })
        return result

    def removeEdge(self, edgeId: str) -> bool:
        """删除边。"""
        before = len(self.edges)
        self.edges = [e for e in self.edges if e["props"].get("edgeId") != edgeId]
        return len(self.edges) < before

    def countNodes(self) -> int:
        """返回节点总数。"""
        return len(self.nodes)

    def countEdges(self) -> int:
        """返回边总数。"""
        return len(self.edges)

    def clear(self) -> None:
        """清空图。"""
        self.nodes.clear()
        self.nodeLabels.clear()
        self.edges.clear()
        self._nodeCounter = 0
        self._edgeCounter = 0

    def findNodes(self, label: Optional[str] = None, **props) -> List[Dict[str, Any]]:
        """
        按标签和属性查找节点。

        Args:
            label: 节点标签
            **props: 属性匹配条件

        Returns:
            List[Dict]: 匹配的节点列表
        """
        result = []
        for nodeId, nodeProps in self.nodes.items():
            if label is not None and label not in self.nodeLabels.get(nodeId, []):
                continue
            match = True
            for key, value in props.items():
                if nodeProps.get(key) != value:
                    match = False
                    break
            if match:
                result.append(dict(nodeProps))
        return result


# 全局 Mock 图（仅在 mock 模式下使用）
_mockGraph: Optional[_MockGraph] = None


def getMockGraph() -> _MockGraph:
    """
    获取全局 Mock 图单例。

    Returns:
        _MockGraph: Mock 内存图实例
    """
    global _mockGraph
    if _mockGraph is None:
        _mockGraph = _MockGraph()
    return _mockGraph


def isMockMode() -> bool:
    """
    判断是否为 Mock 模式。

    Mock 模式启用条件：
      - 环境变量 NEO4J_HOST=mock，或
      - neo4j-driver 未安装，或
      - 连接 Neo4j 失败时降级

    Returns:
        bool: True 表示使用 Mock 模式
    """
    if settings.neo4jHost.lower() == "mock":
        return True
    try:
        import neo4j  # noqa: F401
        return False
    except ImportError:
        return True


# =============================================================================
# Neo4j 客户端
# =============================================================================
class Neo4jClient:
    """
    Neo4j 异步客户端。

    封装 neo4j-driver 的异步 API，提供：
      - 连接管理（驱动懒加载、连接池）
      - Cypher 查询（run / runMany / stream）
      - 事务支持
      - Mock 模式降级

    使用方式：
        client = Neo4jClient()
        result = await client.run("MATCH (n:Company) RETURN n LIMIT 10")
    """

    def __init__(
        self,
        *,
        host: Optional[str] = None,
        port: Optional[int] = None,
        user: Optional[str] = None,
        password: Optional[str] = None,
        database: Optional[str] = None,
    ):
        """
        初始化 Neo4j 客户端。

        Args:
            host: Neo4j 主机名（None 使用 settings）
            port: Neo4j 端口
            user: 用户名
            password: 密码
            database: 数据库名
        """
        self.host = host or settings.neo4jHost
        self.port = port or settings.neo4jPort
        self.user = user or settings.neo4jUser
        self.password = password or settings.neo4jPassword
        self.database = database or settings.neo4jDatabase
        self._driver = None
        self._mockMode: Optional[bool] = None

    @property
    def mockMode(self) -> bool:
        """是否为 Mock 模式（懒加载判断）。"""
        if self._mockMode is None:
            self._mockMode = isMockMode()
        return self._mockMode

    def getDriver(self):
        """
        获取 Neo4j 驱动实例。

        Mock 模式返回 None。

        Returns:
            neo4j.AsyncDriver 或 None
        """
        if self.mockMode:
            return None
        if self._driver is None:
            from neo4j import AsyncGraphDatabase

            uri = f"bolt://{self.host}:{self.port}"
            self._driver = AsyncGraphDatabase.driver(
                uri,
                auth=(self.user, self.password),
                max_connection_pool_size=50,
                connection_acquisition_timeout=30,
            )
            logger.info(
                "neo4jDriverCreated",
                host=self.host,
                port=self.port,
                database=self.database,
            )
        return self._driver

    async def verifyConnectivity(self) -> bool:
        """
        验证 Neo4j 连接可用性。

        Returns:
            bool: True 表示连接正常
        """
        if self.mockMode:
            return True
        try:
            driver = self.getDriver()
            await driver.verify_connectivity()
            logger.info("neo4jConnectivityOk", host=self.host)
            return True
        except Exception as exc:
            logger.error("neo4jConnectivityFailed", host=self.host, error=str(exc))
            return False

    async def run(
        self,
        query: str,
        parameters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        执行 Cypher 查询并返回结果列表。

        Args:
            query: Cypher 查询语句
            parameters: 查询参数

        Returns:
            List[Dict]: 查询结果列表（每条记录转为 dict）
        """
        parameters = parameters or {}

        if self.mockMode:
            return self._mockRun(query, parameters)

        driver = self.getDriver()
        result = []
        async with driver.session(database=self.database) as session:
            records = await session.run(query, parameters)
            async for record in records:
                result.append(dict(record))
        return result

    async def runOne(
        self,
        query: str,
        parameters: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        执行 Cypher 查询并返回首条结果。

        Args:
            query: Cypher 查询语句
            parameters: 查询参数

        Returns:
            Dict 或 None: 首条结果，无结果返回 None
        """
        result = await self.run(query, parameters)
        return result[0] if result else None

    async def runMany(
        self,
        query: str,
        parametersList: List[Dict[str, Any]],
    ) -> int:
        """
        批量执行 Cypher 查询（事务内）。

        Args:
            query: Cypher 查询语句（使用 $param 占位符）
            parametersList: 参数列表，每个元素对应一次执行

        Returns:
            int: 影响的记录数（近似）
        """
        if not parametersList:
            return 0

        if self.mockMode:
            count = 0
            for params in parametersList:
                self._mockRun(query, params)
                count += 1
            return count

        driver = self.getDriver()
        totalAffected = 0
        async with driver.session(database=self.database) as session:
            # 分批事务，避免单事务过大
            batchSize = 500
            for i in range(0, len(parametersList), batchSize):
                batch = parametersList[i : i + batchSize]
                async with session.begin_transaction() as tx:
                    for params in batch:
                        await tx.run(query, params)
                        totalAffected += 1
                    await tx.commit()
        return totalAffected

    async def stream(
        self,
        query: str,
        parameters: Optional[Dict[str, Any]] = None,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """
        流式执行 Cypher 查询，逐条 yield 结果。

        适用于大结果集查询，避免一次性加载到内存。

        Args:
            query: Cypher 查询语句
            parameters: 查询参数

        Yields:
            Dict: 每条记录转为 dict
        """
        parameters = parameters or {}

        if self.mockMode:
            for record in self._mockRun(query, parameters):
                yield record
            return

        driver = self.getDriver()
        async with driver.session(database=self.database) as session:
            result = await session.run(query, parameters)
            async for record in result:
                yield dict(record)

    async def close(self) -> None:
        """关闭驱动连接。"""
        if self._driver is not None:
            await self._driver.close()
            self._driver = None
            logger.info("neo4jDriverClosed")

    # =========================================================================
    # Mock 模式 Cypher 子集模拟
    # =========================================================================
    def _mockRun(
        self,
        query: str,
        parameters: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Mock 模式下执行 Cypher 查询（仅支持常用子集）。

        支持的 Cypher 模式：
          - MERGE (n:Label {nodeId: $nodeId}) SET n.xxx = $yyy
          - MATCH (n:Label) RETURN n
          - MATCH (a)-[r:TYPE]->(b) MERGE ...
          - MATCH (n) RETURN count(n)

        Args:
            query: Cypher 查询语句
            parameters: 查询参数

        Returns:
            List[Dict]: 模拟查询结果
        """
        graph = getMockGraph()
        queryUpper = query.strip().upper()

        try:
            if queryUpper.startswith("MERGE") or queryUpper.startswith("CREATE"):
                return self._mockMerge(query, parameters, graph)
            elif "COUNT(" in queryUpper:
                return [{"count": graph.countNodes()}] if "NODE" in queryUpper else [{"count": graph.countEdges()}]
            elif queryUpper.startswith("MATCH"):
                return self._mockMatch(query, parameters, graph)
            else:
                return []
        except Exception as exc:
            logger.warning("mockCypherError", query=query[:100], error=str(exc))
            return []

    def _mockMerge(
        self,
        query: str,
        parameters: Dict[str, Any],
        graph: _MockGraph,
    ) -> List[Dict[str, Any]]:
        """
        模拟 MERGE/CREATE 语句。

        简化实现：从 parameters 中提取 nodeId 和属性，写入内存图。
        """
        # 提取标签
        label = None
        for knownLabel in [
            "Company", "Product", "Technology", "Facility",
            "Market", "Metric", "Event", "Region",
        ]:
            if f":{knownLabel}" in query:
                label = knownLabel
                break

        # 提取 nodeId
        nodeId = parameters.get("nodeId")
        if not nodeId:
            # 尝试从其他参数推断
            for key in ["name", "code", "eventId"]:
                if key in parameters:
                    nodeId = f"{label.lower()}_{parameters[key].lower().replace(' ', '_')}"
                    break

        if not nodeId or not label:
            return []

        # 过滤系统参数
        props = {
            k: v for k, v in parameters.items()
            if k not in {"nodeId"} and v is not None
        }
        graph.addNode(nodeId, [label], {"nodeId": nodeId, **props})
        return [{"nodeId": nodeId, **props}]

    def _mockMatch(
        self,
        query: str,
        parameters: Dict[str, Any],
        graph: _MockGraph,
    ) -> List[Dict[str, Any]]:
        """模拟 MATCH 查询。"""
        # 提取标签
        label = None
        for knownLabel in [
            "Company", "Product", "Technology", "Facility",
            "Market", "Metric", "Event", "Region",
        ]:
            if f":{knownLabel}" in query:
                label = knownLabel
                break

        if label is None:
            # 无标签查询，返回所有节点
            return list(graph.nodes.values())

        # 提取过滤参数
        filters = {
            k: v for k, v in parameters.items()
            if k in {"nodeId", "name", "code", "ticker", "category", "status"}
        }
        return graph.findNodes(label=label, **filters)


# =============================================================================
# 全局客户端单例
# =============================================================================
neo4jClient = Neo4jClient()


# =============================================================================
# 便捷查询函数
# =============================================================================
async def executeCypher(
    query: str,
    parameters: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """
    便捷函数：执行 Cypher 查询。

    Args:
        query: Cypher 查询语句
        parameters: 查询参数

    Returns:
        List[Dict]: 查询结果
    """
    return await neo4jClient.run(query, parameters)


async def executeCypherOne(
    query: str,
    parameters: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    便捷函数：执行 Cypher 查询并返回首条结果。

    Args:
        query: Cypher 查询语句
        parameters: 查询参数

    Returns:
        Dict 或 None
    """
    return await neo4jClient.runOne(query, parameters)


async def executeCypherMany(
    query: str,
    parametersList: List[Dict[str, Any]],
) -> int:
    """
    便捷函数：批量执行 Cypher 查询。

    Args:
        query: Cypher 查询语句
        parametersList: 参数列表

    Returns:
        int: 影响记录数
    """
    return await neo4jClient.runMany(query, parametersList)


async def checkNeo4jHealth() -> bool:
    """
    检查 Neo4j 连接健康状态。

    Returns:
        bool: True 表示连接正常
    """
    return await neo4jClient.verifyConnectivity()
