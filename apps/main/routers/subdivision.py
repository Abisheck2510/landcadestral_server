
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from sqlalchemy.orm import Session
from apps.main.database.db import get_db
from apps.main.models.locations import District, Taluk, Village, SubDivisionRegion
from apps.main.utils.subdivision_generator import generate_subdivision_files_logic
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

@protected_router.get("/subdivision", response_class=HTMLResponse)
def subdivision_page(request: Request):
    return templates.TemplateResponse("subdivision_generator.html", {"request": request})


from sqlalchemy import text, func

@protected_router.get("/subdivision/districts")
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

@protected_router.get("/subdivision/taluks/{district_code}")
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

@protected_router.get("/subdivision/villages/{district_code}/{taluk_code}")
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


# @router.post("/subdivision/generate")
# def generate_subdivision(district_code: str, taluk_code: str, village_code: str):
#     try:
#         zip_path = generate_subdivision_files_logic(district_code, taluk_code, village_code)
#         filename = os.path.basename(zip_path)
#         return FileResponse(zip_path, media_type='application/zip', filename=filename)
#     except Exception as e:
#         raise HTTPException(status_code=400, detail=str(e))

@protected_router.post("/subdivision/generate")
def generate_subdivision(district_code: str, taluk_code: str, village_code: str, db: Session = Depends(get_db)):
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

        zip_buffer = generate_subdivision_files_logic(
            district_code,
            taluk_code,
            village_code
        )

        zip_filename = f"Subdivision_Region_{d_name}_{t_name}_{v_name}_files.zip"

        return StreamingResponse(
            zip_buffer,
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename={zip_filename}"
            }
        )

    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
