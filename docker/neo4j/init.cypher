// =============================================================================
// Loop Engineering 产业版 — Neo4j 初始化脚本
// 创建约束、索引和基础数据
// 执行方式：cat init.cypher | cypher-shell -u neo4j -p password
// =============================================================================

// ---- 创建约束（保证节点唯一性）----
CREATE CONSTRAINT company_id IF NOT EXISTS FOR (n:Company) REQUIRE n.nodeId IS UNIQUE;
CREATE CONSTRAINT product_id IF NOT EXISTS FOR (n:Product) REQUIRE n.nodeId IS UNIQUE;
CREATE CONSTRAINT technology_id IF NOT EXISTS FOR (n:Technology) REQUIRE n.nodeId IS UNIQUE;
CREATE CONSTRAINT facility_id IF NOT EXISTS FOR (n:Facility) REQUIRE n.nodeId IS UNIQUE;
CREATE CONSTRAINT market_id IF NOT EXISTS FOR (n:Market) REQUIRE n.nodeId IS UNIQUE;
CREATE CONSTRAINT metric_id IF NOT EXISTS FOR (n:Metric) REQUIRE n.nodeId IS UNIQUE;
CREATE CONSTRAINT event_id IF NOT EXISTS FOR (n:Event) REQUIRE n.nodeId IS UNIQUE;
CREATE CONSTRAINT region_id IF NOT EXISTS FOR (n:Region) REQUIRE n.nodeId IS UNIQUE;

// ---- 创建索引（加速查询）----
CREATE INDEX company_ticker IF NOT EXISTS FOR (n:Company) ON (n.ticker);
CREATE INDEX company_name IF NOT EXISTS FOR (n:Company) ON (n.name);
CREATE INDEX product_name IF NOT EXISTS FOR (n:Product) ON (n.name);
CREATE INDEX technology_category IF NOT EXISTS FOR (n:Technology) ON (n.category);
CREATE INDEX region_code IF NOT EXISTS FOR (n:Region) ON (n.code);

// ---- 创建区域节点 ----
MERGE (r:Region {nodeId: 'region_us', code: 'US', name: '美国'});
MERGE (r:Region {nodeId: 'region_cn', code: 'CN', name: '中国'});
MERGE (r:Region {nodeId: 'region_tw', code: 'TW', name: '台湾'});
MERGE (r:Region {nodeId: 'region_kr', code: 'KR', name: '韩国'});
MERGE (r:Region {nodeId: 'region_jp', code: 'JP', name: '日本'});
MERGE (r:Region {nodeId: 'region_eu', code: 'EU', name: '欧洲'});

// ---- 创建核心公司节点 ----
// 美国
MERGE (c:Company {nodeId: 'co_nvidia', name: 'NVIDIA', ticker: 'NVDA', region: 'US', type: 'fabless'});
MERGE (c:Company {nodeId: 'co_amd', name: 'AMD', ticker: 'AMD', region: 'US', type: 'fabless'});
MERGE (c:Company {nodeId: 'co_broadcom', name: 'Broadcom', ticker: 'AVGO', region: 'US', type: 'fabless'});
MERGE (c:Company {nodeId: 'co_microsoft', name: 'Microsoft', ticker: 'MSFT', region: 'US', type: 'cloud'});
MERGE (c:Company {nodeId: 'co_amazon', name: 'Amazon AWS', ticker: 'AMZN', region: 'US', type: 'cloud'});
MERGE (c:Company {nodeId: 'co_google', name: 'Google', ticker: 'GOOGL', region: 'US', type: 'cloud'});
MERGE (c:Company {nodeId: 'co_micron', name: 'Micron', ticker: 'MU', region: 'US', type: 'memory'});

// 台湾
MERGE (c:Company {nodeId: 'co_tsmc', name: 'TSMC', ticker: 'TSM', region: 'TW', type: 'foundry'});
MERGE (c:Company {nodeId: 'co_ase', name: 'ASE Group', ticker: 'ASX', region: 'TW', type: 'packaging'});

// 韩国
MERGE (c:Company {nodeId: 'co_skhynix', name: 'SK Hynix', ticker: '000660.KS', region: 'KR', type: 'memory'});
MERGE (c:Company {nodeId: 'co_samsung', name: 'Samsung Electronics', ticker: '005930.KS', region: 'KR', type: 'memory'});

// 日本
MERGE (c:Company {nodeId: 'co_asml', name: 'ASML', ticker: 'ASML', region: 'EU', type: 'equipment'});

// 中国
MERGE (c:Company {nodeId: 'co_smic', name: '中芯国际', ticker: '688981.SH', region: 'CN', type: 'foundry'});
MERGE (c:Company {nodeId: 'co_haiguang', name: '海光信息', ticker: '688041.SH', region: 'CN', type: 'fabless'});
MERGE (c:Company {nodeId: 'co_cambricon', name: '寒武纪', ticker: '688256.SH', region: 'CN', type: 'fabless'});
MERGE (c:Company {nodeId: 'co_foxconn', name: '工业富联', ticker: '601138.SH', region: 'CN', type: 'manufacturing'});
MERGE (c:Company {nodeId: 'co_zhongji', name: '中际旭创', ticker: '300308.SZ', region: 'CN', type: 'optical'});
MERGE (c:Company {nodeId: 'co_changdian', name: '长电科技', ticker: '600584.SH', region: 'CN', type: 'packaging'});

