
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from sqlalchemy.orm import Session
from apps.main.database.db import get_db
from apps.main.models.locations import District, Taluk, Village, SubDivisionRegion
from apps.main.utils.subdivision_part_generator import generate_subdivision_part_files_logic
import os

from fastapi.templating import Jinja2Templates
from fastapi import Request

from apps.main.routers.auth.auth import verify_token

protected_router = APIRouter(
    dependencies=[
        Depends(verify_token)
    ]
)

@protected_router.get("/api/secure-data")
def secure():
    return {"secure": True}


templates = Jinja2Templates(directory="apps/main/front_end/template")

@protected_router.get("/subdivision_part", response_class=HTMLResponse)
def survey_page(request: Request):
    return templates.TemplateResponse("subdivision_part_generator.html", {"request": request})

from sqlalchemy import text

@protected_router.get("/subdivision_part/districts")
def get_districts(db: Session = Depends(get_db)):
    try:
        rows = db.execute(text("""
            SELECT DISTINCT sdr.district_code, d.district_name
            FROM sub_division_region sdr
            LEFT JOIN district d ON ltrim(trim(d.district_code), '0') = ltrim(trim(sdr.district_code), '0')
            ORDER BY sdr.district_code
        """)).fetchall()
        return [{"code": r.district_code, "name": r.district_name or r.district_code} for r in rows]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@protected_router.get("/subdivision_part/taluks/{district_code}")
def get_taluks(district_code: str, db: Session = Depends(get_db)):
    try:
        rows = db.execute(text("""
            SELECT DISTINCT sdr.taluk_code, t.taluk_name
            FROM sub_division_region sdr
            LEFT JOIN taluk t ON ltrim(trim(t.taluk_code), '0') = ltrim(trim(sdr.taluk_code), '0')
                AND ltrim(trim(t.district_code), '0') = ltrim(trim(sdr.district_code), '0')
            WHERE ltrim(trim(sdr.district_code), '0') = :dc
            ORDER BY sdr.taluk_code
        """), {"dc": (str(district_code).lstrip('0') or '0')}).fetchall()
        return [{"code": r.taluk_code, "name": r.taluk_name or r.taluk_code} for r in rows]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@protected_router.get("/subdivision_part/villages/{district_code}/{taluk_code}")
def get_villages(district_code: str, taluk_code: str, db: Session = Depends(get_db)):
    try:
        rows = db.execute(text("""
            SELECT DISTINCT sdr.village_code, v.village_name
            FROM sub_division_region sdr
            LEFT JOIN village v ON ltrim(trim(v.village_code), '0') = ltrim(trim(sdr.village_code), '0')
                AND ltrim(trim(v.taluk_code), '0') = ltrim(trim(sdr.taluk_code), '0')
                AND ltrim(trim(v.district_code), '0') = ltrim(trim(sdr.district_code), '0')
            WHERE ltrim(trim(sdr.district_code), '0') = :dc
              AND ltrim(trim(sdr.taluk_code), '0') = :tc
            ORDER BY sdr.village_code
        """), {"dc": (str(district_code).lstrip('0') or '0'), "tc": (str(taluk_code).lstrip('0') or '0')}).fetchall()
        return [{"code": r.village_code, "name": r.village_name or r.village_code} for r in rows]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

from sqlalchemy import text

@protected_router.get("/subdivision_part/surveys/{district_code}/{taluk_code}/{village_code}")
def get_surveys(district_code: str, taluk_code: str, village_code: str, db: Session = Depends(get_db)):
    # Using raw SQL for performance and distinct selection on string columns
    # Assuming survey_number is the column name in SubDivisionRegion
    query = text("""
        SELECT DISTINCT survey_number 
        FROM sub_division_region 
        WHERE ltrim(district_code, '0') = :dist 
          AND ltrim(taluk_code, '0') = :taluk 
          AND ltrim(village_code, '0') = :village
        ORDER BY survey_number
    """)
    result = db.execute(query, {
        "dist": (str(district_code).lstrip('0') or '0'), 
        "taluk": (str(taluk_code).lstrip('0') or '0'), 
        "village": (str(village_code).lstrip('0') or '0')
    })
    surveys = [row[0] for row in result]
    # Simple alphanumeric sort might be needed if header sorting isn't enough
    return surveys

@protected_router.get("/subdivision_part/subdivisions/{district_code}/{taluk_code}/{village_code}")
def get_subdivisions(district_code: str, taluk_code: str, village_code: str, surveys: str = "", db: Session = Depends(get_db)):
    # surveys is a comma separated string
    
    base_query = """
        SELECT DISTINCT survey_number, sub_division_number 
        FROM sub_division_region 
        WHERE ltrim(district_code, '0') = :dist 
          AND ltrim(taluk_code, '0') = :taluk 
          AND ltrim(village_code, '0') = :village
    """
    
    params = {
        "dist": (str(district_code).lstrip('0') or '0'), 
        "taluk": (str(taluk_code).lstrip('0') or '0'), 
        "village": (str(village_code).lstrip('0') or '0')
    }

    if surveys:
        survey_list = [s.strip() for s in surveys.split(',')]
        base_query += " AND survey_number IN :survey_list"
        params["survey_list"] = tuple(survey_list)
    
    base_query += " ORDER BY survey_number, sub_division_number"
    
    result = db.execute(text(base_query), params)
    
    # Return list of {survey: "23", subdiv: "1", label: "23/1"}
    subdivs = []
    for row in result:
        s_no = row[0]
        sub_no = row[1]
        if sub_no:
             # handle nan/float strings potentially
            if str(sub_no).lower() != 'nan':
                 subdivs.append({"survey": s_no, "subdiv": sub_no, "label": f"{s_no}/{sub_no}"})
    
    return subdivs

@protected_router.post("/subdivision_part/generate")
def generate_survey(district_code: str, taluk_code: str, village_code: str, survey_numbers: str, db: Session = Depends(get_db)):
    try:

        from sqlalchemy import func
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

        zip_path = generate_subdivision_part_files_logic(
            district_code, 
            taluk_code, 
            village_code, 
            survey_numbers
        )

        zip_filename = f"{d_name}_{t_name}_{v_name}_subdivision_part.zip"
        
        return StreamingResponse(
            zip_path,
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename={zip_filename}"
            }
        )
        
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


