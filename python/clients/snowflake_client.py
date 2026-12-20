import os
import snowflake.connector
from typing import List, Dict, Optional
import time
from datetime import datetime
from utils.logger import setup_logger
from utils.error_handler import retry_on_failure, SnowflakeLoadError
from config import settings

logger = setup_logger(__name__)

INSERT_BATCH_SIZE = 5000

# Each load inserts the batch into a temporary table (the connector turns a
# multi-row INSERT into one statement), then runs a single MERGE from it. A MERGE
# per row took seconds each.
_MERGE_SPECS = {
    'raw_opportunities': {
        'key': 'opportunity_id',
        'columns': ['opportunity_id', 'opportunity_name', 'amount', 'stage_name', 'created_date',
                    'close_date', 'is_closed', 'is_won', 'owner_id', 'owner_name'],
        'update': ['opportunity_name', 'amount', 'stage_name', 'close_date',
                   'is_closed', 'is_won', 'owner_id', 'owner_name'],
    },
    'raw_activities': {
        'key': 'activity_id',
        'columns': ['activity_id', 'opportunity_id', 'activity_type', 'activity_date', 'owner_id'],
        'update': ['activity_type', 'activity_date'],
    },
    'raw_stage_history': {
        'key': 'history_id',
        'columns': ['history_id', 'opportunity_id', 'stage_name', 'entered_at'],
        'update': [],
    },
}


def _merge_sql(table: str, staging: str) -> str:
    spec = _MERGE_SPECS[table]
    cols = spec['columns']
    sql = f"MERGE INTO {table} t USING {staging} s ON t.{spec['key']} = s.{spec['key']}\n"
    if spec['update']:
        sets = ', '.join(f"{c} = s.{c}" for c in spec['update'])
        sql += f"WHEN MATCHED THEN UPDATE SET {sets}, load_timestamp = CURRENT_TIMESTAMP()\n"
    sql += (f"WHEN NOT MATCHED THEN INSERT ({', '.join(cols)}) "
            f"VALUES ({', '.join('s.' + c for c in cols)})")
    return sql


_PIPELINE_RUN_INSERT = """
INSERT INTO pipeline_runs (
    run_id, workflow_type, asana_task_id, start_time, end_time,
    status, records_processed, error_message, gemini_tokens_used, gemini_cost
) VALUES (
    %(run_id)s, %(workflow_type)s, %(asana_task_id)s, %(start_time)s, %(end_time)s,
    %(status)s, %(records_processed)s, %(error_message)s, %(gemini_tokens)s, %(gemini_cost)s
)
"""


def _chunk(rows, size):
    for i in range(0, len(rows), size):
        yield rows[i:i + size]


class SnowflakeClient:
    def __init__(self):
        self.conn = None
        self._connect()

    @retry_on_failure(max_attempts=3, delay=2.0, exceptions=(Exception,))
    def _connect(self):
        try:
            if settings.SNOWFLAKE_PRIVATE_KEY_PATH:
                auth = {'private_key_file': os.path.expanduser(settings.SNOWFLAKE_PRIVATE_KEY_PATH)}
            else:
                auth = {'password': settings.SNOWFLAKE_PASSWORD}
            if settings.SNOWFLAKE_ROLE:
                auth['role'] = settings.SNOWFLAKE_ROLE
            self.conn = snowflake.connector.connect(
                user=settings.SNOWFLAKE_USER,
                account=settings.SNOWFLAKE_ACCOUNT,
                database=settings.SNOWFLAKE_DATABASE,
                schema=settings.SNOWFLAKE_SCHEMA,
                warehouse=settings.SNOWFLAKE_WAREHOUSE,
                **auth,
            )
            logger.info("Connected to Snowflake")
        except Exception as e:
            logger.error(f"Snowflake connection failed: {e}")
            raise SnowflakeLoadError(f"Snowflake connection failed: {e}")

    def _merge_rows(self, table: str, rows: List[Dict], label: str) -> int:
        if not rows:
            return 0

        start = time.time()
        spec = _MERGE_SPECS[table]
        cols = spec['columns']
        staging = f"{table}_stage"
        insert = (f"INSERT INTO {staging} ({', '.join(cols)}) "
                  f"VALUES ({', '.join('%(' + c + ')s' for c in cols)})")
        cursor = self.conn.cursor()
        try:
            cursor.execute(f"CREATE OR REPLACE TEMPORARY TABLE {staging} "
                           f"AS SELECT {', '.join(cols)} FROM {table} WHERE 1 = 0")
            for batch in _chunk(rows, INSERT_BATCH_SIZE):
                cursor.executemany(insert, batch)
            cursor.execute(_merge_sql(table, staging))
            self.conn.commit()
        finally:
            cursor.close()

        logger.info(f"Loaded {len(rows)} {label} in {(time.time() - start) * 1000:.0f}ms")
        return len(rows)

    def load_opportunities(self, opportunities: List[Dict]) -> int:
        if not opportunities:
            logger.warning("No opportunities to load")
            return 0
        try:
            return self._merge_rows("raw_opportunities", opportunities, "raw opportunities")
        except Exception as e:
            logger.error(f"Opportunity load failed: {e}")
            raise SnowflakeLoadError(f"Opportunity load failed: {e}")

    def load_activities(self, activities: List[Dict]) -> int:
        if not activities:
            logger.warning("No activities to load")
            return 0
        try:
            return self._merge_rows("raw_activities", activities, "raw activities")
        except Exception as e:
            logger.error(f"Activity load failed: {e}")
            raise SnowflakeLoadError(f"Activity load failed: {e}")

    def load_stage_history(self, transitions: List[Dict]) -> int:
        if not transitions:
            logger.warning("No stage transitions to load")
            return 0
        try:
            return self._merge_rows("raw_stage_history", transitions, "raw stage transitions")
        except Exception as e:
            logger.error(f"Stage history load failed: {e}")
            raise SnowflakeLoadError(f"Stage history load failed: {e}")

    def execute_query(self, query: str, params: Optional[Dict] = None) -> List[Dict]:
        try:
            cursor = self.conn.cursor()
            cursor.execute(query, params or {})
            columns = [d[0] for d in cursor.description]
            results = [dict(zip(columns, row)) for row in cursor.fetchall()]
            cursor.close()
            return results
        except Exception as e:
            logger.error(f"Query failed: {e}")
            raise SnowflakeLoadError(f"Query failed: {e}")

    def log_pipeline_run(self, run_id: str, workflow_type: str, asana_task_id: str,
                         start_time: datetime, end_time: datetime, status: str,
                         records_processed: int, error_message: Optional[str] = None,
                         gemini_tokens: int = 0, gemini_cost: float = 0.0):
        try:
            cursor = self.conn.cursor()
            cursor.execute(_PIPELINE_RUN_INSERT, {
                'run_id': run_id,
                'workflow_type': workflow_type,
                'asana_task_id': asana_task_id,
                'start_time': start_time,
                'end_time': end_time,
                'status': status,
                'records_processed': records_processed,
                'error_message': error_message,
                'gemini_tokens': gemini_tokens,
                'gemini_cost': gemini_cost,
            })
            self.conn.commit()
            cursor.close()
            logger.info(f"Pipeline run logged: {run_id} ({status})")
        except Exception as e:
            logger.error(f"Failed to log pipeline run: {e}")

    def close(self):
        if self.conn:
            self.conn.close()
            logger.info("Snowflake connection closed")
