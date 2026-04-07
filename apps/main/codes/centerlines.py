"""
centerlines_full_updated.py
---------------------------
FULL UPDATED CODE (NO CLI ARGUMENTS) ✅

You asked:
1) Centerline in RED color, DEFAULT lineweight (no const_width)
2) Offset centerline 30 m on BOTH SIDES (left/right) and draw in DXF
3) Table: centerline lies in which Survey/Subdivision WITH length inside each (m)
4) Table: Total area of each Survey/Subdivision AND affected area where centerline corridor lies
   - Corridor = 30 m buffer each side (60 m width)
5) Tables should be drawn BELOW drawing in DXF
6) Same tables saved to Excel

Assumptions:
- CSV centerline coords are already UTM (meters): columns xcoord, ycoord
- FMB polygons are formed by LINE entities in layer "BOUNDARY"
- Labels exist as TEXT inside each polygon (Survey/Subdivision numbers)

Install:
  pip install ezdxf shapely pandas numpy openpyxl

Run:
  python centerlines_full_updated.py
"""

# ============================================================
# IMPORTS
# ============================================================
import os
import re
import numpy as np
import pandas as pd
import ezdxf
from ezdxf.addons import Importer
from ezdxf import bbox
from shapely.geometry import LineString, Point
from shapely.ops import unary_union, polygonize
from shapely.strtree import STRtree

# ============================================================
# HARD-CODED PATHS (EDIT IF NEEDED)
# ============================================================
SURVEY_DXF_PATH = r"E:\fmb_drawing\h_codes\survey_sub_codes\Odanthurai_002_survey\Odanthurai_002_survey_FMB.dxf"
SUBDIV_DXF_PATH = r"E:\fmb_drawing\h_codes\survey_sub_codes\Odanthurai_002\Odanthurai_002_FMB.dxf"
CENTERLINE_CSV_PATH = r"E:\fmb_drawing\h_codes\centerline\ROW_C.csv"

# Extract Village Name & Code from filename
# Expecting format: "Name_Code_..." e.g. "Odanthurai_002_FMB_survey.dxf"
filename = os.path.basename(SURVEY_DXF_PATH)
parts = filename.split("_")
if len(parts) >= 2:
    village_name = parts[0]
    village_code = parts[1]
else:
    village_name = "Unknown"
    village_code = "000"

OUTPUT_DXF_PATH = rf"E:\fmb_drawing\h_codes\survey_sub_codes\Area\{village_name}_{village_code}_combined_fmb_centerline.dxf"
OUTPUT_EXCEL_PATH = rf"E:\fmb_drawing\h_codes\survey_sub_codes\Area\{village_name}_{village_code}_tables.xlsx"

BOUNDARY_LAYER_NAME = "BOUNDARY"

# Centerline corridor/offset settings
OFFSET_DIST = 6.0  # meters each side

# Table drawing settings
TABLE_TEXT_HEIGHT = 3.0
ROW_H = 8.0
TABLE_MARGIN_BELOW = 25.0  # gap below drawing
TABLE_GAP = 18.0           # gap between two tables

# ============================================================
# UTILS
# ============================================================
def ensure_layer(doc, name, color=None):
    if name in doc.layers:
        if color is not None:
            doc.layers.get(name).dxf.color = color
        return
    attribs = {}
    if color is not None:
        attribs["color"] = color
    doc.layers.new(name, dxfattribs=attribs)


