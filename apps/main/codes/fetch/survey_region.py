import requests
import psycopg2
import time
import logging
from psycopg2.extras import Json
from concurrent.futures import ThreadPoolExecutor, as_completed

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

API_URL = "https://tngis.tn.gov.in/apps/generic_api/v1/get_geom"
HEADERS = {
    "X-APP-NAME": "NOC",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "User-Agent": "Mozilla/5.0",
}

DB_CONFIG = {
    "host": "localhost",
    "database": "step2_db",
    "user": "postgres",
    "password": "ccsai"
}


def process_survey(p):
    conn = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        payload = {
            "district_code": p["district_code_api"],
            "taluk_code": p["taluk_code_api"],
            "village_code": p["village_code_api"],
            "survey_number": p["survey_number_api"],
            "code_type": "revenue",
            "case": "survey_number"
        }

        logging.info(f"🔹 Fetching region → {payload}")
        response = requests.post(API_URL, data=payload, headers=HEADERS, timeout=30)
        response.raise_for_status()
        data = response.json()
        features = data.get("data", {}).get("features", [])

        with conn.cursor() as cur:
            if not data.get("success") or not features:
                logging.warning(f"⚠ No polygon found → {p}")
            else:
                for feature in features:
                    geom = feature["geometry"]
                    props = feature["properties"]
                    centroid_lat = props.get("centroid_latitude")
                    centroid_lng = props.get("centroid_longitude")

                    cur.execute("""
                        INSERT INTO survey_region (
                            district_code, taluk_code, village_code, survey_code,
                            geom, centroid_lat, centroid_lng
                        )
                        VALUES (%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT DO NOTHING
                    """, (
                        p["district_code_api"],
                        p["taluk_code_api"],
                        p["village_code_api"],
                        p["survey_number_api"],
                        Json(geom), centroid_lat, centroid_lng
                    ))

            # 💥 Mark survey complete using **original DB values**
            cur.execute("""
                UPDATE survey SET survey_region = true
                WHERE district_code = %s AND taluk_code = %s
                AND village_code = %s AND survey_code = %s
            """, (p["district_db"], p["taluk_db"], p["village_db"], p["survey_db"]))

            conn.commit()

        logging.info(f"✅ Survey processed & marked → {p}")

    except Exception as e:
        logging.error(f"❌ Error for {p}: {e}")
        if conn:
            conn.rollback()
    finally:
        if conn:
            conn.close()


def main():
    conn = psycopg2.connect(**DB_CONFIG)
    with conn.cursor() as cur:
        cur.execute("""
           SELECT district_code, taluk_code, village_code, survey_code
        FROM survey
        WHERE (survey_region = false OR survey_region IS NULL)
        AND district_code = '10'
        AND taluk_code = '12'
        AND village_code IN ('43');
        """)
        rows = cur.fetchall()
    conn.close()

    logging.info(f"📌 Total pending for district : {len(rows)}")

    # Prepare survey list with both API values & original DB values
    surveys = []
    for d, t, v, s in rows:
        surveys.append({
            "district_db": d,          # for UPDATE query
            "taluk_db": t,
            "village_db": v,
            "survey_db": s,

            "district_code_api": str(d).zfill(2),  # for API call
            "taluk_code_api": str(t).zfill(2),
            "village_code_api": str(v).zfill(3),
            "survey_number_api": str(s).strip()
        })

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(process_survey, p) for p in surveys]
        for future in as_completed(futures):
            future.result()
            time.sleep(0.1)  # slight delay to avoid API block

    logging.info("🎉 Completed all survey regions for district")


if __name__ == "__main__":
    main()
