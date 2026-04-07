
import psycopg2
import pandas as pd
import ast
import ezdxf
import shapefile
from pyproj import Transformer
import os
import zipfile
import shutil
from shapely.geometry import shape
from apps.main.config import HOSTDB_URL
from sqlalchemy.engine import make_url
import io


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


def fetch_subdivision_regions(dist_code, taluk_code, village_code):
    conn = get_db_connection()
    cur = conn.cursor()

    query = """
        SELECT 
            survey_number,
            sub_division_number,
            region::json,
            centroid::json
        FROM sub_division_region
        WHERE ltrim(district_code, '0') = %s
          AND ltrim(taluk_code, '0') = %s
          AND ltrim(village_code, '0') = %s;
    """

    cur.execute(query, ((str(dist_code).lstrip('0') or '0'), (str(taluk_code).lstrip('0') or '0'), (str(village_code).lstrip('0') or '0')))
    rows = cur.fetchall()
    cur.close()
    conn.close()

    columns = ["survey_number", "sub_division_number", "geojson_geom", "centroid_json"]
    return pd.DataFrame(rows, columns=columns)

# def generate_subdivision_files_logic(district_code, taluk_code, village_code, output_base_dir="generated_subdivisions"):
    
#     # Normalize inputs
#     dist_in = (str(district_code).lstrip('0') or '0')
#     taluk_in = (str(taluk_code).lstrip('0') or '0')
#     village_in = (str(village_code).lstrip('0') or '0')

#     village_name = fetch_village_name(dist_in, taluk_in, village_in)
#     district_name = fetch_district_name(dist_in)
#     taluk_name = fetch_taluk_name(dist_in, taluk_in)

#     if not village_name:
#         raise ValueError("Village name not found")

#     df = fetch_subdivision_regions(dist_in, taluk_in, village_in)
#     if df.empty:
#         raise ValueError("No survey records found in survey_region")

#     # Format: DistrictName_TalukName_VillageName_Subdivision
#     folder_name = f"{district_name}_{taluk_name}_{village_name}_subdivision"
#     # Create a unique path
#     output_folder = os.path.join(output_base_dir, folder_name)
#     if os.path.exists(output_folder):
#         shutil.rmtree(output_folder)
#     os.makedirs(output_folder, exist_ok=True)

#     dxf_filename = os.path.join(output_folder, f"{folder_name}_FMB.dxf")
#     shp_filename = os.path.join(output_folder, f"{folder_name}_FMB.shp")

#     transformer = Transformer.from_crs("EPSG:4326", "EPSG:32643", always_xy=True)

#     # 1. DXF SETUP
#     doc = ezdxf.new(dxfversion="R2010")
#     msp = doc.modelspace()
#     APP_ID = "SUBDIVISION_INFO"
#     if APP_ID not in doc.appids:
#         doc.appids.new(APP_ID)
#     LAYER_NAME = "BOUNDARY"
#     if LAYER_NAME not in doc.layers:
#         doc.layers.new(name=LAYER_NAME, dxfattribs={"color": 7})

#     xdata_content = [
#         (1001, APP_ID),
#         (1000, f"District Code: {district_code}"),
#         (1000, f"District Name: {district_name}"),
#         (1000, f"Taluk Code: {taluk_code}"),
#         (1000, f"Taluk Name: {taluk_name}"),
#         (1000, f"Village Code: {village_code}"),
#         (1000, f"Village Name: {village_name}")
#     ]

#     # 2. SHAPEFILE SETUP
#     w = shapefile.Writer(shp_filename)
#     w.autoBalance = 1
#     w.field("SURVEY_NO", "C")

#     all_coords = []

#     for idx, row in df.iterrows():
#         try:
#             geojson = row["geojson_geom"]
#             if isinstance(geojson, str):
#                 geojson = ast.literal_eval(geojson)
            
#             gtype = geojson.get("type")
#             all_rings = []

#             if gtype == "Polygon":
#                 all_rings.append(geojson["coordinates"][0])
#             elif gtype == "MultiPolygon":
#                 for polygon in geojson["coordinates"]:
#                     all_rings.append(polygon[0])
#             else:
#                 continue

