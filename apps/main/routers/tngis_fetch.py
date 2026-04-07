import logging
import requests
import json
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Form, Request
from fastapi.responses import JSONResponse, HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from sqlalchemy import text, func

from apps.main.database import db as db_module
from apps.main.database.db import get_db
from apps.main.models.locations import SurveyRegion, SubDivisionRegion, District, Taluk, Village
from apps.main.routers.auth.auth import verify_token

import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

API_URL = "https://tngis.tn.gov.in/apps/generic_api/v1/get_geom"

# Headers for survey region fetch (mirrors survey_region.py reference)
SURVEY_HEADERS = {
    "X-APP-NAME": "NOC",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "User-Agent": "Mozilla/5.0",
}

# Extended headers for subdivision fetch (mirrors new_sub_division_region_fetch.py reference)
SUBDIV_HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "X-APP-NAME": "NOC",
    "X-Requested-With": "XMLHttpRequest",
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://tngis.tn.gov.in/apps/gi_viewer/",
    "Origin": "https://tngis.tn.gov.in",
}

protected_router = APIRouter(
    dependencies=[Depends(verify_token)]
)

templates = Jinja2Templates(directory="apps/main/front_end/template")

@protected_router.get("/tngis/fetch-survey", response_class=HTMLResponse)
def fetch_survey_page(request: Request):
    return templates.TemplateResponse("fetch_survey.html", {"request": request})

@protected_router.get("/tngis/fetch-subdivision", response_class=HTMLResponse)
def fetch_subdivision_page(request: Request):
    return templates.TemplateResponse("fetch_subdivision.html", {"request": request})


# ─── TNGIS API Dropdown Endpoints (used by data fetching modules) ──────────────────────
import requests as _requests

TNGIS_HEADERS = {"X-APP-NAME": "NOC", "User-Agent": "Mozilla/5.0"}

@protected_router.get("/tngis/districts")
def tngis_districts():
    url = "https://tngis.tn.gov.in/apps/generic_api/v2/admin_master_district"
    try:
        resp = _requests.get(url, params={"request_type": "district"}, headers=TNGIS_HEADERS, verify=False, timeout=10)
        data = resp.json().get("data", [])
        return [{"code": r.get("district_code"), "name": r.get("district_english_name")} for r in data if r.get("district_code")]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@protected_router.get("/tngis/taluks/{district_code}")
def tngis_taluks(district_code: str):
    url = "https://tngis.tn.gov.in/apps/generic_api/v2/admin_master_taluk"
    try:
        resp = _requests.get(url, params={"district_code": str(district_code).zfill(2), "request_type": "taluk"}, headers=TNGIS_HEADERS, verify=False, timeout=10)
        data = resp.json().get("data", [])
        return [{"code": r.get("taluk_code"), "name": r.get("taluk_english_name")} for r in data if r.get("taluk_code")]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@protected_router.get("/tngis/villages/{district_code}/{taluk_code}")
