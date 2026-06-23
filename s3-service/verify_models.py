"""
验证脚本：检查 ORM 模型与数据库表结构是否匹配。
直接使用环境变量创建引擎，不依赖 config 模块。
"""

import asyncio
import os
import sys
sys.path.insert(0, 's3-service')


async def main():
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    dbHost = os.environ.get('VERIFY_PG_HOST', 'localhost')
    dbPort = os.environ.get('VERIFY_PG_PORT', '5432')
    dbUser = os.environ.get('VERIFY_PG_USER', 'loop')
    dbPass = os.environ.get('VERIFY_PG_PASS', 'change_me_in_production')
    dbName = os.environ.get('VERIFY_PG_DB', 'loopengneering')

    databaseUrl = f"postgresql+asyncpg://{dbUser}:{dbPass}@{dbHost}:{dbPort}/{dbName}"
    engine = create_async_engine(databaseUrl)

    # 导入模型（需要设置环境变量避免 config 报错）
    os.environ['POSTGRES_HOST'] = dbHost
    os.environ['POSTGRES_PASSWORD'] = dbPass
    from src.db.models import (
        Source, RawItem, Signal, SignalScore,
        SignalEvent, SignalEventMap, SignalConflict,
    )

    models = {
        'sources': Source,
        'raw_items': RawItem,
        'signals': Signal,
        'signal_scores': SignalScore,
        'signal_events': SignalEvent,
        'signal_event_map': SignalEventMap,
        'signal_conflicts': SignalConflict,
    }

    allOk = True
    async with engine.connect() as conn:
        for tableName, model in models.items():
            result = await conn.execute(text(
                f"SELECT column_name, data_type FROM information_schema.columns "
                f"WHERE table_name='{tableName}' ORDER BY ordinal_position"
            ))
            dbCols = {row[0]: row[1] for row in result}
            modelCols = {col.key for col in model.__table__.columns}
            # 映射 meta -> metadata
            if 'meta' in modelCols:
                modelCols.discard('meta')
                modelCols.add('metadata')
            missingInModel = set(dbCols.keys()) - modelCols
            missingInDb = modelCols - set(dbCols.keys())
            status = 'OK' if not missingInModel and not missingInDb else 'MISMATCH'
            if status == 'MISMATCH':
                allOk = False
            print(f'[{status}] {tableName}: {len(dbCols)} db cols, {len(modelCols)} model cols')
            if missingInModel:
                print(f'  Missing in model: {missingInModel}')
            if missingInDb:
                print(f'  Missing in db: {missingInDb}')

    await engine.dispose()
    print(f'\nResult: {"ALL OK" if allOk else "HAS MISMATCH"}')


asyncio.run(main())
