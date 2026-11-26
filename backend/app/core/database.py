"""ALPHA Database Layer - SQLAlchemy + ChromaDB"""
import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator, Optional, List, Dict, Any

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    AsyncEngine,
    create_async_engine,
    async_sessionmaker,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import Column, Integer, String, Text, DateTime, JSON, Index, Boolean
from sqlalchemy.dialects.sqlite import JSON as SQLiteJSON
import chromadb
from chromadb.config import Settings as ChromaSettings

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class Base(DeclarativeBase):
    """Base class for SQLAlchemy models."""
    pass


class SessionModel(Base):
    """User session storage."""
    __tablename__ = "sessions"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(64), unique=True, index=True, nullable=False)
    user_id = Column(String(64), index=True, nullable=True)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    extra_data = Column("metadata", SQLiteJSON, default=dict)
    context = Column(Text, nullable=True)


class ConversationModel(Base):
    """Conversation history storage."""
    __tablename__ = "conversations"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(64), index=True, nullable=False)
    role = Column(String(16), nullable=False)  # user, assistant, system
    content = Column(Text, nullable=False)
    tokens = Column(Integer, default=0)
    model = Column(String(64), nullable=True)
    tool_calls = Column(SQLiteJSON, default=list)
    created_at = Column(DateTime, nullable=False)
    
    __table_args__ = (
        Index("ix_conv_session_created", "session_id", "created_at"),
    )


class ArtifactModel(Base):
    """Code artifact storage."""
    __tablename__ = "artifacts"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(64), index=True, nullable=False)
    title = Column(String(256), nullable=False)
    filename = Column(String(256), nullable=True)
    language = Column(String(64), nullable=True)
    code = Column(Text, nullable=False)
    extra_data = Column("metadata", SQLiteJSON, default=dict)
    created_at = Column(DateTime, nullable=False)


class MacroModel(Base):
    """User macro storage."""
    __tablename__ = "macros"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(64), index=True, nullable=True)
    label = Column(String(64), nullable=False)
    prompt = Column(Text, nullable=False)
    is_alert = Column(Boolean, default=False)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)


class ReminderModel(Base):
    """Scheduled reminder and alarm storage."""
    __tablename__ = "reminders"

    id = Column(Integer, primary_key=True, autoincrement=True)
    message = Column(Text, nullable=False)
    trigger_at = Column(DateTime, index=True, nullable=False)
    triggered = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, nullable=False)


class DatabaseManager:
    """Manages SQLAlchemy async engine and sessions."""
    
    def __init__(self):
        self._engine: Optional[AsyncEngine] = None
        self._session_factory: Optional[async_sessionmaker] = None
    
    async def initialize(self) -> None:
        """Initialize database engine and create tables."""
        data_dir = Path(settings.system.data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        
        db_url = f"sqlite+aiosqlite:///{data_dir}/alpha.db"
        
        self._engine = create_async_engine(
            db_url,
            echo=os.environ.get("ALPHA_DB_ECHO", "0") == "1",
            pool_pre_ping=True,
        )
        
        self._session_factory = async_sessionmaker(
            self._engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        
        # Create tables
        async with self._engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        
        logger.info("database_initialized", path=str(db_url))
    
    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession, None]:
        """Get database session."""
        if not self._session_factory:
            await self.initialize()
        
        async with self._session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise
    
    async def close(self) -> None:
        """Close database connections."""
        if self._engine:
            await self._engine.dispose()
            logger.info("database_closed")


class VectorStoreManager:
    """Manages ChromaDB vector store for embeddings."""
    
    def __init__(self):
        self._client: Optional[chromadb.ClientAPI] = None
        self._collection = None
    
    async def initialize(self) -> None:
        """Initialize ChromaDB client and collection."""
        persist_dir = Path(settings.memory.persist_dir)
        persist_dir.mkdir(parents=True, exist_ok=True)
        
        self._client = chromadb.PersistentClient(
            path=str(persist_dir),
            settings=ChromaSettings(
                anonymized_telemetry=False,
                allow_reset=True,
            ),
        )
        
        self._collection = self._client.get_or_create_collection(
            name=settings.memory.collection_name,
            metadata={"hnsw:space": "cosine"},
        )
        
        logger.info("vector_store_initialized", path=str(persist_dir))
    
    def get_collection(self):
        """Get the ChromaDB collection."""
        if not self._collection:
            raise RuntimeError("Vector store not initialized")
        return self._collection
    
    async def add_documents(
        self,
        documents: List[str],
        metadatas: List[Dict[str, Any]],
        ids: List[str],
        embeddings: Optional[List[List[float]]] = None,
    ) -> None:
        """Add documents to vector store without blocking the asyncio loop."""
        collection = self.get_collection()
        loop = asyncio.get_event_loop()

        def _add():
            if embeddings:
                collection.add(
                    documents=documents,
                    metadatas=metadatas,
                    ids=ids,
                    embeddings=embeddings,
                )
            else:
                collection.add(
                    documents=documents,
                    metadatas=metadatas,
                    ids=ids,
                )

        await loop.run_in_executor(None, _add)

    async def query(
        self,
        query_texts: List[str],
        n_results: int = 10,
        where: Optional[Dict] = None,
        where_document: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        """Query vector store without blocking the asyncio loop."""
        collection = self.get_collection()
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: collection.query(
                query_texts=query_texts,
                n_results=n_results,
                where=where,
                where_document=where_document,
            ),
        )

    async def delete(self, ids: List[str]) -> None:
        """Delete documents by ID."""
        collection = self.get_collection()
        await asyncio.get_event_loop().run_in_executor(None, lambda: collection.delete(ids=ids))

    async def get_stats(self) -> Dict[str, Any]:
        """Get collection statistics."""
        collection = self.get_collection()
        count = await asyncio.get_event_loop().run_in_executor(None, collection.count)
        return {
            "count": count,
            "name": collection.name,
        }


# Global instances
db_manager = DatabaseManager()
vector_store = VectorStoreManager()


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency for database session."""
    async with db_manager.session() as session:
        yield session