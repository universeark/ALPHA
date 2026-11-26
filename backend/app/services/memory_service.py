"""ALPHA Memory & Reminder Service (SQLite + ChromaDB)."""
import asyncio
import uuid
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional

from sqlalchemy import select, delete, desc

from app.core.config import settings
from app.core.database import (
    db_manager,
    vector_store,
    SessionModel,
    ConversationModel,
    ReminderModel,
)
from app.core.logging import get_logger
from app.core.websocket_manager import broadcast_alert, broadcast_log

logger = get_logger(__name__)


class MemoryService:
    """Unified short-term conversation, long-term semantic memory, and reminder scheduler."""

    def __init__(self):
        self._initialized = False
        self._running = False
        self._scheduler_task: Optional[asyncio.Task] = None

    async def initialize(self) -> None:
        """Initialize memory service and ensure tables/vector store are ready."""
        if self._initialized:
            return
        if not db_manager._engine:
            await db_manager.initialize()
        if not vector_store._collection:
            await vector_store.initialize()
        self._initialized = True
        logger.info("memory_service_initialized")

    async def start(self) -> None:
        """Start background reminder monitor loop."""
        if self._running:
            return
        self._running = True
        self._scheduler_task = asyncio.create_task(self._reminder_loop())
        logger.info("reminder_scheduler_started")

    async def stop(self) -> None:
        """Stop background reminder monitor loop."""
        self._running = False
        if self._scheduler_task:
            self._scheduler_task.cancel()
            try:
                await self._scheduler_task
            except asyncio.CancelledError:
                pass
        logger.info("reminder_scheduler_stopped")

    async def _reminder_loop(self) -> None:
        """Poll SQLite for due reminders every 5 seconds and broadcast HUD alerts."""
        while self._running:
            try:
                now = datetime.now()
                async with db_manager.session() as session:
                    stmt = select(ReminderModel).where(
                        ReminderModel.triggered.is_(False),
                        ReminderModel.trigger_at <= now,
                    )
                    res = await session.execute(stmt)
                    due_items = res.scalars().all()
                    for item in due_items:
                        item.triggered = True
                        msg = f"Reminder: {item.message}"
                        logger.info("reminder_triggered", id=item.id, message=item.message)
                        await broadcast_log("ALERT", msg)
                        await broadcast_alert(msg)
            except Exception as e:
                logger.debug("reminder_loop_error", error=str(e))
            await asyncio.sleep(5)

    # ==================== Session & Short-Term History ====================

    async def ensure_session(self, session_id: str) -> None:
        """Create session record if missing."""
        now = datetime.now()
        async with db_manager.session() as session:
            stmt = select(SessionModel).where(SessionModel.session_id == session_id)
            res = await session.execute(stmt)
            existing = res.scalar_one_or_none()
            if not existing:
                session.add(SessionModel(
                    session_id=session_id,
                    created_at=now,
                    updated_at=now,
                    extra_data={},
                ))
            else:
                existing.updated_at = now

    async def save_message(
        self,
        session_id: str,
        role: str,
        content: str,
        model: Optional[str] = None,
        tool_calls: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """Persist a conversation message to SQLite."""
        await self.ensure_session(session_id)
        async with db_manager.session() as session:
            session.add(ConversationModel(
                session_id=session_id,
                role=role,
                content=content,
                model=model,
                tool_calls=tool_calls or [],
                created_at=datetime.now(),
            ))

    async def get_history(self, session_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Retrieve recent conversation turns for a session in chronological order."""
        async with db_manager.session() as session:
            stmt = (
                select(ConversationModel)
                .where(ConversationModel.session_id == session_id)
                .order_by(desc(ConversationModel.created_at), desc(ConversationModel.id))
                .limit(limit)
            )
            res = await session.execute(stmt)
            rows = list(reversed(res.scalars().all()))
            return [
                {
                    "id": r.id,
                    "role": r.role,
                    "content": r.content,
                    "model": r.model,
                    "tool_calls": r.tool_calls or [],
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]

    async def clear_history(self, session_id: str) -> int:
        """Clear conversation history for a session."""
        async with db_manager.session() as session:
            stmt = delete(ConversationModel).where(ConversationModel.session_id == session_id)
            res = await session.execute(stmt)
            return res.rowcount or 0

    # ==================== Long-Term Semantic Memory (ChromaDB) ====================

    async def remember(
        self,
        fact: str,
        category: str = "general",
        source: str = "user",
    ) -> Dict[str, Any]:
        """Store a long-term semantic fact in ChromaDB."""
        if not vector_store._collection:
            await vector_store.initialize()

        mem_id = f"mem_{uuid.uuid4().hex[:12]}"
        metadata = {
            "category": category,
            "source": source,
            "created_at": datetime.now().isoformat(),
        }
        await vector_store.add_documents(
            documents=[fact.strip()],
            metadatas=[metadata],
            ids=[mem_id],
        )
        logger.info("memory_saved", id=mem_id, category=category)
        return {"id": mem_id, "fact": fact.strip(), **metadata}

    async def recall(self, query: str, n_results: int = 5) -> List[Dict[str, Any]]:
        """Search long-term memory semantically."""
        if not vector_store._collection:
            await vector_store.initialize()
        stats = await vector_store.get_stats()
        count = stats.get("count", 0)
        if count == 0:
            return []

        k = min(n_results, count)
        results = await vector_store.query(query_texts=[query], n_results=k)
        docs = results.get("documents", [[]])[0]
        metas = results.get("metadatas", [[]])[0]
        ids = results.get("ids", [[]])[0]
        dists = results.get("distances", [[]])[0]

        memories = []
        for idx, doc in enumerate(docs):
            dist = dists[idx] if idx < len(dists) else 1.0
            meta = metas[idx] if idx < len(metas) else {}
            memories.append({
                "id": ids[idx] if idx < len(ids) else "",
                "fact": doc,
                "category": meta.get("category", "general"),
                "created_at": meta.get("created_at", ""),
                "relevance": round(max(0.0, 1.0 - float(dist)), 3),
            })
        return memories

    async def list_memories(self, limit: int = 50) -> List[Dict[str, Any]]:
        """List stored long-term memories."""
        if not vector_store._collection:
            await vector_store.initialize()
        collection = vector_store.get_collection()
        data = collection.get(limit=limit)
        ids = data.get("ids") or []
        docs = data.get("documents") or []
        metas = data.get("metadatas") or []
        items = []
        for idx, mem_id in enumerate(ids):
            meta = metas[idx] if idx < len(metas) else {}
            items.append({
                "id": mem_id,
                "fact": docs[idx] if idx < len(docs) else "",
                "category": meta.get("category", "general"),
                "created_at": meta.get("created_at", ""),
            })
        items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return items

    async def delete_memory(self, memory_id: str) -> None:
        """Delete a memory entry by ID."""
        await vector_store.delete(ids=[memory_id])

    async def get_memory_count(self) -> int:
        """Return total stored semantic memories."""
        if not vector_store._collection:
            return 0
        stats = await vector_store.get_stats()
        return int(stats.get("count", 0))

    # ==================== Reminders & Timers ====================

    async def add_reminder(self, message: str, delay_minutes: float = 1.0) -> Dict[str, Any]:
        """Schedule a timed reminder."""
        now = datetime.now()
        trigger_at = now + timedelta(minutes=max(0.05, float(delay_minutes)))
        async with db_manager.session() as session:
            item = ReminderModel(
                message=message.strip(),
                trigger_at=trigger_at,
                triggered=False,
                created_at=now,
            )
            session.add(item)
            await session.flush()
            return {
                "id": item.id,
                "message": item.message,
                "trigger_at": item.trigger_at.isoformat(),
                "triggered": item.triggered,
            }

    async def list_reminders(self, include_triggered: bool = False) -> List[Dict[str, Any]]:
        """List scheduled reminders."""
        async with db_manager.session() as session:
            stmt = select(ReminderModel).order_by(ReminderModel.trigger_at)
            if not include_triggered:
                stmt = stmt.where(ReminderModel.triggered.is_(False))
            res = await session.execute(stmt)
            return [
                {
                    "id": r.id,
                    "message": r.message,
                    "trigger_at": r.trigger_at.isoformat(),
                    "triggered": r.triggered,
                    "created_at": r.created_at.isoformat(),
                }
                for r in res.scalars().all()
            ]

    async def delete_reminder(self, reminder_id: int) -> bool:
        """Cancel/delete a reminder."""
        async with db_manager.session() as session:
            stmt = delete(ReminderModel).where(ReminderModel.id == reminder_id)
            res = await session.execute(stmt)
            return (res.rowcount or 0) > 0


memory_service = MemoryService()
