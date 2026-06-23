\echo === 信源列表 ===
SELECT "sourceId", "sourceName", "sourceType", tier, "authorityScore", "reliabilityScore"
FROM sources
ORDER BY tier, "sourceName";

\echo === 信号总数 ===
SELECT COUNT(*) AS signal_count FROM signals;

\echo === 事件总数 ===
SELECT COUNT(*) AS event_count FROM signal_events;

\echo === 冲突总数 ===
SELECT COUNT(*) AS conflict_count FROM conflicts;
