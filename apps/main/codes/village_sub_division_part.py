import psycopg2
import pandas as pd
import ast
import ezdxf
import shapefile  # pyshp
from pyproj import Transformer
import os
from shapely.geometry import shape

# ============================================================
# 1. POSTGRES CONFIG
# ============================================================
DB_HOST = "localhost"
DB_NAME = "step2_db"
DB_USER = "postgres"
DB_PASS = "ccsai"
DB_PORT = "5432"

# ============================================================
# 2. INPUT (Without user input)
# ============================================================
district_code = "24"
taluk_code    = "11"
village_code  = "31"

# 2A. OPTIONAL: SURVEY NUMBER FILTER
# ----------------------------------
# Put the survey numbers you want to draw here (as strings).
# Example: ["25", "26", "27"] or ["25A", "25B"]
# If you keep this list EMPTY → all survey numbers will be drawn.
SURVEY_FILTER = ["1/1", "1/2"]   # <<==== EDIT HERE
# SURVEY_FILTER = []           # <<==== all surveys


# REMOVE LEADING ZEROS FROM INPUTS
dist_in = str(int(district_code))
taluk_in = str(int(taluk_code))
village_in = str(int(village_code))

# ============================================================
# 3. COORDINATE TRANSFORMER
# ============================================================
transformer = Transformer.from_crs("EPSG:4326", "EPSG:32644", always_xy=True)


# ============================================================
# 4. FETCH VILLAGE NAME
# ============================================================
def fetch_village_name():
    conn = psycopg2.connect(
        host=DB_HOST, dbname=DB_NAME,
        user=DB_USER, password=DB_PASS, port=DB_PORT
    )
    cur = conn.cursor()

    query = """
        SELECT village_name
        FROM village
        WHERE ltrim(district_code, '0') = %s
          AND ltrim(taluk_code, '0') = %s
          AND ltrim(village_code, '0') = %s;
    """

    cur.execute(query, (dist_in, taluk_in, village_in))
    result = cur.fetchone()

    cur.close()
    conn.close()
    return result[0] if result else None


# ============================================================
# 5. FETCH SURVEY REGION DATA (WITHOUT CENTROID COLUMNS)
# ============================================================
def fetch_survey_regions():
    conn = psycopg2.connect(
        host=DB_HOST, dbname=DB_NAME,
        user=DB_USER, password=DB_PASS, port=DB_PORT
    )
    cur = conn.cursor()

    query = """
        SELECT 
            survey_number,
            sub_division_number,
            region::json
        FROM sub_division_region
        WHERE ltrim(district_code, '0') = %s
          AND ltrim(taluk_code, '0') = %s
          AND ltrim(village_code, '0') = %s;
    """

    cur.execute(query, (dist_in, taluk_in, village_in))
    rows = cur.fetchall()
    cur.close()
    conn.close()

    columns = ["survey_number", "sub_division_number", "geojson_geom"]
    return pd.DataFrame(rows, columns=columns)


# ============================================================
# EXECUTE FETCH
# ============================================================
village_name = fetch_village_name()
if not village_name:
    print("❌ Village name not found!")
    exit()

df = fetch_survey_regions()
if df.empty:
    print("❌ No survey records found in survey_region!")
    exit()

print(f"📌 Village Name : {village_name}")
print(f"📌 Total Survey Records : {len(df)}")


# ============================================================
# APPLY SURVEY FILTER (if any)
# ============================================================
# ============================================================
# APPLY SURVEY FILTER (if any)
# ============================================================
if SURVEY_FILTER:
    print(f"📌 Applying Filters: {SURVEY_FILTER}")

    # Standardize input to strings
    _filters = set(str(x).strip() for x in SURVEY_FILTER)

    # Separate filters into two types:
    # 1. Whole Survey Numbers (e.g., "33")
    # 2. Specific Subdivisions (e.g., "33/1")
    f_surveys = {f for f in _filters if "/" not in f}
    f_subdivs = {f for f in _filters if "/" in f}

    def filter_row(row):
        s_no = str(row["survey_number"]).strip()
        
        # safely handle subdivision number (could be None or float)
        raw_sub = row["sub_division_number"]
        if pd.isna(raw_sub):
            sub_no = ""
        else:
            # removing decimal if it's like 1.0 -> "1"
            sub_no = str(raw_sub).strip()
            if sub_no.endswith(".0"):
                sub_no = sub_no[:-2]
        
        # 1. Check if the whole survey number is allowed
        if s_no in f_surveys:
            return True
        
        # 2. Check if the specific subdivision is allowed
        # constructing "Survey/Sub" format
        full_id = f"{s_no}/{sub_no}"
        if full_id in f_subdivs:
            return True
            
        return False

    # Apply the filter function
    df = df[df.apply(filter_row, axis=1)]

    # Final check
    if df.empty:
        print("❌ No records found for the given SURVEY_FILTER:", SURVEY_FILTER)
        exit()
    
    print(f"📌 Survey Records (after filter) : {len(df)}")

else:
    print("📌 No SURVEY_FILTER applied → using all survey records")


# ============================================================
# 6. OUTPUT FOLDER
# ============================================================
folder_name = f"{village_name}_{village_code}_sub_division"
output_folder = f"./{folder_name}"
os.makedirs(output_folder, exist_ok=True)

dxf_filename = os.path.join(output_folder, f"{folder_name}_FMB_sub_division.dxf")
shp_filename = os.path.join(output_folder, f"{folder_name}_FMB_sub_division.shp")