def tngis_villages(district_code: str, taluk_code: str):
    url = "https://tngis.tn.gov.in/apps/generic_api/v2/admin_master_village"
    try:
        resp = _requests.get(url, params={
            "district_code": str(district_code).zfill(2),
            "taluk_code": str(taluk_code).zfill(2),
            "request_type": "revenue_village"
        }, headers=TNGIS_HEADERS, verify=False, timeout=10)
        data = resp.json().get("data", [])
        return [{"code": r.get("village_code"), "name": r.get("village_english_name")} for r in data if r.get("village_code")]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _bg_fetch_survey_regions(district_code: str, taluk_code: str, village_code: str):
    db = db_module.hostdb_SessionLocal()
    try:
        dc_str = (str(district_code).lstrip('0') or '0')
        tc_str = (str(taluk_code).lstrip('0') or '0')
        vc_str = (str(village_code).lstrip('0') or '0')

        logging.info(f"🔍 Querying survey table with dc={dc_str}, tc={tc_str}, vc={vc_str}")

        # Debug: sample of raw codes stored in the survey table for this area
        debug_query = text("""
            SELECT DISTINCT district_code, taluk_code, village_code
            FROM survey
            WHERE ltrim(trim(district_code), '0') = :dc
            LIMIT 5
        """)
        debug_rows = db.execute(debug_query, {"dc": dc_str}).fetchall()
        for dr in debug_rows:
            logging.info(f"🗂 DB sample row → district='{dr.district_code}', taluk='{dr.taluk_code}', village='{dr.village_code}'")

        query = text("""
            SELECT district_code, taluk_code, village_code, survey_code
            FROM survey
            WHERE (survey_region = false OR survey_region IS NULL)
            AND ltrim(trim(district_code), '0') = :dc
            AND ltrim(trim(taluk_code), '0') = :tc
            AND ltrim(trim(village_code), '0') = :vc
        """)
        rows = db.execute(query, {"dc": dc_str, "tc": tc_str, "vc": vc_str}).fetchall()

        surveys = []
        for r in rows:
            surveys.append({
                "district_db": r.district_code,
                "taluk_db": r.taluk_code,
                "village_db": r.village_code,
                "survey_db": r.survey_code,
                "district_code_api": str(r.district_code).strip().zfill(2),
                "taluk_code_api": str(r.taluk_code).strip().zfill(2),
                "village_code_api": str(r.village_code).strip().zfill(3),
                "survey_number_api": str(r.survey_code).strip()
            })

        logging.info(f"📌 Total pending survey regions for village {village_code}: {len(rows)}")

        def process_survey(p):
            local_db = db_module.hostdb_SessionLocal()
            try:
                payload = {
                    "district_code": p["district_code_api"],
                    "taluk_code": p["taluk_code_api"],
                    "village_code": p["village_code_api"],
                    "survey_number": p["survey_number_api"],
                    "code_type": "revenue",
                    "case": "survey_number"
                }

                logging.info(f"🔹 Fetching region → {payload}")
                response = requests.post(API_URL, data=payload, headers=SURVEY_HEADERS, timeout=30, verify=False)
                response.raise_for_status()
                data = response.json()
                data_block = data.get("data") or {}
                features = data_block.get("features", []) if isinstance(data_block, dict) else []

                if not data.get("success") or not features:
                    logging.warning(f"⚠ No polygon found → {p}")
                else:
                    for feature in features:
                        geom = feature["geometry"]
                        props = feature["properties"]
                        centroid_lat = props.get("centroid_latitude")
                        centroid_lng = props.get("centroid_longitude")

                        insert_query = text("""
                            INSERT INTO survey_region (
                                district_code, taluk_code, village_code, survey_code,
                                geom, centroid_lat, centroid_lng
                            ) VALUES (:dc, :tc, :vc, :sc, :geom, :clat, :clng)
                            ON CONFLICT DO NOTHING
                        """)
                        local_db.execute(insert_query, {
                            "dc": p["district_code_api"],
                            "tc": p["taluk_code_api"],
                            "vc": p["village_code_api"],
                            "sc": p["survey_number_api"],
                            "geom": json.dumps(geom),
                            "clat": centroid_lat,
                            "clng": centroid_lng
                        })

                # Always mark survey as complete using original DB values
                update_stmt = text("""
                    UPDATE survey SET survey_region = true
                    WHERE district_code = :dc AND taluk_code = :tc
                    AND village_code = :vc AND survey_code = :sc
                """)
                local_db.execute(update_stmt, {
                    "dc": p["district_db"], "tc": p["taluk_db"],
                    "vc": p["village_db"], "sc": p["survey_db"]
                })
                local_db.commit()
                logging.info(f"✅ Survey processed & marked → {p['survey_number_api']}")

            except Exception as e:
                logging.error(f"❌ Error for {p}: {e}")
                local_db.rollback()
            finally:
                local_db.close()

        with ThreadPoolExecutor(max_workers=15) as executor:
            futures = [executor.submit(process_survey, p) for p in surveys]
            for future in as_completed(futures):
                future.result()

        logging.info("🎉 Completed all survey regions for village")

    except Exception as e:
        logging.error(f"Background fetch error for survey region: {e}")
    finally:
        db.close()


