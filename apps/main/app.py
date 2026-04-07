import os
from fastapi import FastAPI, Depends, Form, Query, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse
from apps.main.routers.super_admin import super_admin
from starlette.status import HTTP_302_FOUND
from datetime import datetime, timedelta
from apps.main.database.db import initialize_database, hostdb_engine, hostdb_SessionLocal

from apps.main.routers.auth.auth import create_access_token, ACCESS_TOKEN_EXPIRE_MINUTES, verify_token

from dotenv import load_dotenv
from sqlalchemy.orm import Session
from apps.main.database.db import get_db
from apps.main.models.locations import District, Taluk, Village, SurveyRegion, SubDivisionRegion


load_dotenv()


# HTML templates (Jinja2)
templates = Jinja2Templates(directory="apps/main/front_end/template")

app = FastAPI()


# Include the router from the super_admin module
app.include_router(super_admin.protected_router, tags=['Super Admin'])

from apps.main.routers import subdivision
app.include_router(subdivision.protected_router, tags=['Subdivision'])

from apps.main.routers import survey_region
app.include_router(survey_region.protected_router, tags=['Survey Region'])

from apps.main.routers import subdivision_part
app.include_router(subdivision_part.protected_router, tags=['Subdivision Part'])

from apps.main.routers import survey_region_part
app.include_router(survey_region_part.protected_router, tags=['Survey Region Part'])

from apps.main.routers import centerlines
app.include_router(centerlines.protected_router, tags=['Centerlines'])

from apps.main.routers import tngis_fetch
app.include_router(tngis_fetch.protected_router, tags=['TNGIS Fetch'])

# Static assets (CSS, JS, images)
static_dir = "apps/main/front_end/static/"
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")


VALID_USERNAME = "user@gmail.com"
VALID_PASSWORD = "user@123"



@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse("auth-login-cover.html", {"request": request, "context":{}})


@app.post("/auth/dashboard/", response_class=HTMLResponse)
async def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...)
):

    if username != VALID_USERNAME or password != VALID_PASSWORD:
        return RedirectResponse(url="/", status_code=302)

    # Only runs if authenticated
    access_token = create_access_token(
        data={"sub": username},
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )

    response = RedirectResponse(url="/dashboard/", status_code=302)

    response.set_cookie(
        key="access_token",
        value=f"Bearer {access_token}",
        httponly=True,
        secure=False,  # True in production (HTTPS)
        samesite="lax"
    )
    return response



@app.get("/dashboard/", response_class=HTMLResponse, dependencies=[Depends(verify_token)])
async def dashboard(
    request: Request,
    db: Session = Depends(get_db)
):
    from sqlalchemy import func as sa_func

    district_count = db.query(SurveyRegion.district_code).union(db.query(SubDivisionRegion.district_code)).count()
    taluk_count = db.query(SurveyRegion.taluk_code).union(db.query(SubDivisionRegion.taluk_code)).count()
    village_count = db.query(SurveyRegion.village_code).union(db.query(SubDivisionRegion.village_code)).count()
    survey_region_count = db.query(SurveyRegion).count()
    sub_division_region_count = db.query(SubDivisionRegion).count()

    # Per-district breakdown for charts — join with District for names
    survey_by_district_raw = (
        db.query(
            sa_func.coalesce(District.district_name, SurveyRegion.district_code).label("name"),
            sa_func.count(SurveyRegion.id).label("count")
        )
        .outerjoin(District, sa_func.ltrim(District.district_code, '0') == sa_func.ltrim(SurveyRegion.district_code, '0'))
        .group_by(SurveyRegion.district_code, District.district_name)
        .order_by(sa_func.count(SurveyRegion.id).desc())
        .limit(10)
        .all()
    )

    subdiv_by_district_raw = (
        db.query(
            sa_func.coalesce(District.district_name, SubDivisionRegion.district_code).label("name"),
            sa_func.count(SubDivisionRegion.id).label("count")
        )
        .outerjoin(District, sa_func.ltrim(District.district_code, '0') == sa_func.ltrim(SubDivisionRegion.district_code, '0'))
        .group_by(SubDivisionRegion.district_code, District.district_name)
        .order_by(sa_func.count(SubDivisionRegion.id).desc())
        .limit(10)
        .all()
    )

    survey_by_district = [{"name": r.name or "Unknown", "count": r.count} for r in survey_by_district_raw]
    subdiv_by_district = [{"name": r.name or "Unknown", "count": r.count} for r in subdiv_by_district_raw]

    context = {
        "district_count": district_count,
        "taluk_count": taluk_count,
        "village_count": village_count,
        "survey_region_count": survey_region_count,
        "sub_division_region_count": sub_division_region_count,
        "survey_by_district": survey_by_district,
        "subdiv_by_district": subdiv_by_district,
    }

    return templates.TemplateResponse(
        "dashboards-ecommerce.html",
        {"request": request, "context": context}
    )