# ============================================================
# 7. CREATE DXF
# ============================================================
doc = ezdxf.new(dxfversion="R2010")
msp = doc.modelspace()

LAYER_NAME = "BOUNDARY"
if LAYER_NAME not in doc.layers:
    doc.layers.new(name=LAYER_NAME, dxfattribs={"color": 7})  # white


# ============================================================
# 8. CREATE SHAPEFILE
# ============================================================
w = shapefile.Writer(shp_filename)
w.autoBalance = 1
w.field("SURVEY_NO", "C")



# ## Original_code
# # ============================================================
# # 9. PROCESS POLYGONS (Draw survey + subdivision)
# # ============================================================
# for idx, row in df.iterrows():
#     try:
#         geojson = row["geojson_geom"]

#         if isinstance(geojson, str):
#             geojson = ast.literal_eval(geojson)

#         # Skip non-polygons
#         if geojson["type"] != "Polygon":
#             continue

#         coords_ll = geojson["coordinates"][0]  # lon/lat list

#         # -------- Convert each point to UTM ----------
#         coords = []
#         for lon, lat in coords_ll:
#             x, y = transformer.transform(lon, lat)
#             coords.append((x, y))

#         # -------- Draw Polygon Boundary (white lines) ----------
#         for i in range(len(coords)):
#             x1, y1 = coords[i]
#             x2, y2 = coords[(i + 1) % len(coords)]
#             msp.add_line(
#                 (x1, y1), (x2, y2),
#                 dxfattribs={"color": 7, "layer": LAYER_NAME}
#             )

#         # -------- Compute centroid manually ----------
#         cx = sum([c[0] for c in coords]) / len(coords)
#         cy = sum([c[1] for c in coords]) / len(coords)

#         # -------- Build text label survey/sub ----------
#         survey_no = str(row["survey_number"])
#         sub_div_no = row["sub_division_number"]

#         if sub_div_no and str(sub_div_no).strip() != "":
#             text_label = f"{survey_no}/{sub_div_no}"
#         else:
#             text_label = survey_no

#         # -------- Draw text on centroid ----------
#         msp.add_text(
#             text_label,
#             dxfattribs={"height": 2.5, "color": 7, "layer": LAYER_NAME}
#         ).dxf.insert = (cx, cy)

#         # -------- Shapefile record ----------
#         w.poly([coords])
#         w.record(text_label)

#         print(f"✅ Drawn {text_label}")

#     except Exception as e:
#         print(f"❌ Error row {idx+1}: {e}")


### Multipolygon
# ============================================================
# 9. PROCESS POLYGONS (Draw survey + subdivision)
# ============================================================
for idx, row in df.iterrows():
    try:
        geojson = row["geojson_geom"]

        if isinstance(geojson, str):
            geojson = ast.literal_eval(geojson)

        gtype = geojson["type"]

        # -------------------------------------------------------
        # UNPACK GEOMETRY (Polygon or MultiPolygon)
        # -------------------------------------------------------
        all_rings = []   # list of list of coordinates

        if gtype == "Polygon":
            # Example: { "coordinates": [ [ [lon,lat], ... ] ] }
            all_rings.append(geojson["coordinates"][0])

        elif gtype == "MultiPolygon":
            # Example: { "coordinates": [ [ [ [lon,lat], ... ] ] ] }
            for polygon in geojson["coordinates"]:
                ring = polygon[0]          # exterior ring only
                all_rings.append(ring)

        else:
            continue  # skip unknown geometry types

        # =======================================================
        # PROCESS EACH RING (Polygon segments)
        # =======================================================
        for coords_ll in all_rings:

            # -------- Convert each point to UTM ----------
            coords = []
            for lon, lat in coords_ll:
                x, y = transformer.transform(lon, lat)
                coords.append((x, y))

            # -------- Draw Polygon Boundary ----------
            for i in range(len(coords)):
                x1, y1 = coords[i]
                x2, y2 = coords[(i + 1) % len(coords)]
                msp.add_line(
                    (x1, y1), (x2, y2),
                    dxfattribs={"color": 7, "layer": LAYER_NAME}
                )

            # -------- Compute centroid manually ----------
            cx = sum([c[0] for c in coords]) / len(coords)
            cy = sum([c[1] for c in coords]) / len(coords)

            # -------- Build survey/subdivision label ----------
            survey_no = str(row["survey_number"])
            sub_div_no = row["sub_division_number"]

            if sub_div_no and str(sub_div_no).strip() != "":
                text_label = f"{survey_no}/{sub_div_no}"
            else:
                text_label = survey_no

            # -------- Draw text on centroid ----------
            msp.add_text(
                text_label,
                dxfattribs={"height": 2.5, "color": 7, "layer": LAYER_NAME}
            ).dxf.insert = (cx, cy)

            # -------- Write Shapefile ----------
            w.poly([coords])
            w.record(text_label)

        print(f"✅ Drawn {text_label}")

    except Exception as e:
        print(f"❌ Error row {idx+1}: {e}")



# ============================================================
# 10. SAVE OUTPUTS
# ============================================================
doc.saveas(dxf_filename)
w.close()

print("\n🎉 DXF + SHAPEFILE GENERATED SUCCESSFULLY!")
print(f"📁 DXF: {dxf_filename}")
print(f"📁 SHP: {shp_filename}")
print("\n👉 In AutoCAD press: Z → Enter → E → Enter (Zoom Extents)")
