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
district_code = "24"
taluk_code    = "11"
village_code  = "36"

# REMOVE LEADING ZEROS (normalize for matching)
dist_in = str(int(district_code))
taluk_in = str(int(taluk_code))
village_in = str(int(village_code))

# ============================================================
# 2A. SURVEY FILTER (ONLY THESE SURVEYS WILL BE DRAWN)
# ============================================================
SURVEY_FILTER_LIST = [
    "32"
]

# Normalize (strip + string)
SURVEY_FILTER_SET = set(str(s).strip() for s in SURVEY_FILTER_LIST)


# ============================================================
# 3. COORDINATE TRANSFORMER (WGS84 -> UTM zone 44N)
# ============================================================
transformer = Transformer.from_crs("EPSG:4326", "EPSG:32644", always_xy=True)

# ============================================================
# 4. FETCH NAMES (DISTRICT, TALUK, VILLAGE)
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


def fetch_district_name():
    conn = psycopg2.connect(
        host=DB_HOST, dbname=DB_NAME,
        user=DB_USER, password=DB_PASS, port=DB_PORT
    )
    cur = conn.cursor()

    query = """
        SELECT district_name
        FROM district
        WHERE ltrim(district_code, '0') = %s;
    """
    cur.execute(query, (dist_in,))
    result = cur.fetchone()
    cur.close()
    conn.close()
    return result[0] if result else None


def fetch_taluk_name():
    conn = psycopg2.connect(
        host=DB_HOST, dbname=DB_NAME,
        user=DB_USER, password=DB_PASS, port=DB_PORT
    )
    cur = conn.cursor()

    query = """
        SELECT taluk_name
        FROM taluk
        WHERE ltrim(district_code, '0') = %s
          AND ltrim(taluk_code, '0') = %s;
    """
    cur.execute(query, (dist_in, taluk_in))
    result = cur.fetchone()
    cur.close()
    conn.close()
    return result[0] if result else None

# ============================================================
# 5. FETCH SURVEY REGION DATA (survey_region table)
# ============================================================
def fetch_survey_regions():
    conn = psycopg2.connect(
        host=DB_HOST, dbname=DB_NAME,
        user=DB_USER, password=DB_PASS, port=DB_PORT
    )
    cur = conn.cursor()

    query = """
        SELECT 
            survey_code,
            geom::json
        FROM survey_region
        WHERE ltrim(district_code, '0') = %s
          AND ltrim(taluk_code, '0') = %s
          AND ltrim(village_code, '0') = %s;
    """

    cur.execute(query, (dist_in, taluk_in, village_in))
    rows = cur.fetchall()
    cur.close()
    conn.close()

    return pd.DataFrame(rows, columns=["survey_number", "geojson_geom"])

# ============================================================
# EXECUTE FETCH
# ============================================================
village_name = fetch_village_name()
district_name = fetch_district_name()
taluk_name = fetch_taluk_name()

if not village_name:
    print("❌ Village name not found!")
    exit()

df = fetch_survey_regions()
if df.empty:
    print("❌ No survey records found!")
    exit()

print(f"📌 Village Name : {village_name}")
print(f"📌 Total Rows fetched : {len(df)}")
if district_name:
    print(f"📌 District Name : {district_name}")
if taluk_name:
    print(f"📌 Taluk Name    : {taluk_name}")

# ============================================================
# 6. OUTPUT FOLDER (village_name_village_code)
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

# ==============================
# ADD VERDANA FONT STYLE
# ==============================
if "VERDANA" not in doc.styles:
    doc.styles.new("VERDANA", dxfattribs={"font": "verdana.ttf"})

msp = doc.modelspace()


LAYER_NAME = "BOUNDARY"
if LAYER_NAME not in doc.layers:
    doc.layers.new(name=LAYER_NAME, dxfattribs={"color": 7})  # white

# --- Box + Header Config ---
BOX_LAYER = "DRAWING_BOX"
BOX_MARGIN = 500           # margin around extents
HEADER_NAME_HEIGHT = 70    # big text height for header lines


# Additional spacing multipliers
HEADER_LINE_GAP = HEADER_NAME_HEIGHT * 3.0
HEADER_BAND_HEIGHT = HEADER_NAME_HEIGHT * 6.0
# ----------------------------

# ============================================================
# 8. CREATE SHAPEFILE
# ============================================================
w = shapefile.Writer(shp_filename)
w.autoBalance = 1
w.field("SURVEY_NO", "C")

# ============================================================
# 9. GROUP GEOMETRIES BY SURVEY_NUMBER
# ============================================================
survey_groups = {}

for idx, row in df.iterrows():
    try:
        # survey_no = str(row["survey_number"]).strip()
        survey_no = str(row["survey_number"]).strip()

        # ---- FILTER CHECK ----
        if survey_no not in SURVEY_FILTER_SET:
            continue

        geojson = row["geojson_geom"]

        if isinstance(geojson, str):
            geojson = ast.literal_eval(geojson)

        shp_geom = shape(geojson)
        survey_groups.setdefault(survey_no, []).append(shp_geom)

    except Exception as e:
        print(f"❌ Error grouping row {idx+1}: {e}")

print("🔄 Grouping done. Starting union process...")

# ============================================================
# 10. UNION EACH SURVEY AND DRAW ONLY MERGED POLYGON
#     Also track global extents for box + header
# ============================================================
global_min_x = float("inf")
global_max_x = float("-inf")
global_min_y = float("inf")
global_max_y = float("-inf")

