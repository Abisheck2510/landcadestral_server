from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from datetime import datetime
from sqlalchemy import TIMESTAMP
from sqlalchemy.dialects.postgresql import ARRAY
from apps.main.database.db import Base

class Superadmin(Base):
    __tablename__ = "super_admin"

    id = Column(Integer, primary_key=True, index=True)
    role_id = Column(Integer, default=0)
    name = Column(String, nullable = False)
    email = Column(String, nullable = False)
    password = Column(String, nullable = False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    

    