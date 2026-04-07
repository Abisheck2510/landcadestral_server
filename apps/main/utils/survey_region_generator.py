
import psycopg2
import pandas as pd
import ast
import ezdxf
import shapefile
from pyproj import Transformer
import os
import io
import zipfile
import shutil
from shapely.geometry import shape, Polygon, MultiPolygon
from shapely.ops import unary_union
from apps.main.config import HOSTDB_URL
from sqlalchemy.engine import make_url

def get_db_connection():
    url = make_url(HOSTDB_URL)
    return psycopg2.connect(
        host=url.host,
        dbname=url.database,
        user=url.username,
        password=url.password,
        port=url.port or 5432
    )

def fetch_district_name(dist_code):
    conn = get_db_connection()
    cur = conn.cursor()
    query = "SELECT district_name FROM district WHERE ltrim(district_code, '0') = %s;"
    cur.execute(query, ((str(dist_code).lstrip('0') or '0'),))
    result = cur.fetchone()
    cur.close()
    conn.close()
    return result[0] if result else "Unknown"

def fetch_taluk_name(dist_code, taluk_code):
    conn = get_db_connection()
    cur = conn.cursor()
    query = """
        SELECT taluk_name 
        FROM taluk 
        WHERE ltrim(district_code, '0') = %s 
          AND ltrim(taluk_code, '0') = %s;
    """
    cur.execute(query, ((str(dist_code).lstrip('0') or '0'), (str(taluk_code).lstrip('0') or '0')))
    result = cur.fetchone()
    cur.close()
    conn.close()
    return result[0] if result else "Unknown"

def fetch_village_name(dist_code, taluk_code, village_code):
    conn = get_db_connection()
    cur = conn.cursor()
    query = """
        SELECT village_name
        FROM village
        WHERE ltrim(district_code, '0') = %s
          AND ltrim(taluk_code, '0') = %s
          AND ltrim(village_code, '0') = %s;
    """
    cur.execute(query, ((str(dist_code).lstrip('0') or '0'), (str(taluk_code).lstrip('0') or '0'), (str(village_code).lstrip('0') or '0')))
    result = cur.fetchone()
    cur.close()
    conn.close()
    return result[0] if result else None

def fetch_survey_regions(dist_code, taluk_code, village_code):
    conn = get_db_connection()
    cur = conn.cursor()

    query = """
        SELECT 
            survey_code,
            geom::json,
            centroid_lat,
            centroid_lng
        FROM survey_region
        WHERE ltrim(district_code, '0') = %s
          AND ltrim(taluk_code, '0') = %s
          AND ltrim(village_code, '0') = %s;
    """

    cur.execute(query, ((str(dist_code).lstrip('0') or '0'), (str(taluk_code).lstrip('0') or '0'), (str(village_code).lstrip('0') or '0')))
    rows = cur.fetchall()
    cur.close()
    conn.close()

    return pd.DataFrame(rows, columns=["survey_number", "geojson_geom", "centroid_lat", "centroid_lng"])

