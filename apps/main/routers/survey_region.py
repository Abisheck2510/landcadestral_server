
from apps.main.routers.centerlines import protected_router
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from sqlalchemy.orm import Session
from apps.main.database.db import get_db
from apps.main.models.locations import District, Taluk, Village, SurveyRegion
from apps.main.utils.survey_region_generator import generate_survey_region_files_logic
import os

from fastapi.templating import Jinja2Templates
from fastapi import Request

from apps.main.routers.auth.auth import verify_token

protected_router = APIRouter(
    dependencies=[
        Depends(verify_token)
    ]
)

templates = Jinja2Templates(directory="apps/main/front_end/template")

@protected_router.get("/survey_region", response_class=HTMLResponse)    
def survey_region_page(request: Request):
    return templates.TemplateResponse("survey_region_generator.html", {"request": request})

from sqlalchemy import text, func

@protected_router.get("/survey_region/districts")
def get_districts(db: Session = Depends(get_db)):
    try:
        rows = db.execute(text("""
            SELECT DISTINCT sr.district_code, d.district_name
            FROM survey_region sr
            LEFT JOIN district d ON ltrim(trim(d.district_code), '0') = ltrim(trim(sr.district_code), '0')
            ORDER BY sr.district_code
        """)).fetchall()
        return [{"code": r.district_code, "name": r.district_name or r.district_code} for r in rows]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@protected_router.get("/survey_region/taluks/{district_code}")
def get_taluks(district_code: str, db: Session = Depends(get_db)):
    try:
        rows = db.execute(text("""
            SELECT DISTINCT sr.taluk_code, t.taluk_name
            FROM survey_region sr
            LEFT JOIN taluk t ON ltrim(trim(t.taluk_code), '0') = ltrim(trim(sr.taluk_code), '0')
                AND ltrim(trim(t.district_code), '0') = ltrim(trim(sr.district_code), '0')
            WHERE ltrim(trim(sr.district_code), '0') = :dc
            ORDER BY sr.taluk_code
        """), {"dc": (str(district_code).lstrip('0') or '0')}).fetchall()
        return [{"code": r.taluk_code, "name": r.taluk_name or r.taluk_code} for r in rows]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@protected_router.get("/survey_region/villages/{district_code}/{taluk_code}")
def get_villages(district_code: str, taluk_code: str, db: Session = Depends(get_db)):
    try:
        rows = db.execute(text("""
            SELECT DISTINCT sr.village_code, v.village_name
            FROM survey_region sr
            LEFT JOIN village v ON ltrim(trim(v.village_code), '0') = ltrim(trim(sr.village_code), '0')
                AND ltrim(trim(v.taluk_code), '0') = ltrim(trim(sr.taluk_code), '0')
                AND ltrim(trim(v.district_code), '0') = ltrim(trim(sr.district_code), '0')
            WHERE ltrim(trim(sr.district_code), '0') = :dc
              AND ltrim(trim(sr.taluk_code), '0') = :tc
            ORDER BY sr.village_code
        """), {"dc": (str(district_code).lstrip('0') or '0'), "tc": (str(taluk_code).lstrip('0') or '0')}).fetchall()
        return [{"code": r.village_code, "name": r.village_name or r.village_code} for r in rows]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

        

@protected_router.post("/survey_region/generate")
def generate_survey_region(district_code: str, taluk_code: str, village_code: str, db: Session = Depends(get_db)):
    try:
        district = db.query(District).filter(func.ltrim(District.district_code, '0') == (str(district_code).lstrip('0') or '0')).first()
        taluk = db.query(Taluk).filter(func.ltrim(Taluk.taluk_code, '0') == (str(taluk_code).lstrip('0') or '0'), func.ltrim(Taluk.district_code, '0') == (str(district_code).lstrip('0') or '0')).first()
        village = db.query(Village).filter(
            func.ltrim(Village.village_code, '0') == (str(village_code).lstrip('0') or '0'),
            func.ltrim(Village.taluk_code, '0') == (str(taluk_code).lstrip('0') or '0'),
            func.ltrim(Village.district_code, '0') == (str(district_code).lstrip('0') or '0')
        ).first()

        d_name = district.district_name if district else f"District_{district_code}"
        t_name = taluk.taluk_name if taluk else f"Taluk_{taluk_code}"
        v_name = village.village_name if village else f"Village_{village_code}"

        zip_buffer = generate_survey_region_files_logic(
            district_code,
            taluk_code,
            village_code
        )

        if not zip_buffer:
            raise HTTPException(status_code=400, detail="No survey records found in survey_region")
        
        zip_filename = f"Survey_Region_{d_name}_{t_name}_{v_name}_files.zip"

        return StreamingResponse(
            zip_buffer,
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename={zip_filename}"
            }
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