def clean_text(txt: str) -> str:
    if not txt:
        return ""
    t = txt.strip()
    # remove DXF formatting remnants
    t = re.sub(r"\\[A-Za-z]+;?", " ", t)
    t = re.sub(r"[{}]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def extract_label_like_number(txt: str) -> str:
    """
    Try to extract survey/subdivision style labels.
    """
    t = clean_text(txt)
    if not t:
        return ""
    # Match 123/2, 123/2A, 123/2A1, 46/14A2 etc.
    m = re.search(r"\b(\d+\s*/\s*[A-Za-z0-9]+)\b", t)
    if m:
        return m.group(1).replace(" ", "")
    # Match 123, 123A, etc.
    m = re.search(r"\b(\d+[A-Za-z0-9]*)\b", t)
    if m:
        return m.group(1).replace(" ", "")
    return t


def read_centerline_csv(csv_path: str) -> np.ndarray:
    df = pd.read_csv(csv_path)
    if "xcoord" not in df.columns or "ycoord" not in df.columns:
        raise ValueError(f"CSV must contain xcoord,ycoord. Found columns: {list(df.columns)}")
    df = df.drop_duplicates(subset=["xcoord", "ycoord"]).dropna(subset=["xcoord", "ycoord"]).reset_index(drop=True)
    pts = df[["xcoord", "ycoord"]].astype(float).values
    if len(pts) < 2:
        raise ValueError("Centerline CSV has less than 2 valid points.")
    return pts








def polygonize_boundary_lines(doc, layer, snap=0.05):
    """Polygonize LINE boundaries from given layer."""
    segs = []
    for e in doc.modelspace():
        if e.dxftype() == "LINE" and getattr(e.dxf, "layer", "") == layer:
            segs.append(LineString([(float(e.dxf.start.x), float(e.dxf.start.y)),
                                    (float(e.dxf.end.x), float(e.dxf.end.y))]))
    if not segs:
        return []

    # snap endpoints a little to close gaps
    if snap and snap > 0:
        snapped = []
        for s in segs:
            coords = [(round(x/snap)*snap, round(y/snap)*snap) for x, y in s.coords]
            snapped.append(LineString(coords))
        segs = snapped

    merged = unary_union(segs)
    polys = list(polygonize(merged))
    polys = [p for p in polys if p.area > 1.0]  # filter tiny artifacts
    return polys


def collect_text_points(doc):
    items = []
    for e in doc.modelspace():
        if e.dxftype() == "TEXT":
            x, y = float(e.dxf.insert.x), float(e.dxf.insert.y)
            t = extract_label_like_number(getattr(e.dxf, "text", ""))
            if t:
                items.append((Point(x, y), t))
    return items


def label_polygons(polys, text_items):
    """
    Assign labels to polygons.
    1. Strict containment (Text inside Poly).
    2. Fuzzy matching (Nearest orphaned text to empty Poly within 2.5m).
    """
    if not polys:
        return []
    
    # Initialize assignments
    # Use array of strings. If multiple strict texts, pick longest.
    poly_idx_to_label = ["" for _ in polys]
    has_strict_label = [False] * len(polys)
    
    # Set of text indices that have been used (strictly)
    used_text_indices = set()
    
    # -------------------------------------------------------
    # PASS 1: STRICT CONTAINMENT (Optimized with STRtree)
    # -------------------------------------------------------
    # Build tree for existing polygons
    try:
        tree = STRtree(polys)
    except Exception:
        # Fallback if tree fails (empty etc), though checked above
        tree = None
        
    if tree and text_items:
        for ti, (pt, txt) in enumerate(text_items):
            # Query candidates
            candidate_idxs = tree_query_indices(tree, pt, polys)
            for p_idx in candidate_idxs:
                poly = polys[p_idx]
                if poly.contains(pt):
                    # Found strict container
                    current = poly_idx_to_label[p_idx]
                    # If multiple texts inside, prefer longer (e.g. "123/1A" over "123"?)
                    if not current or len(txt) > len(current):
                        poly_idx_to_label[p_idx] = txt
                    
                    has_strict_label[p_idx] = True
                    used_text_indices.add(ti)
                    # Point can technically be in only one non-overlapping poly
                    # Break to save check time? Yes.
                    break
    else:
        # No tree or no text? Fallback slow loop or nothing
        pass

    # -------------------------------------------------------
    # PASS 1.5: BOUNDARY INTERSECTION (On the line)
    # -------------------------------------------------------
    # Points exactly on the line return False for contains() but True for intersects().
    # We prioritize these before fuzzy matching.
    
    orphans_boundary = []
    for ti in range(len(text_items)):
        if ti not in used_text_indices:
            orphans_boundary.append(ti)

    if orphans_boundary and tree:
        for ti in orphans_boundary:
            pt, txt = text_items[ti]
            # Find all polys touching this point
            candidate_idxs = tree_query_indices(tree, pt, polys)
            
            matches = []
            for p_idx in candidate_idxs:
                poly = polys[p_idx]
                if poly.distance(pt) < 1e-3: # Effectively touching
                    # If this poly is empty OR we can overwrite? Prefer empty.
                    matches.append(p_idx)
            
            if matches:
                # If matches multiple, pick best.
                # Heuristic: 1) Prefer Empty Poly. 2) Closest Centroid.
                best_p_idx = -1
                best_metric = float("inf")
                
                for p_idx in matches:
                    is_empty = (not poly_idx_to_label[p_idx])
                    cent_dist = polys[p_idx].centroid.distance(pt)
                    
                    # Metric: Lower is better. 
                    # If empty, base score 0. If full, base score 1000.
                    # Then add cent_dist.
                    score = (0 if is_empty else 1000) + cent_dist
                    
                    if score < best_metric:
                        best_metric = score
                        best_p_idx = p_idx
                
                if best_p_idx != -1:
                    # Assign if empty or overwrite logic (current logic: assign if empty)
                    if not poly_idx_to_label[best_p_idx]:
                        poly_idx_to_label[best_p_idx] = txt
                        used_text_indices.add(ti)
                    # Note: if best poly was full, we skip.
                    # (Pass 2 might catch it? No, if on line, Pass 2 will treat dist=0)
                    
    # -------------------------------------------------------
    # PASS 2: FUZZY MATCHING (Distance < 2.5m)
    # -------------------------------------------------------
    # Collect remaining orphans
    orphans = [] 
    for ti, (pt, txt) in enumerate(text_items):
        if ti not in used_text_indices:
            orphans.append((ti, pt, txt))
            
    # Collect empty polygons
    empty_poly_indices = [i for i, lbl in enumerate(poly_idx_to_label) if not lbl]
    
    if orphans and empty_poly_indices:
        possible_matches = []
        max_dist = 2.5
        
        for p_idx in empty_poly_indices:
            poly = polys[p_idx]
            for (ti, pt, txt) in orphans:
                d = poly.distance(pt)
                if d < max_dist:
                    # Tie-breaker: Distance to Centroid
                    c_dist = poly.centroid.distance(pt)
                    possible_matches.append((d, c_dist, p_idx, ti, txt))
        
        # Sort by: 1) Distance to edge (d), 2) Distance to centroid (c_dist)
        possible_matches.sort(key=lambda x: (x[0], x[1]))
        
        assigned_orphans = set()
        for _, _, p_idx, ti, txt in possible_matches:
            if not poly_idx_to_label[p_idx]:
                if ti not in assigned_orphans:
                    poly_idx_to_label[p_idx] = txt
                    assigned_orphans.add(ti)

    # -------------------------------------------------------
    # BUILD OUTPUT
    # -------------------------------------------------------
    out = []
    for i, p in enumerate(polys):
        out.append({"poly": p, "label": poly_idx_to_label[i]})
    return out


def safe_fix_geom(g):
    """Fix invalid geometry safely (buffer(0) trick)."""
    try:
        if g is not None and hasattr(g, "is_valid") and not g.is_valid:
            return g.buffer(0)
    except Exception:
        pass
    return g


def intersection_length(line: LineString, poly) -> float:
    poly = safe_fix_geom(poly)
    line = safe_fix_geom(line)
    inter = line.intersection(poly)
    if inter.is_empty:
        return 0.0
    if inter.geom_type == "LineString":
        return float(inter.length)
    if inter.geom_type == "MultiLineString":
        return float(sum(s.length for s in inter.geoms))
    return 0.0


def safe_area(geom) -> float:
    geom = safe_fix_geom(geom)
    if geom is None or geom.is_empty:
        return 0.0
    return float(geom.area)


def get_chainage_range(centerline, geom):
    """
    Project affected polygon vertices onto centerline to find
    Start and End Chainage (min and max projection distance).
    """
    if geom is None or geom.is_empty:
        return 0.0, 0.0

    # Collect all vertices
    points = []
    if geom.geom_type == "Polygon":
        points.extend(list(geom.exterior.coords))
    elif geom.geom_type == "MultiPolygon":
        for p in geom.geoms:
            points.extend(list(p.exterior.coords))
    elif geom.geom_type == "GeometryCollection":
        for g in geom.geoms:
            if g.geom_type == "Polygon":
                points.extend(list(g.exterior.coords))
    
    if not points:
        return 0.0, 0.0

    # Project each vertex onto centerline
    # (distance along centerline from start)
    projs = [centerline.project(Point(x, y)) for x, y in points]
    return min(projs), max(projs)


def tree_query_indices(tree: STRtree, geom, geoms_list):
    """
    Shapely 2.x: STRtree.query returns indices (np.int64)
    Shapely 1.x: may return geometry objects
    This helper normalizes to indices.
    """
    res = tree.query(geom)
    if len(res) == 0:
        return []
    first = res[0]
    # indices case
    if isinstance(first, (int, np.integer)):
        return [int(i) for i in res]
    # geometry objects case
    idx_map = {id(g): i for i, g in enumerate(geoms_list)}
    out = []
    for g in res:
        out.append(idx_map.get(id(g)))
    return [i for i in out if i is not None]


def flatten_offset_line(g):
    """Offset can become MultiLineString; flatten to one LineString for DXF drawing."""
    if g is None or g.is_empty:
        return None
    if g.geom_type == "LineString":
        return g
    if g.geom_type == "MultiLineString":
        coords = []
        for ls in g.geoms:
            coords.extend(list(ls.coords))
        if len(coords) >= 2:
            return LineString(coords)
    return None


def draw_table_grid(msp, df: pd.DataFrame, x: float, y_top: float, col_defs, layer="TABLE",
                    row_h=8.0, text_h=3.0, title=None):
    """
    Draw a grid table (lines + centered text) with optional title above.
    col_defs: list of (col_name, width)
    x, y_top: top-left of header row
    """
    # optional title
    if title:
        msp.add_text(title, dxfattribs={"layer": layer, "height": text_h}).set_placement((x, y_top + row_h*0.9))
    cols = [c for c, _ in col_defs]
    widths = [w for _, w in col_defs]
    nrows = len(df)

    total_w = sum(widths)
    total_h = row_h * (nrows + 1)  # + header

    x0, y0 = x, y_top
    x1, y1 = x0 + total_w, y0 - total_h

    # outer border
    msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], dxfattribs={"layer": layer})

    # vertical lines + headers
    xx = x0
    for i, (c, w) in enumerate(col_defs):
        if i > 0:
            msp.add_line((xx, y0), (xx, y1), dxfattribs={"layer": layer})
        cx = xx + w / 2
        msp.add_text(str(c), dxfattribs={"layer": layer, "height": text_h}).set_placement(
            (cx, y0 - row_h/2),
            align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER
        )
        xx += w

    # header separator
    msp.add_line((x0, y0 - row_h), (x1, y0 - row_h), dxfattribs={"layer": layer})

    # row lines + values
    yy = y0 - row_h
    for r in range(nrows):
        yy_next = yy - row_h
        msp.add_line((x0, yy_next), (x1, yy_next), dxfattribs={"layer": layer})
        xx = x0
        for (c, w) in col_defs:
            cx = xx + w/2
            v = df.iloc[r][c] if c in df.columns else ""
            msp.add_text(str(v), dxfattribs={"layer": layer, "height": text_h}).set_placement(
                (cx, yy - row_h/2),
                align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER
            )
            xx += w
        yy = yy_next

    return y1  # bottom y of table