def generate_survey_region_files_logic(district_code, taluk_code, village_code, output_base_dir="generated_survey_regions"):
    
    # Normalize inputs
    dist_in = (str(district_code).lstrip('0') or '0')
    taluk_in = (str(taluk_code).lstrip('0') or '0')
    village_in = (str(village_code).lstrip('0') or '0')

    village_name = fetch_village_name(dist_in, taluk_in, village_in)
    district_name = fetch_district_name(dist_in)
    taluk_name = fetch_taluk_name(dist_in, taluk_in)

    if not village_name:
        raise ValueError("Village name not found")

    df = fetch_survey_regions(dist_in, taluk_in, village_in)
    if df.empty:
        raise ValueError("No survey records found in survey_region")

    # Format: DistrictName_TalukName_VillageName_Survey
    folder_name = f"{district_name}_{taluk_name}_{village_name}_survey"

    transformer = Transformer.from_crs("EPSG:4326", "EPSG:32644", always_xy=True)

    # 1. DXF SETUP
    doc = ezdxf.new(dxfversion="R2010")
    msp = doc.modelspace()


    APP_ID = "SURVEY_INFO"
    if APP_ID not in doc.appids:
        doc.appids.new(APP_ID)
    LAYER_NAME = "BOUNDARY"
    if LAYER_NAME not in doc.layers:
        doc.layers.new(name=LAYER_NAME, dxfattribs={"color": 7})

    xdata_content = [
        (1001, APP_ID),
        (1000, f"District Code: {district_code}"),
        (1000, f"District Name: {district_name}"),
        (1000, f"Taluk Code: {taluk_code}"),
        (1000, f"Taluk Name: {taluk_name}"),
        (1000, f"Village Code: {village_code}"),
        (1000, f"Village Name: {village_name}")
    ]

    # ==========================================================
    #                    SHAPEFILE IN MEMORY
    # ==========================================================
    shp_stream = io.BytesIO()
    shx_stream = io.BytesIO()
    dbf_stream = io.BytesIO()

    w = shapefile.Writer(
        shp=shp_stream,
        shx=shx_stream,
        dbf=dbf_stream
    )

    w.autoBalance = 1
    w.field("DIST_NAME",  "C", size=50)
    w.field("TALUK_NAME", "C", size=50)
    w.field("VLG_NAME",   "C", size=50)
    w.field("SURVEY_NO",  "C", size=20)

    # ==========================================================
    #                    PROCESS GEOMETRY
    # ==========================================================
    survey_groups = {}
    survey_centroids = {}
    added_lines = set()

    for idx, row in df.iterrows():
        try:
            survey_no = str(row["survey_number"]).strip()
            geojson = row["geojson_geom"]

            if isinstance(geojson, str):
                geojson = ast.literal_eval(geojson)

            # convert geojson to shapely geometry (handles Polygon & MultiPolygon)
            shp_geom = shape(geojson)

            survey_groups.setdefault(survey_no, []).append(shp_geom)
            
            # Store centroid if available (take the first one found for the survey_no)
            if survey_no not in survey_centroids:
                c_lat = row.get("centroid_lat")
                c_lng = row.get("centroid_lng")
                if pd.notna(c_lat) and pd.notna(c_lng):
                    survey_centroids[survey_no] = (c_lat, c_lng)

        except Exception as e:
            print(f"Error grouping row {idx}: {e}")

    all_coords = []

    for survey_no, geom_list in survey_groups.items():
        try:
            merged_geom = unary_union(geom_list)

            # merged_geom can be Polygon or MultiPolygon
            polygons = []
            if isinstance(merged_geom, Polygon):
                polygons = [merged_geom]
            elif isinstance(merged_geom, MultiPolygon):
                polygons = list(merged_geom.geoms)
            else:
                # skip unexpected geometry types
                continue
                
            text_drawn = False

            for poly in polygons:
                coords_ll = list(poly.exterior.coords)

                coords = []
                for lon, lat in coords_ll:
                    x, y = transformer.transform(lon, lat)
                    coords.append((x, y))
                    all_coords.append((x, y))

                # DXF Line
                for i in range(len(coords)):
                    x1, y1 = coords[i]
                    x2, y2 = coords[(i + 1) % len(coords)]
                    
                    p1 = (round(x1, 3), round(y1, 3))
                    p2 = (round(x2, 3), round(y2, 3))
                    line_key = tuple(sorted([p1, p2]))
                    
                    if line_key not in added_lines:
                        line = msp.add_line((x1, y1), (x2, y2), dxfattribs={"color": 7, "layer": LAYER_NAME})
                        line.set_xdata(APP_ID, xdata_content)
                        added_lines.add(line_key)

                # Centroid Text (Draw only once per survey number)
                if not text_drawn:
                    cx, cy = None, None
                    
                    # Try DB Centroid
                    if survey_no in survey_centroids:
                        c_lat, c_lng = survey_centroids[survey_no]
                        if pd.notna(c_lat) and pd.notna(c_lng) and str(c_lat).strip() and str(c_lng).strip():
                            try:
                                cx, cy = transformer.transform(float(c_lng), float(c_lat))
                            except Exception as e:
                                pass
                    
                    if cx is None:
                        # Fallback to calculated centroid
                        cx = sum([c[0] for c in coords]) / len(coords)
                        cy = sum([c[1] for c in coords]) / len(coords)

                    text = msp.add_text(survey_no, dxfattribs={"height": 2.5, "color": 7, "layer": LAYER_NAME})
                    text.dxf.insert = (cx, cy)
                    text.set_xdata(APP_ID, xdata_content)
                    
                    text_drawn = True

                w.poly([coords])
                w.record(
                    DIST_NAME=district_name,
                    TALUK_NAME=taluk_name,
                    VLG_NAME=village_name,
                    SURVEY_NO=survey_no
                )

        except Exception as e:
            print(f"Error processing survey {survey_no}: {e}")

    # Metadata
    if all_coords:
        min_x = min(c[0] for c in all_coords)
        max_y = max(c[1] for c in all_coords)
        meta_x = min_x
        meta_y = max_y + 20
        metadata_text = (
            f"District : {district_code} - {district_name}\n"
            f"Taluk    : {taluk_code} - {taluk_name}\n"
            f"Village  : {village_code} - {village_name}"
        )
        mtext = msp.add_mtext(metadata_text, dxfattribs={"layer": LAYER_NAME})
        mtext.dxf.char_height = 5
        mtext.dxf.insert = (meta_x, meta_y)
        mtext.dxf.width = 100
        mtext.set_xdata(APP_ID, xdata_content)

    string_stream = io.StringIO()
    doc.write(string_stream)
    dxf_bytes = string_stream.getvalue().encode("utf-8")


    w.close()
    shp_stream.seek(0)
    shx_stream.seek(0)
    dbf_stream.seek(0)

    # ==========================================================
    #                    CREATE ZIP IN MEMORY
    # ==========================================================
    zip_buffer = io.BytesIO()

    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zipf:
        zipf.writestr(f"{folder_name}.dxf", dxf_bytes)
        zipf.writestr(f"{folder_name}.shp", shp_stream.getvalue())
        zipf.writestr(f"{folder_name}.shx", shx_stream.getvalue())
        zipf.writestr(f"{folder_name}.dbf", dbf_stream.getvalue())

    zip_buffer.seek(0)

    return zip_buffer