// ---- 创建产品节点 ----
MERGE (p:Product {nodeId: 'prod_h100', name: 'NVIDIA H100', category: 'GPU', company: 'NVIDIA'});
MERGE (p:Product {nodeId: 'prod_h200', name: 'NVIDIA H200', category: 'GPU', company: 'NVIDIA'});
MERGE (p:Product {nodeId: 'prod_b200', name: 'NVIDIA B200', category: 'GPU', company: 'NVIDIA'});
MERGE (p:Product {nodeId: 'prod_mi300', name: 'AMD MI300X', category: 'GPU', company: 'AMD'});
MERGE (p:Product {nodeId: 'prod_hbm3e', name: 'HBM3E', category: 'HBM'});
MERGE (p:Product {nodeId: 'prod_hbm4', name: 'HBM4', category: 'HBM'});
MERGE (p:Product {nodeId: 'prod_cowos', name: 'CoWoS', category: 'Packaging'});
MERGE (p:Product {nodeId: 'prod_800g_optical', name: '800G Optical Module', category: 'Optical'});

// ---- 创建技术节点 ----
MERGE (t:Technology {nodeId: 'tech_hbm', name: 'HBM', category: 'memory'});
MERGE (t:Technology {nodeId: 'tech_cowos', name: 'CoWoS', category: 'packaging'});
MERGE (t:Technology {nodeId: 'tech_3nm', name: '3nm Process', category: 'process'});
MERGE (t:Technology {nodeId: 'tech_2nm', name: '2nm Process', category: 'process'});
MERGE (t:Technology {nodeId: 'tech_transformer', name: 'Transformer', category: 'architecture'});
MERGE (t:Technology {nodeId: 'tech_moe', name: 'Mixture of Experts', category: 'architecture'});

// ---- 创建静态边：公司-区域 ----
MATCH (c:Company {nodeId: 'co_nvidia'}), (r:Region {nodeId: 'region_us'}) MERGE (c)-[:LOCATED_IN]->(r);
MATCH (c:Company {nodeId: 'co_tsmc'}), (r:Region {nodeId: 'region_tw'}) MERGE (c)-[:LOCATED_IN]->(r);
MATCH (c:Company {nodeId: 'co_skhynix'}), (r:Region {nodeId: 'region_kr'}) MERGE (c)-[:LOCATED_IN]->(r);
MATCH (c:Company {nodeId: 'co_smic'}), (r:Region {nodeId: 'region_cn'}) MERGE (c)-[:LOCATED_IN]->(r);

// ---- 创建静态边：公司-产品 ----
MATCH (c:Company {nodeId: 'co_nvidia'}), (p:Product {nodeId: 'prod_h100'}) MERGE (c)-[:MANUFACTURES]->(p);
MATCH (c:Company {nodeId: 'co_nvidia'}), (p:Product {nodeId: 'prod_h200'}) MERGE (c)-[:MANUFACTURES]->(p);
MATCH (c:Company {nodeId: 'co_amd'}), (p:Product {nodeId: 'prod_mi300'}) MERGE (c)-[:MANUFACTURES]->(p);

// ---- 创建动态边：供应链关系（含 baseWeight）----
// HBM → GPU
MATCH (p1:Product {nodeId: 'prod_hbm3e'}), (p2:Product {nodeId: 'prod_h100'})
MERGE (p1)-[e:SUPPLIED_BY {baseWeight: 0.95, dynamicWeight: 0.95, constraint: 0.90, updatedAt: datetime()}]->(p2);

// CoWoS → GPU
MATCH (p1:Product {nodeId: 'prod_cowos'}), (p2:Product {nodeId: 'prod_h100'})
MERGE (p1)-[e:SUPPLIED_BY {baseWeight: 0.90, dynamicWeight: 0.90, constraint: 0.85, updatedAt: datetime()}]->(p2);

// ---- 创建指标节点 ----
MERGE (m:Metric {nodeId: 'metric_gpu_supply', name: 'GPU Supply', unit: 'units'});
MERGE (m:Metric {nodeId: 'metric_hbm_supply', name: 'HBM Supply', unit: 'units'});
MERGE (m:Metric {nodeId: 'metric_cloud_capex', name: 'Cloud Capex', unit: 'USD'});
MERGE (m:Metric {nodeId: 'metric_token_demand', name: 'Token Demand', unit: 'tokens'});
MERGE (m:Metric {nodeId: 'metric_gpu_price', name: 'GPU Price', unit: 'USD'});
MERGE (m:Metric {nodeId: 'metric_hbm_price', name: 'HBM Price', unit: 'USD'});

// ---- 创建动态边：指标驱动关系 ----
MATCH (m1:Metric {nodeId: 'metric_gpu_supply'}), (m2:Metric {nodeId: 'metric_cloud_capex'})
MERGE (m1)-[e:DRIVES {baseWeight: 0.85, dynamicWeight: 0.85, direction: 'positive', updatedAt: datetime()}]->(m2);

MATCH (m1:Metric {nodeId: 'metric_hbm_supply'}), (m2:Metric {nodeId: 'metric_gpu_supply'})
MERGE (m1)-[e:DRIVES {baseWeight: 0.90, dynamicWeight: 0.90, direction: 'positive', updatedAt: datetime()}]->(m2);

MATCH (m1:Metric {nodeId: 'metric_cloud_capex'}), (m2:Metric {nodeId: 'metric_token_demand'})
MERGE (m1)-[e:DRIVES {baseWeight: 0.80, dynamicWeight: 0.80, direction: 'positive', updatedAt: datetime()}]->(m2);

// ---- 验证初始化结果 ----
MATCH (n) RETURN count(n) AS totalNodes;
MATCH ()-[r]->() RETURN count(r) AS totalRelationships;