# ============================================================
# 1) BUILD CENTERLINE (NO ZIG-ZAG)
# ============================================================
pts = read_centerline_csv(CENTERLINE_CSV_PATH)


centerline = LineString(pts)

# ============================================================
# 2) OFFSETS + CORRIDOR
# ============================================================
cl_left = flatten_offset_line(centerline.parallel_offset(OFFSET_DIST, side="left", join_style=2))
cl_right = flatten_offset_line(centerline.parallel_offset(OFFSET_DIST, side="right", join_style=2))

# Corridor polygon (30 m each side)
corridor = centerline.buffer(OFFSET_DIST, cap_style=2, join_style=2)

# ============================================================
# 3) READ DXFs + POLYGONIZE + LABELS
# ============================================================
survey_doc = ezdxf.readfile(SURVEY_DXF_PATH)
subdiv_doc = ezdxf.readfile(SUBDIV_DXF_PATH)

survey_polys = polygonize_boundary_lines(survey_doc, layer=BOUNDARY_LAYER_NAME, snap=0.1)
subdiv_polys = polygonize_boundary_lines(subdiv_doc, layer=BOUNDARY_LAYER_NAME, snap=0.1)

survey_info = label_polygons(survey_polys, collect_text_points(survey_doc))
subdiv_info = label_polygons(subdiv_polys, collect_text_points(subdiv_doc))