def _fetch_subdivision_geometry(district_code, taluk_code, village_code, survey_number, sub_division_number):
    """Helper to fetch a single subdivision geometry from the TNGIS API (mirrors reference script)."""
    payload = {
        "case": "sub_division_number",
        "code_type": "revenue",
        "district_code": str(district_code).zfill(2),
        "taluk_code": str(taluk_code).zfill(2),
        "village_code": str(village_code).zfill(3),
        "survey_number": str(survey_number).strip(),
        "sub_division_number": str(sub_division_number).strip()
    }
    try:
        response = requests.post(API_URL, data=payload, headers=SUBDIV_HEADERS, timeout=10, verify=False)
        data = response.json()
        if data.get("success") == 1 and data.get("data"):
            features = data["data"].get("features", [])
            if features:
                geom = features[0].get("geometry")
                props = features[0].get("properties", {})
                geojson_region = json.dumps(geom) if geom else None
                centroid = json.dumps({
                    "longitude": props.get("centroid_longitude"),
                    "latitude": props.get("centroid_latitude")
                }) if props else None
                return geojson_region, centroid
    except Exception as e:
        logging.error(f"❌ Error fetching geometry for {survey_number}-{sub_division_number}: {e}")
    return None, None


def _bg_fetch_subdivision_regions(district_code: str, taluk_code: str, village_code: str):
    db = db_module.hostdb_SessionLocal()
    try:
        dc_str = (str(district_code).lstrip('0') or '0')
        tc_str = (str(taluk_code).lstrip('0') or '0')
        vc_str = (str(village_code).lstrip('0') or '0')

        query = text("""
            SELECT district_code, taluk_code, village_code, survey_code, sub_division_code
            FROM sub_division
            WHERE region_status = FALSE
            AND ltrim(district_code, '0') = :dc
            AND ltrim(taluk_code, '0') = :tc
            AND ltrim(village_code, '0') = :vc
            ORDER BY district_code, taluk_code, village_code, survey_code
        """)
        rows = db.execute(query, {"dc": dc_str, "tc": tc_str, "vc": vc_str}).fetchall()

        grouped = defaultdict(list)
        for r in rows:
            key = (r.district_code, r.taluk_code, r.village_code, r.survey_code)
            grouped[key].append(r.sub_division_code)

        logging.info(f"🧮 Total surveys to process for subdivision: {len(grouped)}")

        def process_subdiv_survey(district, taluk, village, survey_code, sub_divs):
            local_db = db_module.hostdb_SessionLocal()
            local_db.execute(text("SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL READ COMMITTED"))
            inserted_count = 0
            try:
                for sub_div in sub_divs:
                    district_clean = str(district).strip()
                    taluk_clean = str(taluk).strip()
                    village_clean = str(village).strip()
                    survey_clean = str(survey_code).strip()
                    sub_div_clean = str(sub_div).strip()

                    region, centroid = _fetch_subdivision_geometry(
                        district_clean, taluk_clean, village_clean, survey_clean, sub_div_clean
                    )

                    if region is None:
                        logging.warning(f"⚠️ No region for {survey_clean}-{sub_div_clean}")
                        # Still mark region_status so we don't retry endlessly
                        local_db.execute(text("""
                            UPDATE sub_division SET region_status = TRUE
                            WHERE district_code = :dc AND taluk_code = :tc AND village_code = :vc
                              AND trim(survey_code) = :sc AND trim(sub_division_code) = :sd
                        """), {"dc": district_clean, "tc": taluk_clean, "vc": village_clean,
                               "sc": survey_clean, "sd": sub_div_clean})
                        local_db.commit()
                        continue

                    try:
                        local_db.execute(text("""
                            INSERT INTO sub_division_region (
                                district_code, taluk_code, village_code,
                                survey_number, sub_division_number, region, centroid
                            ) VALUES (:dc, :tc, :vc, :sc, :sd, :region, :centroid)
                            ON CONFLICT DO NOTHING
                        """), {
                            "dc": district_clean, "tc": taluk_clean, "vc": village_clean,
                            "sc": survey_clean, "sd": sub_div_clean,
                            "region": region, "centroid": centroid
                        })

                        local_db.execute(text("""
                            UPDATE sub_division SET region_status = TRUE
                            WHERE district_code = :dc AND taluk_code = :tc AND village_code = :vc
                              AND trim(survey_code) = :sc AND trim(sub_division_code) = :sd
                        """), {"dc": district_clean, "tc": taluk_clean, "vc": village_clean,
                               "sc": survey_clean, "sd": sub_div_clean})

                        local_db.commit()
                        inserted_count += 1
                    except Exception as e:
                        local_db.rollback()
                        logging.warning(f"⚠️ DB Insert Error {survey_clean}-{sub_div_clean}: {e}")
                        continue

                logging.info(f"✅ Processed {inserted_count} new subdivisions for survey {survey_code}")

            except Exception as e:
                logging.error(f"❌ Transaction failed for survey {survey_code}: {e}")
            finally:
                local_db.close()

        with ThreadPoolExecutor(max_workers=15) as executor:
            futures = [
                executor.submit(process_subdiv_survey, d, t, v, s, s_divs)
                for (d, t, v, s), s_divs in grouped.items()
            ]
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as e:
                    logging.error(f"❌ Survey subdiv thread failed: {e}")

        logging.info("🎉 Completed all subdivision regions for village")

    except Exception as e:
        logging.error(f"Background fetch error for subdivision: {e}")
    finally:
        db.close()


