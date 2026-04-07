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
district_code = "12"
taluk_code    = "4"
village_code  = "002"

# REMOVE LEADING ZEROS FROM INPUTS
dist_in = str(int(district_code))
taluk_in = str(int(taluk_code))
village_in = str(int(village_code))

# ============================================================
# 3. COORDINATE TRANSFORMER
# ============================================================
transformer = Transformer.from_crs("EPSG:4326", "EPSG:32643", always_xy=True)


# ============================================================
# 4. FETCH NAMES (District, Taluk, Village)
# ============================================================
def get_db_connection():
    return psycopg2.connect(
        host=DB_HOST, dbname=DB_NAME,
        user=DB_USER, password=DB_PASS, port=DB_PORT
    )

def fetch_district_name(dist_code):
    conn = get_db_connection()
    cur = conn.cursor()
    query = "SELECT district_name FROM district WHERE ltrim(district_code, '0') = %s;"
    cur.execute(query, (dist_code,))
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
    cur.execute(query, (dist_code, taluk_code))
    result = cur.fetchone()
    cur.close()
    conn.close()
    return result[0] if result else "Unknown"

def fetch_village_name():
    conn = get_db_connection()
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

    cur.execute(query, (dist_in, taluk_in, village_in))
    rows = cur.fetchall()
    cur.close()
    conn.close()

    columns = ["survey_number", "sub_division_number", "geojson_geom", "centroid_json"]
    return pd.DataFrame(rows, columns=columns)


# ============================================================
# EXECUTE FETCH
# ============================================================
village_name = fetch_village_name()
district_name = fetch_district_name(dist_in)
taluk_name = fetch_taluk_name(dist_in, taluk_in)

if not village_name:
    print("❌ Village name not found!")
    exit()

df = fetch_survey_regions()
if df.empty:
    print("❌ No survey records found in survey_region!")
    exit()

print(f"📌 District : {district_name} ({dist_in})")
print(f"📌 Taluk    : {taluk_name} ({taluk_in})")
print(f"📌 Village  : {village_name} ({village_in})")
print(f"📌 Total Survey Records : {len(df)}")


# ============================================================
# 6. OUTPUT FOLDER
# ============================================================
folder_name = f"{village_name}_{village_code}"
output_folder = f"./{folder_name}"
os.makedirs(output_folder, exist_ok=True)

dxf_filename = os.path.join(output_folder, f"{folder_name}_FMB.dxf")
shp_filename = os.path.join(output_folder, f"{folder_name}_FMB.shp")


# ============================================================
# 7. CREATE DXF
# ============================================================
doc = ezdxf.new(dxfversion="R2010")
msp = doc.modelspace()

# REGISTER APPID FOR XDATA
APP_ID = "SURVEY_INFO"
if APP_ID not in doc.appids:
    doc.appids.new(APP_ID)

LAYER_NAME = "BOUNDARY"
if LAYER_NAME not in doc.layers:
    doc.layers.new(name=LAYER_NAME, dxfattribs={"color": 7})  # white

# PREPARE XDATA CONTENT
xdata_content = [
    (1001, APP_ID),
    (1000, f"District Code: {district_code}"),
    (1000, f"District Name: {district_name}"),
    (1000, f"Taluk Code: {taluk_code}"),
    (1000, f"Taluk Name: {taluk_name}"),
    (1000, f"Village Code: {village_code}"),
    (1000, f"Village Name: {village_name}")
]

# ============================================================
# 8. CREATE SHAPEFILE
# ============================================================
w = shapefile.Writer(shp_filename)
w.autoBalance = 1
w.field("SURVEY_NO", "C")


# ============================================================
# 9. PROCESS POLYGONS (Draw survey + subdivision)
# ============================================================
all_coords = []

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
                all_coords.append((x, y))

            # -------- Draw Polygon Boundary ----------
            for i in range(len(coords)):
                x1, y1 = coords[i]
                x2, y2 = coords[(i + 1) % len(coords)]
                line = msp.add_line(
                    (x1, y1), (x2, y2),
                    dxfattribs={"color": 7, "layer": LAYER_NAME}
                )
                # Attach XDATA
                line.set_xdata(APP_ID, xdata_content)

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
            text = msp.add_text(
                text_label,
                dxfattribs={"height": 2.5, "color": 7, "layer": LAYER_NAME}
            )
            text.dxf.insert = (cx, cy)
            # Attach XDATA
            text.set_xdata(APP_ID, xdata_content)

            # -------- Write Shapefile ----------
            w.poly([coords])
            w.record(text_label)

        print(f"✅ Drawn {text_label}")

    except Exception as e:
        print(f"❌ Error row {idx+1}: {e}")


# ============================================================
# 10. ADD METADATA BLOCK
# ============================================================
if all_coords:
    # Find bounding box of entire drawing
    min_x = min(c[0] for c in all_coords)
    max_y = max(c[1] for c in all_coords)
    
    # Position metadata slightly above top-left
    meta_x = min_x
    meta_y = max_y + 20 # 20 meters above
    
    metadata_text = (
        f"District : {district_code} - {district_name}\n"
        f"Taluk    : {taluk_code} - {taluk_name}\n"
        f"Village  : {village_code} - {village_name}"
    )
    
    # Add MTEXT
    mtext = msp.add_mtext(metadata_text, dxfattribs={"layer": LAYER_NAME})
    mtext.dxf.char_height = 5
    mtext.dxf.insert = (meta_x, meta_y)
    mtext.dxf.width = 100 # Adjust width as needed
    # Attach XDATA to MText as well
    mtext.set_xdata(APP_ID, xdata_content)
    
    print("✅ Metadata added to DXF")


# ============================================================
# 11. SAVE OUTPUTS
# ============================================================
doc.saveas(dxf_filename)
w.close()

print("\n🎉 DXF + SHAPEFILE GENERATED SUCCESSFULLY!")
print(f"📁 DXF: {dxf_filename}")
print(f"📁 SHP: {shp_filename}")
print("\n👉 In AutoCAD press: Z → Enter → E → Enter (Zoom Extents)")