survey_geoms = [d["poly"] for d in survey_info]
subdiv_geoms = [d["poly"] for d in subdiv_info]

survey_tree = STRtree(survey_geoms) if survey_geoms else None
subdiv_tree = STRtree(subdiv_geoms) if subdiv_geoms else None

# ============================================================
# 4) LENGTH TABLE (centerline length inside each polygon)
# ============================================================
length_records = []

if survey_tree:
    idxs = tree_query_indices(survey_tree, centerline, survey_geoms)
    for idx in idxs:
        poly = survey_geoms[idx]
        L = intersection_length(centerline, poly)
        if L > 0.001:
            length_records.append({
                "Type": "Survey",
                "Survey No": survey_info[idx]["label"],
                "Subdivision No": "",
                "Length (m)": round(L, 2),
            })

if subdiv_tree:
    idxs = tree_query_indices(subdiv_tree, centerline, subdiv_geoms)
    for idx in idxs:
        poly = subdiv_geoms[idx]
        L = intersection_length(centerline, poly)
        if L > 0.001:
            length_records.append({
                "Type": "Subdivision",
                "Survey No": "",
                "Subdivision No": subdiv_info[idx]["label"],
                "Length (m)": round(L, 2),
            })

df_len = pd.DataFrame(length_records)
if not df_len.empty:
    df_len = df_len.groupby(["Type", "Survey No", "Subdivision No"], as_index=False)["Length (m)"].sum()
    df_len["Length (m)"] = df_len["Length (m)"].round(2)
    df_len = df_len.sort_values(["Type", "Survey No", "Subdivision No"]).reset_index(drop=True)