@protected_router.post("/tngis/fetch-survey-regions")
def fetch_survey_regions(
    background_tasks: BackgroundTasks,
    district_code: str = Form(...),
    taluk_code: str = Form(...),
    village_code: str = Form(...),
    district_name: str = Form(None),
    taluk_name: str = Form(None),
    village_name: str = Form(None),
    db: Session = Depends(get_db)
):
    # ── Always update district/taluk/village names first (regardless of exists check) ──

    print("district_code", district_code, "taluk_code", taluk_code, "village_code", village_code)
    print("district_name", district_name, "taluk_name", taluk_name, "village_name", village_name)
    try:
        dc_val = (str(district_code).lstrip('0') or '0')
        tc_val = (str(taluk_code).lstrip('0') or '0')
        vc_val = (str(village_code).lstrip('0') or '0').zfill(3)

        if district_name:
            db.execute(text("""
                INSERT INTO district (district_code, district_name)
                SELECT :code, :name
                WHERE NOT EXISTS (
                    SELECT 1 FROM district
                    WHERE ltrim(trim(district_code), '0') = :code
                )
            """), {"code": dc_val, "name": district_name})
            db.execute(text("""
                UPDATE district SET district_name = :name
                WHERE ltrim(trim(district_code), '0') = :code
                  AND (district_name IS NULL OR district_name = '')
            """), {"code": dc_val, "name": district_name})

        if taluk_name:
            # Insert row if not present, then set name if blank
            db.execute(text("""
                INSERT INTO taluk (district_code, taluk_code, taluk_name)
                SELECT :dc, :tc, :name
                WHERE NOT EXISTS (
                    SELECT 1 FROM taluk
                    WHERE ltrim(trim(district_code), '0') = :dc
                      AND ltrim(trim(taluk_code), '0') = :tc
                )
            """), {"dc": dc_val, "tc": tc_val, "name": taluk_name})
            db.execute(text("""
                UPDATE taluk SET taluk_name = :name
                WHERE ltrim(trim(district_code), '0') = :dc
                  AND ltrim(trim(taluk_code), '0') = :tc
                  AND (taluk_name IS NULL OR taluk_name = '')
            """), {"dc": dc_val, "tc": tc_val, "name": taluk_name})

        if village_name:
            # Insert row if not present, then set name if blank
            db.execute(text("""
                INSERT INTO village (district_code, taluk_code, village_code, village_name)
                SELECT :dc, :tc, :vc, :name
                WHERE NOT EXISTS (
                    SELECT 1 FROM village
                    WHERE ltrim(trim(district_code), '0') = :dc
                      AND ltrim(trim(taluk_code), '0') = :tc
                      AND ltrim(trim(village_code), '0') = :vc
                )
            """), {"dc": dc_val, "tc": tc_val, "vc": vc_val, "name": village_name})
            db.execute(text("""
                UPDATE village SET village_name = :name
                WHERE ltrim(trim(district_code), '0') = :dc
                  AND ltrim(trim(taluk_code), '0') = :tc
                  AND ltrim(trim(village_code), '0') = :vc
                  AND (village_name IS NULL OR village_name = '')
            """), {"dc": dc_val, "tc": tc_val, "vc": vc_val, "name": village_name})

        db.commit()
        logging.info(f"✅ Updated district/taluk/village names for dc={dc_val}, tc={tc_val}, vc={vc_val}")
    except Exception as e:
        db.rollback()
        logging.error(f"Error updating base location tables: {e}")

    # ── Validation: stop here if data already exists in survey_region ──
    exists = db.query(SurveyRegion.id).filter(
        func.ltrim(SurveyRegion.district_code, '0') == (str(district_code).lstrip('0') or '0'),
        func.ltrim(SurveyRegion.taluk_code, '0') == (str(taluk_code).lstrip('0') or '0'),
        func.ltrim(SurveyRegion.village_code, '0') == (str(village_code).lstrip('0') or '0')
    ).first()

    if exists:
        return JSONResponse(status_code=200, content={"status": "exists", "message": "Village survey regions data already exists."})


    # If no data in survey_region (fresh or deleted), reset survey flags so bg task can find them
    try:
        dc_val = (str(district_code).lstrip('0') or '0')
        tc_val = (str(taluk_code).lstrip('0') or '0')
        vc_val = (str(village_code).lstrip('0') or '0')
        db.execute(text("""
            UPDATE survey SET survey_region = false
            WHERE ltrim(trim(district_code), '0') = :dc
              AND ltrim(trim(taluk_code), '0') = :tc
              AND ltrim(trim(village_code), '0') = :vc
        """), {"dc": dc_val, "tc": tc_val, "vc": vc_val})
        db.commit()
        logging.info(f"🔄 Reset survey_region flags for dc={dc_val}, tc={tc_val}, vc={vc_val}")
    except Exception as e:
        db.rollback()
        logging.error(f"Error resetting survey flags: {e}")

    # Needs fetching
    background_tasks.add_task(_bg_fetch_survey_regions, district_code, taluk_code, village_code)
    return JSONResponse(status_code=200, content={"status": "fetching", "message": "Survey region fetch started successfully in the background."})