for survey_no, geom_list in survey_groups.items():
    try:
        merged_geom = unary_union(geom_list)

        polygons = []
        if isinstance(merged_geom, Polygon):
            polygons = [merged_geom]
        elif isinstance(merged_geom, MultiPolygon):
            polygons = list(merged_geom.geoms)
        else:
            print(f"⚠️ Survey {survey_no} produced unsupported geometry type: {type(merged_geom)}")
            continue

        for poly in polygons:
            coords_ll = list(poly.exterior.coords)  # (lon, lat)

            # ==== Convert to UTM ====
            coords = []
            for lon, lat in coords_ll:
                x, y = transformer.transform(lon, lat)
                coords.append((x, y))

                # update global extent
                if x < global_min_x:
                    global_min_x = x
                if x > global_max_x:
                    global_max_x = x
                if y < global_min_y:
                    global_min_y = y
                if y > global_max_y:
                    global_max_y = y

            # ==== Draw Boundary (white lines) ====
            for i in range(len(coords)):
                x1, y1 = coords[i]
                x2, y2 = coords[(i + 1) % len(coords)]
                msp.add_line(
                    (x1, y1), (x2, y2),
                    dxfattribs={"color": 7, "layer": LAYER_NAME}
                )

            # ==== Centroid (UTM) ====
            cx = sum([c[0] for c in coords]) / len(coords)
            cy = sum([c[1] for c in coords]) / len(coords)

            # ==== Draw SURVEY NUMBER (label) ====
            text = msp.add_text(
                survey_no,
                dxfattribs={"height": 3, "color": 7, "layer": LAYER_NAME}
            )
            text.dxf.insert = (cx, cy)

            # ==== Write to Shapefile (UTM coords) ====
            w.poly([coords])
            w.record(survey_no)

        print(f"✅ Drawn merged boundary for Survey {survey_no}")

    except Exception as e:
        print(f"❌ Error processing survey {survey_no}: {e}")

# # ============================================================
# # 11. ADD OUTER BOX + HEADER LIKE SAMPLE IMAGE
# # ============================================================
# if (
#     global_min_x < float("inf")
#     and global_max_x > float("-inf")
#     and global_min_y < float("inf")
#     and global_max_y > float("-inf")
# ):
#     # ensure box layer exists
#     if BOX_LAYER not in doc.layers:
#         doc.layers.new(name=BOX_LAYER, dxfattribs={"color": 7})

#     min_x = global_min_x - BOX_MARGIN
#     max_x = global_max_x + BOX_MARGIN
#     min_y = global_min_y - BOX_MARGIN
#     max_y = global_max_y + BOX_MARGIN

#     # ---- Outer rectangle ----
#     box_pts = [
#         (min_x, min_y),
#         (max_x, min_y),
#         (max_x, max_y),
#         (min_x, max_y),
#     ]
#     box = msp.add_lwpolyline(
#         box_pts,
#         dxfattribs={"layer": BOX_LAYER, "color": 7}
#     )
#     box.close(True)

#     # ---- Header band (top strip) ----
#     # Choose band height sufficient for 2 lines of big text
#     header_band_height = HEADER_BAND_HEIGHT
#     header_bottom_y = max_y - header_band_height    

#     # Horizontal line separating header from drawing area
#     msp.add_line(
#         (min_x, header_bottom_y),
#         (max_x, header_bottom_y),
#         dxfattribs={"layer": BOX_LAYER, "color": 7}
#     )

#     # ---- Positions for header text (two columns) ----
#     left_x  = min_x + BOX_MARGIN      # left column start
#     right_x = (min_x + max_x) / 2.0 + BOX_MARGIN * 0.3  # right column start

#     # First row Y, second row Y
#     row1_y = max_y - HEADER_NAME_HEIGHT * 2.0
#     row2_y = row1_y - HEADER_LINE_GAP

#     # Left column: District, Taluk
#     if district_name:
#         t_dist = msp.add_text(
#             f"District  :  {district_name}",
#             dxfattribs={
#                 "height": HEADER_NAME_HEIGHT,
#                 "color": 7,
#                 "layer": BOX_LAYER,
#                 "style": "VERDANA",
#             },
#         )
#         t_dist.dxf.insert = (left_x, row1_y)

#     if taluk_name:
#         t_taluk = msp.add_text(
#             f"Taluk     :  {taluk_name}",
#             dxfattribs={
#                 "height": HEADER_NAME_HEIGHT,
#                 "color": 7,
#                 "layer": BOX_LAYER,
#                 "style": "VERDANA",
#             },
#         )
#         t_taluk.dxf.insert = (left_x, row2_y)

#     # Right column: Village Name, Village No
#     t_vname = msp.add_text(
#         f"Village Name  :  {village_name}",
#         dxfattribs={
#             "height": HEADER_NAME_HEIGHT,
#             "color": 7,
#             "layer": BOX_LAYER,
#             "style": "VERDANA",
#         },
#     )
#     t_vname.dxf.insert = (right_x, row1_y)

#     t_vno = msp.add_text(
#         f"Village No    :  {village_code}",
#         dxfattribs={
#             "height": HEADER_NAME_HEIGHT,
#             "color": 7,
#             "layer": BOX_LAYER,
#             "style": "VERDANA",
#         },
#     )
#     t_vno.dxf.insert = (right_x, row2_y)

# ============================================================
# 12. SAVE OUTPUT
# ============================================================
doc.saveas(dxf_filename)
w.close()

print("\n🎉 DXF + SHAPEFILE GENERATED SUCCESSFULLY!")
print(f"📁 DXF: {dxf_filename}")
print(f"📁 SHP: {shp_filename}")
print("\n👉 In AutoCAD: Z → Enter → E → Enter (Zoom Extents)")