else:
    df_len = pd.DataFrame(columns=["Type", "Survey No", "Subdivision No", "Length (m)"])

# ============================================================
# 5) AREA TABLE (Total area + affected area by corridor)
# ============================================================
area_records = []

# Survey areas
if survey_tree:
    idxs = tree_query_indices(survey_tree, corridor, survey_geoms)
    for idx in idxs:
        poly = survey_geoms[idx]
        total_a = safe_area(poly)
        aff = poly.intersection(corridor)
        affected_a = safe_area(aff)
        # start_ch, end_ch = get_chainage_range(centerline, aff) # REMOVED

        area_records.append({
            "Village Name": village_name,
            "Village Code": village_code,
            "Type": "Survey",
            "Survey No": survey_info[idx]["label"],
            "Subdivision No": "",
            "Total Area (sqm)": round(total_a, 2),
            "Affected Area (sqm)": round(affected_a, 2),
        })

# Subdivision areas
if subdiv_tree:
    idxs = tree_query_indices(subdiv_tree, corridor, subdiv_geoms)
    for idx in idxs:
        poly = subdiv_geoms[idx]
        total_a = safe_area(poly)
        aff = poly.intersection(corridor)
        affected_a = safe_area(aff)
        # start_ch, end_ch = get_chainage_range(centerline, aff) # REMOVED

        area_records.append({
            "Village Name": village_name,
            "Village Code": village_code,
            "Type": "Subdivision",
            "Survey No": "",
            "Subdivision No": subdiv_info[idx]["label"],
            "Total Area (sqm)": round(total_a, 2),
            "Affected Area (sqm)": round(affected_a, 2),
        })