@app.get("/dashboard/villages/", response_class=HTMLResponse, dependencies=[Depends(verify_token)])
async def village_list(
    request: Request,
    db: Session = Depends(get_db)
):
    from sqlalchemy import func as sa_func
    from collections import defaultdict

    # ── Survey Region: group by village_code (no name columns available) ──
    # The real village table lacks district_code/taluk_code so we skip the JOIN.
    # Names will be filled in from sub_division_region rows during the merge step.
    survey_rows = (
        db.query(
            SurveyRegion.village_code,
            SurveyRegion.taluk_code,
            SurveyRegion.district_code,
            sa_func.count(SurveyRegion.id).label("survey_count"),
        )
        .group_by(
            SurveyRegion.village_code,
            SurveyRegion.taluk_code,
            SurveyRegion.district_code,
        )
        .all()
    )

    # ── SubDivision Region: group by village_code ──
    subdiv_rows = (
        db.query(
            SubDivisionRegion.village_code,
            SubDivisionRegion.taluk_code,
            SubDivisionRegion.district_code,
            sa_func.coalesce(SubDivisionRegion.village_name, SubDivisionRegion.village_code).label("village_name"),
            sa_func.coalesce(SubDivisionRegion.taluk_name, "").label("taluk_name"),
            sa_func.coalesce(SubDivisionRegion.district_name, "").label("district_name"),
            sa_func.count(SubDivisionRegion.id).label("subdiv_count"),
        )
        .group_by(
            SubDivisionRegion.village_code,
            SubDivisionRegion.taluk_code,
            SubDivisionRegion.district_code,
            SubDivisionRegion.village_name,
            SubDivisionRegion.taluk_name,
            SubDivisionRegion.district_name,
        )
        .all()
    )

    # ── Merge by composite key (district_code, taluk_code, village_code) ──
    merged = defaultdict(lambda: {
        "village_name": "", "taluk_name": "", "district_name": "",
        "village_code": "", "taluk_code": "", "district_code": "",
        "survey_count": 0, "subdiv_count": 0,
    })

    for r in survey_rows:
        key = (
            r.district_code.lstrip("0") if r.district_code else "",
            r.taluk_code.lstrip("0") if r.taluk_code else "",
            r.village_code.lstrip("0") if r.village_code else "",
        )
        # Use village_code as placeholder; subdiv rows will overwrite with the real name
        merged[key]["village_name"]  = r.village_code or ""
        merged[key]["village_code"]  = r.village_code or ""
        merged[key]["taluk_code"]    = r.taluk_code or ""
        merged[key]["district_code"] = r.district_code or ""
        merged[key]["survey_count"] += r.survey_count

    for r in subdiv_rows:
        key = (
            r.district_code.lstrip("0") if r.district_code else "",
            r.taluk_code.lstrip("0") if r.taluk_code else "",
            r.village_code.lstrip("0") if r.village_code else "",
        )
        # Prefer SubDivisionRegion names (richer metadata)
        if r.village_name:
            merged[key]["village_name"]  = r.village_name
        if r.taluk_name:
            merged[key]["taluk_name"]    = r.taluk_name
        if r.district_name:
            merged[key]["district_name"] = r.district_name
        merged[key]["village_code"]  = r.village_code or ""
        merged[key]["taluk_code"]    = r.taluk_code or ""
        merged[key]["district_code"] = r.district_code or ""
        merged[key]["subdiv_count"] += r.subdiv_count

    village_list_data = sorted(merged.values(), key=lambda x: x["village_name"].lower())

    for row in village_list_data:
        row["total"] = row["survey_count"] + row["subdiv_count"]

    return templates.TemplateResponse(
        "dashboards-villages.html",
        {"request": request, "context": {"villages": village_list_data}}
    )


@app.exception_handler(404)
async def custom_404_handler(request: Request, exc):
    return templates.TemplateResponse(
        "error_page.html",
        {"request": request},
        status_code=404
    )

      
@app.post("/logout")
async def logout():
    response = RedirectResponse(url="/", status_code=302)
    response.delete_cookie("access_token")
    return response

# @app.get("/dashboard/", response_class=HTMLResponse)
# async def dashboard(request: Request):
#     return templates.TemplateResponse("index.html", {"request": request, "context":{}})