@protected_router.post("/tngis/fetch-subdivision-regions")
def fetch_subdivision_regions(
    background_tasks: BackgroundTasks,
    district_code: str = Form(...),
    taluk_code: str = Form(...),
    village_code: str = Form(...),
    district_name: str = Form(None),
    taluk_name: str = Form(None),
    village_name: str = Form(None),
    db: Session = Depends(get_db)
):
    # ── Always update district/taluk/village names first (regardless of exists check) ──
    print("district_code", district_code, "taluk_code", taluk_code, "village_code", village_code)
    print("district_name", district_name, "taluk_name", taluk_name, "village_name", village_name)

    try:
        dc_val = (str(district_code).lstrip('0') or '0')
        tc_val = (str(taluk_code).lstrip('0') or '0')
        vc_val = (str(village_code).lstrip('0') or '0').zfill(3)

        if district_name:
            db.execute(text("""
                INSERT INTO district (district_code, district_name)
                SELECT :code, :name
                WHERE NOT EXISTS (
                    SELECT 1 FROM district
                    WHERE ltrim(trim(district_code), '0') = :code
                )
            """), {"code": dc_val, "name": district_name})
            db.execute(text("""
                UPDATE district SET district_name = :name
                WHERE ltrim(trim(district_code), '0') = :code
                  AND (district_name IS NULL OR district_name = '')
            """), {"code": dc_val, "name": district_name})

        if taluk_name:
            db.execute(text("""
                INSERT INTO taluk (district_code, taluk_code, taluk_name)
                SELECT :dc, :tc, :name
                WHERE NOT EXISTS (
                    SELECT 1 FROM taluk
                    WHERE ltrim(trim(district_code), '0') = :dc
                      AND ltrim(trim(taluk_code), '0') = :tc
                )
            """), {"dc": dc_val, "tc": tc_val, "name": taluk_name})
            db.execute(text("""
                UPDATE taluk SET taluk_name = :name
                WHERE ltrim(trim(district_code), '0') = :dc
                  AND ltrim(trim(taluk_code), '0') = :tc
                  AND (taluk_name IS NULL OR taluk_name = '')
            """), {"dc": dc_val, "tc": tc_val, "name": taluk_name})

        if village_name:
            db.execute(text("""
                INSERT INTO village (district_code, taluk_code, village_code, village_name)
                SELECT :dc, :tc, :vc, :name
                WHERE NOT EXISTS (
                    SELECT 1 FROM village
                    WHERE ltrim(trim(district_code), '0') = :dc
                      AND ltrim(trim(taluk_code), '0') = :tc
                      AND ltrim(trim(village_code), '0') = :vc
                )
            """), {"dc": dc_val, "tc": tc_val, "vc": vc_val, "name": village_name})
            db.execute(text("""
                UPDATE village SET village_name = :name
                WHERE ltrim(trim(district_code), '0') = :dc
                  AND ltrim(trim(taluk_code), '0') = :tc
                  AND ltrim(trim(village_code), '0') = :vc
                  AND (village_name IS NULL OR village_name = '')
            """), {"dc": dc_val, "tc": tc_val, "vc": vc_val, "name": village_name})

        db.commit()
        logging.info(f"✅ Updated district/taluk/village names for dc={dc_val}, tc={tc_val}, vc={vc_val}")
    except Exception as e:
        db.rollback()
        logging.error(f"Error updating base location tables: {e}")

    # ── Validation: stop here if data already exists in sub_division_region ──
    exists = db.query(SubDivisionRegion.id).filter(
        func.ltrim(SubDivisionRegion.district_code, '0') == (str(district_code).lstrip('0') or '0'),
        func.ltrim(SubDivisionRegion.taluk_code, '0') == (str(taluk_code).lstrip('0') or '0'),
        func.ltrim(SubDivisionRegion.village_code, '0') == (str(village_code).lstrip('0') or '0')
    ).first()

    if exists:
        return JSONResponse(status_code=200, content={"status": "exists", "message": "Village subdivision regions data already exists."})



    # If no data in sub_division_region (fresh or deleted), reset sub_division flags so bg task can find them
    try:
        dc_val = (str(district_code).lstrip('0') or '0')
        tc_val = (str(taluk_code).lstrip('0') or '0')
        vc_val = (str(village_code).lstrip('0') or '0')
        db.execute(text("""
            UPDATE sub_division SET region_status = false
            WHERE ltrim(trim(district_code), '0') = :dc
              AND ltrim(trim(taluk_code), '0') = :tc
              AND ltrim(trim(village_code), '0') = :vc
        """), {"dc": dc_val, "tc": tc_val, "vc": vc_val})
        db.commit()
        logging.info(f"🔄 Reset subdivision region_status flags for dc={dc_val}, tc={tc_val}, vc={vc_val}")
    except Exception as e:
        db.rollback()
        logging.error(f"Error resetting subdivision flags: {e}")

    # Needs fetching
    background_tasks.add_task(_bg_fetch_subdivision_regions, district_code, taluk_code, village_code)
    return JSONResponse(status_code=200, content={"status": "fetching", "message": "Subdivision region fetch started successfully in the background."})