# Reserve Forest Calculation (Area inside corridor but NOT in any Survey polygon)
if survey_geoms:
    # Union of all survey polygons (valid ones)
    # Optimization: only consider those intersecting corridor
    intersecting_surveys = []
    if survey_tree:
        idxs = tree_query_indices(survey_tree, corridor, survey_geoms)
        for idx in idxs:
            intersecting_surveys.append(survey_geoms[idx])
    
    if intersecting_surveys:
        occupied = safe_fix_geom(unary_union(intersecting_surveys))
        forest_geom = safe_fix_geom(corridor.difference(occupied))
    else:
        forest_geom = corridor # No surveys overlap, all is forest

    forest_area = safe_area(forest_geom)
    
    if forest_area > 0.01:
        # Check coordinates validity
        area_records.append({
            "Village Name": village_name,
            "Village Code": village_code,
            "Type": "Forest",
            "Survey No": "Reserve Forest",
            "Subdivision No": "",
            "Total Area (sqm)": round(forest_area, 2), # Conceptually, the "total" forest area in this context is just what's in buffer or undefined
            "Affected Area (sqm)": round(forest_area, 2),
        })

df_area = pd.DataFrame(area_records)
if not df_area.empty:
    df_area = df_area.groupby(["Village Name", "Village Code", "Type", "Survey No", "Subdivision No"], as_index=False).agg({
        "Total Area (sqm)": "sum",
        "Affected Area (sqm)": "sum",
    })
    
    # Rounding
    df_area["Total Area (sqm)"] = df_area["Total Area (sqm)"].round(2)
    df_area["Affected Area (sqm)"] = df_area["Affected Area (sqm)"].round(2)

    # Filter: Keep only those with Affected Area > 0
    df_area = df_area[df_area["Affected Area (sqm)"] > 0.01]
    
    df_area = df_area.sort_values(["Type", "Survey No", "Subdivision No"]).reset_index(drop=True)
else:
    df_area = pd.DataFrame(columns=[
        "Village Name", "Village Code",
        "Type", "Survey No", "Subdivision No", 
        "Total Area (sqm)", "Affected Area (sqm)",
    ])

# Calculate totals and append "TOTAL" row
if not df_area.empty:
    total_existing = df_area["Total Area (sqm)"].sum()
    total_affected = df_area["Affected Area (sqm)"].sum()
else:
    total_existing = 0.0
    total_affected = 0.0

total_row = pd.DataFrame([{
    "Village Name": "TOTAL",
    "Village Code": "",
    "Type": "",
    "Survey No": "",
    "Subdivision No": "",
    "Total Area (sqm)": round(total_existing, 2),
    "Affected Area (sqm)": round(total_affected, 2),
}])

df_area = pd.concat([df_area, total_row], ignore_index=True)

# ============================================================
# 6) SAVE EXCEL (two sheets)
# ============================================================
with pd.ExcelWriter(OUTPUT_EXCEL_PATH, engine="openpyxl") as writer:
    df_len.to_excel(writer, index=False, sheet_name="Length_Inside")
    df_area.to_excel(writer, index=False, sheet_name="Area_Total_Affected")

# ============================================================
# 7) OUTPUT DXF (import drawings + centerline + offsets + tables)
# ============================================================
out_doc = ezdxf.new(setup=True)
out_doc.units = 6  # meters
msp = out_doc.modelspace()