#             for coords_ll in all_rings:
#                 coords = []
#                 for lon, lat in coords_ll:
#                     x, y = transformer.transform(lon, lat)
#                     coords.append((x, y))
#                     all_coords.append((x, y))

#                 # DXF Line
#                 for i in range(len(coords)):
#                     x1, y1 = coords[i]
#                     x2, y2 = coords[(i + 1) % len(coords)]
#                     line = msp.add_line((x1, y1), (x2, y2), dxfattribs={"color": 7, "layer": LAYER_NAME})
#                     line.set_xdata(APP_ID, xdata_content)

#                 # Centroid
#                 cx = sum([c[0] for c in coords]) / len(coords)
#                 cy = sum([c[1] for c in coords]) / len(coords)

#                 survey_no = str(row["survey_number"])
#                 sub_div_no = row["sub_division_number"]
                
#                 is_valid_subdiv = False
#                 if pd.notna(sub_div_no):
#                     s_str = str(sub_div_no).strip()
#                     if s_str and s_str.lower() != 'nan':
#                         is_valid_subdiv = True
#                         sub_div_no = s_str

#                 if is_valid_subdiv:
#                     text_label = f"{survey_no}/{sub_div_no}"
#                 else:
#                     text_label = survey_no

#                 text = msp.add_text(text_label, dxfattribs={"height": 2.5, "color": 7, "layer": LAYER_NAME})
#                 text.dxf.insert = (cx, cy)
#                 text.set_xdata(APP_ID, xdata_content)

#                 w.poly([coords])
#                 w.record(text_label)

#         except Exception as e:
#             print(f"Error row {idx}: {e}")

#     # Metadata
#     if all_coords:
#         min_x = min(c[0] for c in all_coords)
#         max_y = max(c[1] for c in all_coords)
#         meta_x = min_x
#         meta_y = max_y + 20
#         metadata_text = (
#             f"District : {district_code} - {district_name}\n"
#             f"Taluk    : {taluk_code} - {taluk_name}\n"
#             f"Village  : {village_code} - {village_name}"
#         )
#         mtext = msp.add_mtext(metadata_text, dxfattribs={"layer": LAYER_NAME})
#         mtext.dxf.char_height = 5
#         mtext.dxf.insert = (meta_x, meta_y)
#         mtext.dxf.width = 100
#         mtext.set_xdata(APP_ID, xdata_content)

#     doc.saveas(dxf_filename)
#     w.close()

#     # Create ZIP
#     zip_filename = f"{output_folder}.zip"
#     with zipfile.ZipFile(zip_filename, 'w', zipfile.ZIP_DEFLATED) as zipf:
#         for root, dirs, files in os.walk(output_folder):
#             for file in files:
#                 zipf.write(os.path.join(root, file), os.path.relpath(os.path.join(root, file), output_base_dir))
    
#     return zip_filename 


