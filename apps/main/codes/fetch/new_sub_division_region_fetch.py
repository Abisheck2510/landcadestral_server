# import requests
# import json
# import psycopg2
# from shapely.geometry import shape
# from psycopg2.extras import Json
# from concurrent.futures import ThreadPoolExecutor, as_completed
# from collections import defaultdict

# # ─── Database Configuration ─────────────────────────────
# db_config = {
#     'dbname': 'update_step2',
#     'user': 'postgres',
#     'password': 'root',
#     'host': 'localhost',
#     'port': '5432'
# }

# # ─── Fetch region from TN-GIS API ───────────────────────
# def fetch_subdivision_geometry(district_code, taluk_code, village_code, survey_number, sub_division_number):
#     url = "https://tngis.tn.gov.in/apps/generic_api/v1/get_geom"
#     payload = {
#     "case": "sub_division_number",
#     "code_type": "revenue",
#     "district_code": str(district_code).zfill(2),
#     "taluk_code": str(taluk_code).zfill(2),
#     "village_code": str(village_code).zfill(3),
#     "survey_number": str(survey_number).strip(),          # <-- strip spaces
#     "sub_division_number": str(sub_division_number).strip()   # <-- strip spaces
# }
#     print(payload,"sss  ")
#     headers = {
#         "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
#         "X-APP-NAME": "NOC",
#         "X-Requested-With": "XMLHttpRequest",
#         "User-Agent": "Mozilla/5.0",
#         "Referer": "https://tngis.tn.gov.in/apps/gi_viewer/",
#         "Origin": "https://tngis.tn.gov.in"
#     }

#     try:
#         response = requests.post(url, data=payload, headers=headers, timeout=10)
#         data = response.json()

#         if data.get("success") == 1 and data.get("data"):
#             features = data["data"]["features"]
#             if features:
#                 geom = features[0]["geometry"]
#                 geojson_shape = shape(geom)
#                 return Json(geojson_shape.__geo_interface__)
#     except Exception as e:
#         print(f"❌ Error fetching geometry for {survey_number}-{sub_division_number}: {e}")

#     return None

# # ─── Insert All Subdivisions For One Survey ─────────────
# def process_survey(district, taluk, village, survey_code, sub_division_codes):
#     conn = psycopg2.connect(**db_config)
#     inserted_count = 0
#     try:
#         with conn.cursor() as cur:
#             for sub_div in sub_division_codes:
#                 region = fetch_subdivision_geometry(district, taluk, village, survey_code, sub_div)
#                 if not region:
#                     print(f"⚠️ No region for {survey_code}-{sub_div}")
#                     continue

#                 try:
#                     cur.execute("""
#                         INSERT INTO sub_division_region (
#                             district_code, taluk_code, village_code,
#                             survey_number, sub_division_number, region
#                         ) VALUES (%s, %s, %s, %s, %s, %s)
#                         ON CONFLICT DO NOTHING;
#                     """, (district, taluk, village, survey_code, sub_div, region))
#                     inserted_count += 1
#                 except Exception as e:
#                     print(f"❌ DB Insert Error {survey_code}-{sub_div}: {e}")
#                     continue

#             # ✅ After inserting all, mark survey as complete
           
#             cur.execute("""
#                 UPDATE survey
#                 SET status = TRUE
#                 WHERE district_code = %s AND taluk_code = %s AND village_code = %s AND survey_code = %s;
#             """, (district, taluk, village, survey_code))
#             print(f"✅ Survey {survey_code} marked complete with {inserted_count} subdivisions")

#         conn.commit()

#     except Exception as e:
#         conn.rollback()
#         print(f"❌ Transaction failed for survey {survey_code}: {e}")
#     finally:
#         conn.close()

# # ─── Main Execution ─────────────────────────────────────
# if __name__ == "__main__":
#     conn = psycopg2.connect(**db_config)
#     cur = conn.cursor()

#     cur.execute("""
#         SELECT district_code, taluk_code, village_code, survey_code, sub_division_code
#         FROM sub_division
#         WHERE district_code = '12'
#         AND NOT EXISTS (
#             SELECT 1 FROM sub_division_region r
#             WHERE r.district_code = sub_division.district_code
#               AND r.taluk_code = sub_division.taluk_code
#               AND r.village_code = sub_division.village_code
#               AND r.survey_number = sub_division.survey_code
#               AND r.sub_division_number = sub_division.sub_division_code
#         )
#         ORDER BY district_code, taluk_code, village_code, survey_code
#                 limit 10;
#     """)

#     rows = cur.fetchall()
#     conn.close()

#     # Group by survey
#     grouped = defaultdict(list)
#     for district, taluk, village, survey_code, sub_div in rows:
#         key = (district, taluk, village, survey_code)
#         grouped[key].append(sub_div)

#     print(f"🧮 Total surveys to process: {len(grouped)}")

#     # Use thread pool per survey
#     with ThreadPoolExecutor(max_workers=12) as executor:
#         futures = [
#             executor.submit(process_survey, district, taluk, village, survey_code, sub_divs)
#             for (district, taluk, village, survey_code), sub_divs in grouped.items()
#         ]
#         for future in as_completed(futures):
#             try:
#                 future.result()
#             except Exception as e:
#                 print(f"❌ Survey thread failed: {e}")

