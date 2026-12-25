"""
src/topic_engine.py
===================
Topic rotation and status tracking, backed by the SQLite database (src/db.py).
"""

import logging
from typing import Optional, Dict, Any

from .db import PipelineDatabase

log = logging.getLogger(__name__)


class TopicEngine:
    def __init__(self, db: Optional[PipelineDatabase] = None):
        self.db = db or PipelineDatabase()

    def get_next_topic(self) -> Dict[str, Any]:
        """The topic the next episode is chosen from first (topic_intake.in_order): one in the queue when there is one."""
        from . import topic_intake
        ranked = self.db.ranked_topics()
        return topic_intake.in_order(ranked, topic_intake.states(ranked))[0]

    def get_topic_by_id(self, topic_id: str) -> Optional[Dict[str, Any]]:
        return self.db.get_topic_by_id(topic_id)

    def record_status(self, topic_id: str, status: str, run_id: Optional[str] = None):
        self.db.record_topic_status(topic_id, status, run_id=run_id)
        log.info("Topic '%s' -> '%s'.", topic_id, status)
