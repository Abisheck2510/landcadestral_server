import psycopg2
import pandas as pd
import ast
import ezdxf
import shapefile
from pyproj import Transformer
import os
from shapely.geometry import shape, Polygon, MultiPolygon
from shapely.ops import unary_union

# ============================================================
# 1. POSTGRES CONFIG
# ============================================================
DB_HOST = "localhost"
DB_NAME = "step2_db"
DB_USER = "postgres"
DB_PASS = "ccsai"
DB_PORT = "5432"

# ============================================================
# 2. INPUT (Without user input) - edit these values as needed
# ============================================================
district_code = "12"
taluk_code    = "4"
village_code  = "002"

# REMOVE LEADING ZEROS (normalize for matching)
dist_in = str(int(district_code))
taluk_in = str(int(taluk_code))
village_in = str(int(village_code))

# ============================================================
# 3. COORDINATE TRANSFORMER (WGS84 -> UTM zone 44N)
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
    # Assuming taluk table needs both district and taluk codes to be unique/correct
    # Adjust if schema differs (e.g. only taluk_code if global)
    # Based on standard usage: district_code + taluk_code usually PK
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
# 5. FETCH SURVEY REGION DATA (survey_region table)
#    Note: survey_region has no subdivision column
# ============================================================
def fetch_survey_regions():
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

    cur.execute(query, (dist_in, taluk_in, village_in))
    rows = cur.fetchall()
    cur.close()
    conn.close()

    return pd.DataFrame(rows, columns=["survey_number", "geojson_geom", "centroid_lat", "centroid_lng"])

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
    print("❌ No survey records found!")
    exit()

print(f"📌 District : {district_name} ({dist_in})")
print(f"📌 Taluk    : {taluk_name} ({taluk_in})")
print(f"📌 Village  : {village_name} ({village_in})")
print(f"📌 Total Rows fetched : {len(df)}")

# ============================================================
# 6. OUTPUT FOLDER (village_name_village_code)
# ============================================================
folder_name = f"{village_name}_{village_code}_survey"
output_folder = f"./{folder_name}"
os.makedirs(output_folder, exist_ok=True)

dxf_filename = os.path.join(output_folder, f"{folder_name}_FMB.dxf")
shp_filename = os.path.join(output_folder, f"{folder_name}_FMB.shp")

# ============================================================
# 7. CREATE DXF
# ============================================================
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
# Format: (Code, Value)
# 1001 = AppID Registry Name (Start of XDATA)
# 1000 = String value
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
# 9. GROUP GEOMETRIES BY SURVEY_NUMBER (just in case of multipart)
# ============================================================
survey_groups = {}
survey_centroids = {}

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
        # Note: In case of multi-part polygons for same survey_no, we just take one valid centroid from DB
        if survey_no not in survey_centroids:
            c_lat = row["centroid_lat"]
            c_lng = row["centroid_lng"]
            if c_lat and c_lng:
                survey_centroids[survey_no] = (c_lat, c_lng)

    except Exception as e:
        print(f"❌ Error grouping row {idx+1}: {e}")

print("🔄 Grouping done. Starting union process...")

# ============================================================
# 10. UNION EACH SURVEY AND DRAW ONLY MERGED POLYGON
# ============================================================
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
            print(f"⚠️ Survey {survey_no} produced unsupported geometry type: {type(merged_geom)}")
            continue

        for poly in polygons:
            coords_ll = list(poly.exterior.coords)  # list of (lon, lat) or (x,y) in geojson (lon,lat)

            # ==== Convert to UTM ====
            coords = []
            for lon, lat in coords_ll:
                x, y = transformer.transform(lon, lat)
                coords.append((x, y))
                all_coords.append((x, y))

            # ==== Draw Boundary (white lines) ====
            for i in range(len(coords)):
                x1, y1 = coords[i]
                x2, y2 = coords[(i + 1) % len(coords)]
                line = msp.add_line(
                    (x1, y1), (x2, y2),
                    dxfattribs={"color": 7, "layer": LAYER_NAME}
                )
                # Attach XDATA
                line.set_xdata(APP_ID, xdata_content)

            # ==== Centroid (DB first, then Manual) ====
            cx, cy = None, None
            
            # Try DB Centroid
            if survey_no in survey_centroids:
                c_lat, c_lng = survey_centroids[survey_no]
                # Transform Lat/Lng to UTM
                cx, cy = transformer.transform(c_lng, c_lat)
            
            # Fallback to Manual Centroid if DB failed
            if cx is None:
                cx = sum([c[0] for c in coords]) / len(coords)
                cy = sum([c[1] for c in coords]) / len(coords)

            # ==== Draw SURVEY NUMBER (label) ====
            text = msp.add_text(
                survey_no,
                dxfattribs={"height": 3, "color": 7, "layer": LAYER_NAME}
            )
            text.dxf.insert = (cx, cy)
            # Attach XDATA
            text.set_xdata(APP_ID, xdata_content)

            # ==== Write to Shapefile (UTM coords) ====
            w.poly([coords])
            w.record(survey_no)

        print(f"✅ Drawn merged boundary for Survey {survey_no}")

    except Exception as e:
        print(f"❌ Error processing survey {survey_no}: {e}")

# ============================================================
# 11. ADD METADATA BLOCK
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
# 12. SAVE OUTPUT
# ============================================================
doc.saveas(dxf_filename)
w.close()

print("\n🎉 DXF + SHAPEFILE GENERATED SUCCESSFULLY!")
print(f"📁 DXF: {dxf_filename}")
print(f"📁 SHP: {shp_filename}")
print("\n👉 In AutoCAD: Z → Enter → E → Enter (Zoom Extents)")