# Layers (colors by ACI)
ensure_layer(out_doc, "CENTERLINE", color=1)        # RED
ensure_layer(out_doc, "CL_OFFSET_L_30", color=3)    # GREEN
ensure_layer(out_doc, "CL_OFFSET_R_30", color=5)    # BLUE
ensure_layer(out_doc, "TABLE", color=7)             # WHITE/DEFAULT
ensure_layer(out_doc, "CORRIDOR_BOX", color=6)      # MAGENTA

# Import survey & subdivision drawings into output
imp1 = Importer(survey_doc, out_doc)
imp1.import_modelspace()
imp1.finalize()

imp2 = Importer(subdiv_doc, out_doc)
imp2.import_modelspace()
imp2.finalize()

# Draw centerline (RED, DEFAULT lineweight — no const_width)
msp.add_lwpolyline(list(map(tuple, pts.tolist())), dxfattribs={"layer": "CENTERLINE", "color": 1})

# Draw offsets (default lineweight)
if cl_left is not None:
    msp.add_lwpolyline(list(cl_left.coords), dxfattribs={"layer": "CL_OFFSET_L_30", "color": 3})
if cl_right is not None:
    msp.add_lwpolyline(list(cl_right.coords), dxfattribs={"layer": "CL_OFFSET_R_30", "color": 5})

# Draw Closed Corridor Boundary (Closing the chainage ends)
if corridor is not None and not corridor.is_empty:
    def draw_boundary(geom):
        if geom.geom_type == 'Polygon':
            msp.add_lwpolyline(list(geom.exterior.coords), dxfattribs={"layer": "CORRIDOR_BOX", "color": 6, "closed": True})
        elif geom.geom_type == 'MultiPolygon':
            for g in geom.geoms:
                draw_boundary(g)
    draw_boundary(corridor)

# Compute extents AFTER importing + drawing lines
ext = bbox.extents(msp, fast=True)
minx, miny = float(ext.extmin.x), float(ext.extmin.y)
maxx, maxy = float(ext.extmax.x), float(ext.extmax.y)

# Table anchor positions
table_x = minx + max((maxx - minx) * 0.02, 10.0)
table_y_top = miny - TABLE_MARGIN_BELOW

# Draw Length table
len_cols = [
    ("Type", 40.0),
    ("Survey No", 70.0),
    ("Subdivision No", 80.0),
    ("Length (m)", 55.0),
]
bottom_y_1 = draw_table_grid(
    msp=msp,
    df=df_len if len(df_len) <= 80 else df_len.head(80),
    x=table_x,
    y_top=table_y_top,
    col_defs=len_cols,
    layer="TABLE",
    row_h=ROW_H,
    text_h=TABLE_TEXT_HEIGHT,
    title="CENTERLINE LENGTH INSIDE SURVEY / SUBDIVISION"
)

# Draw Area table below it
area_cols = [
    ("Village Name", 40.0),
    ("Village Code", 30.0),
    ("Type", 40.0),
    ("Survey No", 60.0),
    ("Subdivision No", 70.0),
    ("Total Area (sqm)", 50.0),
    ("Affected Area (sqm)", 50.0),
]
table2_y_top = bottom_y_1 - TABLE_GAP
_ = draw_table_grid(
    msp=msp,
    df=df_area if len(df_area) <= 80 else df_area.head(80),
    x=table_x,
    y_top=table2_y_top,
    col_defs=area_cols,
    layer="TABLE",
    row_h=ROW_H,
    text_h=TABLE_TEXT_HEIGHT,
    title=f"AREA SUMMARY (TOTAL vs AFFECTED BY {OFFSET_DIST:.0f}m CORRIDOR EACH SIDE)"
)

# Save DXF
out_doc.saveas(OUTPUT_DXF_PATH)

print("DONE ✅")
print("DXF  :", OUTPUT_DXF_PATH)
print("EXCEL:", OUTPUT_EXCEL_PATH)
