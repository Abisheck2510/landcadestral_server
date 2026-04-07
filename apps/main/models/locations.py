from sqlalchemy import Column, Integer, String, JSON, Boolean
from apps.main.database.db import Base

class District(Base):
    __tablename__ = "district"
    id = Column(Integer, primary_key=True, autoincrement=True)
    district_code = Column(String(50), unique=True, index=True)
    district_name = Column(String(100))
    coord = Column(JSON)
    status = Column(Boolean)

class Taluk(Base):
    __tablename__ = "taluk"
    taluk_code = Column(String, primary_key=True) 
    district_code = Column(String, primary_key=True)
    taluk_name = Column(String)

class Village(Base):
    __tablename__ = "village"
    village_code = Column(String, primary_key=True)
    taluk_code = Column(String, primary_key=True)
    district_code = Column(String, primary_key=True)
    village_name = Column(String)

class SubDivisionRegion(Base):
    __tablename__ = "sub_division_region"
    id = Column(Integer, primary_key=True)
    district_code = Column(String)
    taluk_code = Column(String)
    village_code = Column(String)
    survey_number = Column(String)
    sub_division_number = Column(String)
    region = Column(JSON)
    centroid = Column(JSON)
    ulpin = Column(String)
    coordinates = Column(JSON)
    guideline_status = Column(String)
    data_id = Column(String)
    district_name = Column(String)
    taluk_name = Column(String)
    village_name = Column(String)
    invalid_polygon = Column(Boolean)


class SurveyRegion(Base):
    __tablename__ = "survey_region"
    id = Column(Integer, primary_key=True)
    district_code = Column(String)
    taluk_code = Column(String)
    village_code = Column(String)
    survey_code = Column(String)
    geom = Column(JSON)
    centroid_lat = Column(JSON)    
    centroid_lng = Column(JSON)
    