@protected_router.get("/tngis/fetch-status")
def get_fetch_status(
    fetch_type: str,
    district_code: str,
    taluk_code: str,
    village_code: str,
    db: Session = Depends(get_db)
):
    """
    Returns the number of remaining records that still need to be fetched for a village.
    fetch_type determines which table to check ('survey' or 'subdivision').
    """
    dc_str = (str(district_code).lstrip('0') or '0')
    tc_str = (str(taluk_code).lstrip('0') or '0')
    vc_str = (str(village_code).lstrip('0') or '0')

    try:
        if fetch_type == "survey":
            query = text("""
                SELECT COUNT(*)
                FROM survey
                WHERE (survey_region = false OR survey_region IS NULL)
                AND ltrim(trim(district_code), '0') = :dc 
                AND ltrim(trim(taluk_code), '0') = :tc 
                AND ltrim(trim(village_code), '0') = :vc
            """)
        elif fetch_type == "subdivision":
            query = text("""
                SELECT COUNT(*)
                FROM sub_division
                WHERE region_status = FALSE
                AND ltrim(district_code, '0') = :dc 
                AND ltrim(taluk_code, '0') = :tc 
                AND ltrim(village_code, '0') = :vc
            """)
        else:
            raise HTTPException(status_code=400, detail="Invalid fetch_type. Must be 'survey' or 'subdivision'.")

        result = db.execute(query, {"dc": dc_str, "tc": tc_str, "vc": vc_str}).scalar()
        return {"remaining": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