import requests
import psycopg2
from psycopg2.extras import Json
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import defaultdict

# ─── Database Configuration ─────────────────────────────
db_config = {
    'dbname': 'step2_db',
    'user': 'postgres',
    'password': 'ccsai',
    'host': 'localhost',
    'port': '5432'
}

# ─── Fetch region and centroid from TN-GIS API ─────────
def fetch_subdivision_geometry(district_code, taluk_code, village_code, survey_number, sub_division_number):
    url = "https://tngis.tn.gov.in/apps/generic_api/v1/get_geom"
    payload = {
        "case": "sub_division_number",
        "code_type": "revenue",
        "district_code": str(district_code).zfill(2),
        "taluk_code": str(taluk_code).zfill(2),
        "village_code": str(village_code).zfill(3),
        "survey_number": str(survey_number).strip(),
        "sub_division_number": str(sub_division_number).strip()
    }

    headers = {
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-APP-NAME": "NOC",
        "X-Requested-With": "XMLHttpRequest",
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://tngis.tn.gov.in/apps/gi_viewer/",
        "Origin": "https://tngis.tn.gov.in"
    }

    try:
        response = requests.post(url, data=payload, headers=headers, timeout=10)
        data = response.json()

        if data.get("success") == 1 and data.get("data"):
            features = data["data"].get("features", [])
            if features:
                geom = features[0].get("geometry")
                props = features[0].get("properties", {})

                geojson_region = Json(geom) if geom else None
                centroid = Json({
                    "longitude": props.get("centroid_longitude"),
                    "latitude": props.get("centroid_latitude")
                }) if props else None

                return geojson_region, centroid
    except Exception as e:
        print(f"❌ Error fetching geometry for {survey_number}-{sub_division_number}: {e}")

    return None, None


# ─── Insert All Subdivisions For One Survey ─────────────
def process_survey(district, taluk, village, survey_code, sub_division_codes):
    conn = psycopg2.connect(**db_config)
    conn.autocommit = True
    inserted_count = 0

    try:
        with conn.cursor() as cur:
            for sub_div in sub_division_codes:
                # ✅ Check if already present in sub_division_region

                # 🔍 Fetch region if not already inserted
                region, centroid = fetch_subdivision_geometry(district, taluk, village, survey_code, sub_div)

                if region is None:
                    print(f"⚠️ No region for {survey_code}-{sub_div}")
                    continue
                district_clean = str(district).strip() if district else None
                taluk_clean = str(taluk).strip() if taluk else None
                village_clean = str(village).strip() if village else None

                sub_div_clean = str(sub_div).strip() if sub_div else None
                sur_div_clean = str(survey_code).strip() if survey_code else None


                try:
                    cur.execute("""
                        INSERT INTO sub_division_region (
                            district_code, taluk_code, village_code,
                            survey_number, sub_division_number, region, centroid
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT DO NOTHING;
                    """, (district_clean, taluk_clean, village_clean, sur_div_clean, sub_div_clean, region, centroid))

                    # ✅ Update sub_division table
                    cur.execute("""
                        UPDATE sub_division
                        SET region_status = TRUE
                        WHERE district_code = %s AND taluk_code = %s AND village_code = %s 
                          AND survey_code = %s AND sub_division_code = %s;
                    """, (district_clean, taluk_clean, village_clean, sur_div_clean, sub_div_clean))

                    inserted_count += 1
                except Exception as e:
                    print(f"⚠️ DB Insert Error {survey_code}-{sub_div}: {e}")
                    continue

            print(f"✅ Processed {inserted_count} new subdivisions for survey {survey_code}")

    except Exception as e:
        print(f"❌ Transaction failed for survey {survey_code}: {e}")
    finally:
        conn.close()



# ─── Main Execution ─────────────────────────────────────
if __name__ == "__main__":
    conn = psycopg2.connect(**db_config)
    cur = conn.cursor()

    # ✅ Select subdivisions from specific taluks and only if region_status = false
    cur.execute("""
        SELECT district_code, taluk_code, village_code, survey_code, sub_division_code
        FROM sub_division
        WHERE region_status = FALSE
         AND district_code ='10'
          AND taluk_code ='12'
        AND village_code IN ('43')
        ORDER BY district_code, taluk_code, village_code, survey_code
    """)

    rows = cur.fetchall()
    conn.close()

    # Group by (district, taluk, village, survey)
    grouped = defaultdict(list)
    for district, taluk, village, survey_code, sub_div in rows:
        key = (district, taluk, village, survey_code)
        grouped[key].append(sub_div)

    print(f"🧮 Total surveys to process: {len(grouped)}")

    # Run parallel processing using threads
    with ThreadPoolExecutor(max_workers=12) as executor:
        futures = [
            executor.submit(process_survey, district, taluk, village, survey_code, sub_divs)
            for (district, taluk, village, survey_code), sub_divs in grouped.items()
        ]
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as e:
                print(f"❌ Survey thread failed: {e}")