def generate_subdivision_files_logic(district_code, taluk_code, village_code):

    # ---------------- NORMALIZE INPUT ----------------
    dist_in = (str(district_code).lstrip('0') or '0')
    taluk_in = (str(taluk_code).lstrip('0') or '0')
    village_in = (str(village_code).lstrip('0') or '0')

    village_name = fetch_village_name(dist_in, taluk_in, village_in)
    district_name = fetch_district_name(dist_in)
    taluk_name = fetch_taluk_name(dist_in, taluk_in)

    if not village_name:
        raise ValueError("Village name not found")

    df = fetch_subdivision_regions(dist_in, taluk_in, village_in)
    if df.empty:
        raise ValueError("No survey records found in survey_region")

    folder_name = f"{district_name}_{taluk_name}_{village_name}_subdivision"

    transformer = Transformer.from_crs("EPSG:4326", "EPSG:32643", always_xy=True)

    # ==========================================================
    #                    DXF IN MEMORY
    # ==========================================================

    doc = ezdxf.new(dxfversion="R2010")
    msp = doc.modelspace()

    APP_ID = "SUBDIVISION_INFO"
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
    w.field("SUB_DIV_NO", "C", size=20)

    all_coords = []
    added_lines = set()

    # ==========================================================
    #                    PROCESS GEOMETRY
    # ==========================================================
    for idx, row in df.iterrows():
        try:
            geojson = row["geojson_geom"]

            if isinstance(geojson, str):
                geojson = ast.literal_eval(geojson)

            gtype = geojson.get("type")
            all_rings = []

            if gtype == "Polygon":
                all_rings.append(geojson["coordinates"][0])
            elif gtype == "MultiPolygon":
                for polygon in geojson["coordinates"]:
                    all_rings.append(polygon[0])
            else:
                continue

            for coords_ll in all_rings:
                coords = []

                for lon, lat in coords_ll:
                    x, y = transformer.transform(lon, lat)
                    coords.append((x, y))
                    all_coords.append((x, y))

                # -------- DXF Lines --------
                for i in range(len(coords)):
                    x1, y1 = coords[i]
                    x2, y2 = coords[(i + 1) % len(coords)]
                    
                    p1 = (round(x1, 3), round(y1, 3))
                    p2 = (round(x2, 3), round(y2, 3))
                    line_key = tuple(sorted([p1, p2]))
                    
                    if line_key not in added_lines:
                        line = msp.add_line(
                            (x1, y1),
                            (x2, y2),
                            dxfattribs={"color": 7, "layer": LAYER_NAME}
                        )
                        line.set_xdata(APP_ID, xdata_content)
                        added_lines.add(line_key)

                # -------- Centroid --------
                cx, cy = None, None
                c_json_raw = row.get("centroid_json")
                if pd.notna(c_json_raw) and c_json_raw:
                    try:
                        import json
                        if isinstance(c_json_raw, str):
                            c_json = json.loads(c_json_raw)
                        else:
                            c_json = c_json_raw
                        if isinstance(c_json, dict) and "latitude" in c_json and "longitude" in c_json:
                            c_lon = float(c_json["longitude"])
                            c_lat = float(c_json["latitude"])
                            cx, cy = transformer.transform(c_lon, c_lat)
                    except Exception as e:
                        print(f"Centroid parse error: {e}")

                if cx is None:
                    # Fallback
                    cx = sum(c[0] for c in coords) / len(coords)
                    cy = sum(c[1] for c in coords) / len(coords)

                survey_no = str(row["survey_number"])
                sub_div_no = row["sub_division_number"]

                is_valid_subdiv = False
                if pd.notna(sub_div_no):
                    s_str = str(sub_div_no).strip()
                    if s_str and s_str.lower() != 'nan':
                        is_valid_subdiv = True
                        sub_div_no = s_str

                if is_valid_subdiv:
                    text_label = f"{survey_no}/{sub_div_no}"
                else:
                    text_label = survey_no

                text = msp.add_text(
                    text_label,
                    dxfattribs={"height": 2.5, "color": 7, "layer": LAYER_NAME}
                )
                text.dxf.insert = (cx, cy)
                text.set_xdata(APP_ID, xdata_content)

                # -------- SHAPEFILE --------
                w.poly([coords])
                w.record(
                    DIST_NAME=district_name,
                    TALUK_NAME=taluk_name,
                    VLG_NAME=village_name,
                    SURVEY_NO=survey_no,
                    SUB_DIV_NO=sub_div_no if is_valid_subdiv else ""
                )

        except Exception as e:
            print(f"Error row {idx}: {e}")

    # ==========================================================
    #                    METADATA TEXT
    # ==========================================================
    if all_coords:
        min_x = min(c[0] for c in all_coords)
        max_y = max(c[1] for c in all_coords)

        metadata_text = (
            f"District : {district_code} - {district_name}\n"
            f"Taluk    : {taluk_code} - {taluk_name}\n"
            f"Village  : {village_code} - {village_name}"
        )

        mtext = msp.add_mtext(metadata_text, dxfattribs={"layer": LAYER_NAME})
        mtext.dxf.char_height = 5
        mtext.dxf.insert = (min_x, max_y + 20)
        mtext.dxf.width = 100
        mtext.set_xdata(APP_ID, xdata_content)

    string_stream = io.StringIO()
    doc.write(string_stream)
    dxf_bytes = string_stream.getvalue().encode("utf-8")

    

    # Close shapefile writer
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