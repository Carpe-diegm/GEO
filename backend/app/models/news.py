from sqlalchemy import Column, Integer, String, DateTime
from pgvector.sqlalchemy import Vector
from backend.app.db.base import Base

class NewsEvent(Base):
    __tablename__ = "news_events"

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String, index=True)
    headline = Column(String)
    content = Column(String)
    category = Column(String)
    sentiment = Column(String)
    impact_score = Column(Integer)
    created_at = Column(DateTime)

class NewsEmbedding(Base):
    __tablename__ = "news_embeddings"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(Integer, index=True)
    embedding = Column(Vector(1536))
