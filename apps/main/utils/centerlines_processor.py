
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
import tempfile
import zipfile
import shutil
import multiprocessing
from functools import partial
import shapefile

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


def read_centerline_csv(csv_path: str):
    df = pd.read_csv(csv_path)
    # Check for likely column names
    cols = [c.lower().strip() for c in df.columns]
    
    x_col = None
    y_col = None
    chainage_col = None
    
    for i, c in enumerate(cols):
        if "xcoord" in c or "easting" in c or c == "x":
            x_col = df.columns[i]
        elif "ycoord" in c or "northing" in c or c == "y":
            y_col = df.columns[i]
        elif "chainage" in c or c == "ch" or "station" in c:
            chainage_col = df.columns[i]
            
    if not x_col or not y_col:
        # Fallback: try first two columns if numeric
        if len(df.columns) >= 2:
             x_col = df.columns[0]
             y_col = df.columns[1]
             if len(df.columns) >= 3 and not chainage_col:
                 chainage_col = df.columns[2]
        else:
            raise ValueError(f"CSV must contain xcoord,ycoord. Found columns: {list(df.columns)}")

    # Specific check for the user's known format overrides
    if "xcoord" in df.columns and "ycoord" in df.columns:
        x_col = "xcoord"
        y_col = "ycoord"

    df = df.dropna(subset=[x_col, y_col]).reset_index(drop=True)
    pts = df[[x_col, y_col]].astype(float).values
    
    chainages = []
    if chainage_col and chainage_col in df.columns:
        chainages = df[chainage_col].fillna("").astype(str).tolist()

    if len(pts) < 2:
        raise ValueError("Centerline CSV has less than 2 valid points.")
    return pts, chainages


def polygonize_boundary_lines(doc, layer, snap=0.05):
    """Polygonize LINE boundaries from given layer."""
    segs = []
    # Try finding the layer case-insensitive
    target_layer_lower = layer.lower()
    
    for e in doc.modelspace():
        if e.dxftype() == "LINE":
            l_name = getattr(e.dxf, "layer", "").lower()
            if l_name == target_layer_lower:
                segs.append(LineString([(float(e.dxf.start.x), float(e.dxf.start.y)),
                                        (float(e.dxf.end.x), float(e.dxf.end.y))]))
    if not segs:
        return []

    # snap endpoints a little to close gaps
    if snap and snap > 0:
        snapped = []
        for s in segs:
            # simple grid snapping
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

def extract_metadata_from_dxf(doc, filepath=None):
    """Attempt to extract District, Taluk and Village names from XDATA attached to boundary lines."""
    dist_name, taluk_name, vill_name, vill_code = "Unknown", "Unknown", "Unknown", "000"
    
    # Pass 1: Check XDATA
    for e in doc.modelspace():
        if e.has_xdata("SURVEY_INFO") or e.has_xdata("SUBDIVISION_INFO") or e.has_xdata("SURVEY_PART_INFO") or e.has_xdata("SUBDIVISION_PART_INFO"):
            for app_id in ["SURVEY_INFO", "SUBDIVISION_INFO", "SURVEY_PART_INFO", "SUBDIVISION_PART_INFO"]:
                if e.has_xdata(app_id):
                    xdata = e.get_xdata(app_id)
                    for group_code, value in xdata:
                        if group_code == 1000:
                            if "District Name:" in value:
                                dist_name = value.split(":", 1)[1].strip()
                            elif "Taluk Name:" in value:
                                taluk_name = value.split(":", 1)[1].strip()
                            elif "Village Name:" in value:
                                vill_name = value.split(":", 1)[1].strip()
                            elif "Village Code:" in value:
                                vill_code = value.split(":", 1)[1].strip()
                    
                    if vill_name != "Unknown":
                        return dist_name, taluk_name, vill_name, vill_code

    # Pass 2: Check standard TEXT/MTEXT strings pattern
    if vill_name == "Unknown":
        for e in doc.modelspace():
            if e.dxftype() in ["TEXT", "MTEXT"]:
                txt = getattr(e.dxf, 'text', '') if e.dxftype() == 'TEXT' else getattr(e, 'text', '')
                txt = txt.replace('\\P', '\n')
                
                lines = [line.strip() for line in txt.split('\n') if line.strip()]
                for line in lines:
                    if "District :" in line or "District:" in line:
                        val = line.split(":", 1)[1].strip()
                        if "-" in val:
                            dist_name = val.split("-", 1)[1].strip()
                        else:
                            dist_name = val
                    elif "Taluk    :" in line or "Taluk:" in line or "Taluk   :" in line:
                        val = line.split(":", 1)[1].strip()
                        if "-" in val:
                            taluk_name = val.split("-", 1)[1].strip()
                        else:
                            taluk_name = val
                    elif "Village  :" in line or "Village:" in line or "Village   :" in line:
                        val = line.split(":", 1)[1].strip()
                        if "-" in val:
                            vill_code = val.split("-", 1)[0].strip()
                            vill_name = val.split("-", 1)[1].strip()
                        else:
                            vill_name = val
                        
                if vill_name != "Unknown" and dist_name != "Unknown":
                    return dist_name, taluk_name, vill_name, vill_code

    # Pass 3: Check filename if available
    if vill_name == "Unknown" and filepath:
        base = os.path.basename(filepath)
        parts = base.replace(".dxf", "").split("_")
        if len(parts) >= 3:
            dist_name = parts[0]
            taluk_name = parts[1]
            vill_name = parts[2]

    return dist_name, taluk_name, vill_name, vill_code



def label_polygons(polys, text_items):
    """
    Assign labels to polygons.
    """
    if not polys:
        return []
    
    poly_idx_to_label = ["" for _ in polys]
    has_strict_label = [False] * len(polys)
    used_text_indices = set()
    
    # STRtree for optimized spatial queries
    try:
        tree = STRtree(polys)
    except Exception:
        tree = None
        
    if tree and text_items:
        for ti, (pt, txt) in enumerate(text_items):
            # query
            candidate_idxs = tree_query_indices(tree, pt, polys)
            for p_idx in candidate_idxs:
                poly = polys[p_idx]
                if poly.contains(pt):
                    current = poly_idx_to_label[p_idx]
                    if not current or len(txt) > len(current):
                        poly_idx_to_label[p_idx] = txt
                    has_strict_label[p_idx] = True
                    used_text_indices.add(ti)
                    break 

    # PASS 1.5: On boundary
    orphans_boundary = []
    for ti in range(len(text_items)):
        if ti not in used_text_indices:
            orphans_boundary.append(ti)

    if orphans_boundary and tree:
        for ti in orphans_boundary:
            pt, txt = text_items[ti]
            candidate_idxs = tree_query_indices(tree, pt, polys)
            
            matches = []
            for p_idx in candidate_idxs:
                poly = polys[p_idx]
                if poly.distance(pt) < 1e-3: 
                    matches.append(p_idx)
            
            if matches:
                best_p_idx = -1
                best_metric = float("inf")
                
                for p_idx in matches:
                    is_empty = (not poly_idx_to_label[p_idx])
                    cent_dist = polys[p_idx].centroid.distance(pt)
                    score = (0 if is_empty else 1000) + cent_dist
                    
                    if score < best_metric:
                        best_metric = score
                        best_p_idx = p_idx
                
                if best_p_idx != -1:
                    if not poly_idx_to_label[best_p_idx]:
                        poly_idx_to_label[best_p_idx] = txt
                        used_text_indices.add(ti)

    # PASS 2: Fuzzy
    orphans = [] 
    for ti, (pt, txt) in enumerate(text_items):
        if ti not in used_text_indices:
            orphans.append((ti, pt, txt))
            
    empty_poly_indices = [i for i, lbl in enumerate(poly_idx_to_label) if not lbl]
    
    if orphans and empty_poly_indices:
        possible_matches = []
        max_dist = 2.5
        
        for p_idx in empty_poly_indices:
            poly = polys[p_idx]
            for (ti, pt, txt) in orphans:
                d = poly.distance(pt)
                if d < max_dist:
                    c_dist = poly.centroid.distance(pt)
                    possible_matches.append((d, c_dist, p_idx, ti, txt))
        
        possible_matches.sort(key=lambda x: (x[0], x[1]))
        
        assigned_orphans = set()
        for _, _, p_idx, ti, txt in possible_matches:
            if not poly_idx_to_label[p_idx]:
                if ti not in assigned_orphans:
                    poly_idx_to_label[p_idx] = txt
                    assigned_orphans.add(ti)

    out = []
    for i, p in enumerate(polys):
        out.append({"poly": p, "label": poly_idx_to_label[i]})
    return out


def safe_fix_geom(g):
    try:
        if g is not None and hasattr(g, "is_valid") and not g.is_valid:
            return g.buffer(0)
    except Exception:
        pass
    return g


def _compute_chunk_length(chunk, centerline):
    """Worker function to compute intersection length for a chunk of geometries."""
    results = []
    for idx, poly, label, d_name, t_name, v_name, v_code, is_survey in chunk:
        L = intersection_length(centerline, poly)
        if L > 0.001:
            results.append((idx, label, d_name, t_name, v_name, v_code, is_survey, float(L)))
    return results

def _compute_chunk_area(chunk, corridor):
    """Worker function to compute area intersections for a chunk of geometries."""
    results = []
    for idx, poly, label, d_name, t_name, v_name, v_code, is_survey in chunk:
        total_a = safe_area(poly)
        aff = poly.intersection(corridor)
        affected_a = safe_area(aff)
        results.append((idx, label, d_name, t_name, v_name, v_code, is_survey, float(total_a), float(affected_a)))
    return results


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


def tree_query_indices(tree: STRtree, geom, geoms_list):
    res = tree.query(geom)
    if len(res) == 0:
        return []
    first = res[0]
    if isinstance(first, (int, np.integer)):
        return [int(i) for i in res]
    idx_map = {id(g): i for i, g in enumerate(geoms_list)}
    out = []
    for g in res:
        out.append(idx_map.get(id(g)))
    return [i for i in out if i is not None]


def flatten_offset_line(g):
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
    if title:
        msp.add_text(title, dxfattribs={"layer": layer, "height": text_h}).set_placement((x, y_top + row_h*0.9))
    cols = [c for c, _ in col_defs]
    widths = [w for _, w in col_defs]
    nrows = len(df)

    total_w = sum(widths)
    total_h = row_h * (nrows + 1)

    x0, y0 = x, y_top
    x1, y1 = x0 + total_w, y0 - total_h

    msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], dxfattribs={"layer": layer})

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

    msp.add_line((x0, y0 - row_h), (x1, y0 - row_h), dxfattribs={"layer": layer})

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

    return y1


def process_centerlines_logic(survey_dxf_paths, subdiv_dxf_paths, centerline_csv_path, output_dir, offset_dist: float = 30.0, progress_callback=None):
    """
    Main Logic to process the centerlines.
    Returns path to ZIP file.
    """
    
    def update_progress(p):
        if progress_callback:
            progress_callback(p)

    update_progress(5)

    # Extract Village details from the first survey file if available
    d_name, t_name, v_name, v_code = "Unknown", "Unknown", "Unknown", "000"
    if survey_dxf_paths:
        try:
            temp_doc = ezdxf.readfile(survey_dxf_paths[0])
            d_name, t_name, v_name, v_code = extract_metadata_from_dxf(temp_doc, survey_dxf_paths[0])
        except:
            pass
        
    village_name = v_name
    village_code = v_code

    OUTPUT_DXF_NAME = f"{village_name}_{village_code}_combined_fmb_centerline.dxf"
    OUTPUT_EXCEL_NAME = f"{village_name}_{village_code}_tables.xlsx"
    
    OUTPUT_DXF_PATH = os.path.join(output_dir, OUTPUT_DXF_NAME)
    OUTPUT_EXCEL_PATH = os.path.join(output_dir, OUTPUT_EXCEL_NAME)

    BOUNDARY_LAYER_NAME = "BOUNDARY"
    OFFSET_DIST = offset_dist

    TABLE_TEXT_HEIGHT = 3.0
    ROW_H = 8.0
    TABLE_MARGIN_BELOW = 25.0
    TABLE_GAP = 18.0

    # 1. Build Centerline
    pts, chainages = read_centerline_csv(centerline_csv_path)
    centerline = LineString(pts)

    # 2. Offsets
    cl_left = flatten_offset_line(centerline.parallel_offset(OFFSET_DIST, side="left", join_style=2))
    cl_right = flatten_offset_line(centerline.parallel_offset(OFFSET_DIST, side="right", join_style=2))
    corridor = centerline.buffer(OFFSET_DIST, cap_style=2, join_style=2)

    # 3. Read DXFs and process polygons
    survey_geoms = []
    survey_info = []
    survey_docs = []
    
    for s_path in survey_dxf_paths:
        try:
            s_doc = ezdxf.readfile(s_path)
            
        except Exception as e:
            raise ValueError(f"Error reading Survey DXF {os.path.basename(s_path)}: {e}")
            
        fd_name, ft_name, fv_name, fv_code = extract_metadata_from_dxf(s_doc, s_path)
        # Fallback to global metadata if extraction failed for this file
        if fv_name == "Unknown":
            fd_name, ft_name, fv_name, fv_code = d_name, t_name, v_name, v_code

        survey_docs.append((s_doc, fv_name))

        polys = polygonize_boundary_lines(s_doc, layer=BOUNDARY_LAYER_NAME, snap=0.1)
        info = label_polygons(polys, collect_text_points(s_doc))
        
        survey_geoms.extend([d["poly"] for d in info])
        # Add village name/code to info
        for item in info:
            item["district_name"] = fd_name
            item["taluk_name"] = ft_name
            item["village_name"] = fv_name
            item["village_code"] = fv_code
        survey_info.extend(info)

    subdiv_geoms = []
    subdiv_info = []
    subdiv_docs = []
    
    for s_path in subdiv_dxf_paths:
        try:
            s_doc = ezdxf.readfile(s_path)
            
        except Exception as e:
            raise ValueError(f"Error reading Subdivision DXF {os.path.basename(s_path)}: {e}")

        fd2_name, ft2_name, fv2_name, fv2_code = extract_metadata_from_dxf(s_doc, s_path)
        # Fallback to global metadata if extraction failed for this file
        if fv2_name == "Unknown":
            fd2_name, ft2_name, fv2_name, fv2_code = d_name, t_name, v_name, v_code

        subdiv_docs.append((s_doc, fv2_name))

        polys = polygonize_boundary_lines(s_doc, layer=BOUNDARY_LAYER_NAME, snap=0.1)
        info = label_polygons(polys, collect_text_points(s_doc))
        
        subdiv_geoms.extend([d["poly"] for d in info])
        for item in info:
            item["district_name"] = fd2_name
            item["taluk_name"] = ft2_name
            item["village_name"] = fv2_name
            item["village_code"] = fv2_code
        subdiv_info.extend(info)

    survey_tree = STRtree(survey_geoms) if survey_geoms else None
    subdiv_tree = STRtree(subdiv_geoms) if subdiv_geoms else None

    # Helper function to chunk data
    def chunkizer(lst, n):
        for i in range(0, len(lst), n):
            yield lst[i:i + n]

    # Limit to a maximum of 4 processes to balance speed and system stability
    sys_cores = multiprocessing.cpu_count()
    cores = min(4, max(1, sys_cores - 2))

    # 4. Length Table (Multiprocessing)
    length_records = []
    
    length_tasks = []
    if survey_tree:
        idxs = tree_query_indices(survey_tree, centerline, survey_geoms)
        if idxs:
            tasks = [(i, survey_geoms[i], survey_info[i]["label"], survey_info[i]["district_name"], survey_info[i]["taluk_name"], survey_info[i]["village_name"], survey_info[i]["village_code"], True) for i in idxs]
            length_tasks.extend(list(chunkizer(tasks, max(1, len(tasks) // (cores * 4)))))
            
    if subdiv_tree:
        idxs = tree_query_indices(subdiv_tree, centerline, subdiv_geoms)
        if idxs:
            tasks = [(i, subdiv_geoms[i], subdiv_info[i]["label"], subdiv_info[i]["district_name"], subdiv_info[i]["taluk_name"], subdiv_info[i]["village_name"], subdiv_info[i]["village_code"], False) for i in idxs]
            length_tasks.extend(list(chunkizer(tasks, max(1, len(tasks) // (cores * 4)))))

    if length_tasks:
        worker_func = partial(_compute_chunk_length, centerline=centerline)
        total_chunks = len(length_tasks)
        completed = 0
        with multiprocessing.Pool(processes=cores) as pool:
            for res_chunk in pool.imap_unordered(worker_func, length_tasks):
                completed += 1
                update_progress(5 + int((completed / total_chunks) * 40)) # 5% to 45%
                for idx, label, d_name, t_name, v_name, v_code, is_survey, L in res_chunk:
                    length_records.append({
                        "District Name": d_name,
                        "Taluk Name": t_name,
                        "Village Name": v_name,
                        "Village Code": v_code,
                        "Type": "Survey" if is_survey else "Subdivision",
                        "Survey No": label if is_survey else "",
                        "Subdivision No": "" if is_survey else label,
                        "Length (m)": round(L, 2),
                    })

    df_len = pd.DataFrame(length_records)
    if not df_len.empty:
        df_len = df_len.groupby(["District Name", "Taluk Name", "Village Name", "Village Code", "Type", "Survey No", "Subdivision No"], as_index=False)["Length (m)"].sum()
        df_len["Length (m)"] = df_len["Length (m)"].round(2)
        # Numeric-aware sort for Survey No / Subdivision No
        def _num_key(s):
            try: return float(re.split(r'[/A-Za-z]', str(s))[0]) if str(s).strip() else 0
            except: return 0
        df_len["_sn"] = df_len["Survey No"].apply(_num_key)
        df_len["_subn"] = df_len["Subdivision No"].apply(_num_key)
        df_len = df_len.sort_values(["District Name", "Village Name", "Type", "_sn", "_subn"]).drop(columns=["_sn", "_subn"]).reset_index(drop=True)
    else:
        df_len = pd.DataFrame(columns=["District Name", "Taluk Name", "Village Name", "Village Code", "Type", "Survey No", "Subdivision No", "Length (m)"])

    # 5. Area Table (Multiprocessing)
    area_records = []
    area_tasks = []

    if survey_tree:
        idxs = tree_query_indices(survey_tree, corridor, survey_geoms)
        if idxs:
            tasks = [(i, survey_geoms[i], survey_info[i]["label"], survey_info[i]["district_name"], survey_info[i]["taluk_name"], survey_info[i]["village_name"], survey_info[i]["village_code"], True) for i in idxs]
            area_tasks.extend(list(chunkizer(tasks, max(1, len(tasks) // (cores * 4)))))

    if subdiv_tree:
        idxs = tree_query_indices(subdiv_tree, corridor, subdiv_geoms)
        if idxs:
            tasks = [(i, subdiv_geoms[i], subdiv_info[i]["label"], subdiv_info[i]["district_name"], subdiv_info[i]["taluk_name"], subdiv_info[i]["village_name"], subdiv_info[i]["village_code"], False) for i in idxs]
            area_tasks.extend(list(chunkizer(tasks, max(1, len(tasks) // (cores * 4)))))

    if area_tasks:
        worker_func = partial(_compute_chunk_area, corridor=corridor)
        total_chunks = len(area_tasks)
        completed = 0
        with multiprocessing.Pool(processes=cores) as pool:
            for res_chunk in pool.imap_unordered(worker_func, area_tasks):
                completed += 1
                update_progress(45 + int((completed / total_chunks) * 45)) # 45% to 90%
                for idx, label, d_name, t_name, v_name, v_code, is_survey, total_a, affected_a in res_chunk:
                    area_records.append({
                        "District Name": d_name,
                        "Taluk Name": t_name,
                        "Village Name": v_name,
                        "Village Code": v_code,
                        "Type": "Survey" if is_survey else "Subdivision",
                        "Survey No": label if is_survey else "",
                        "Subdivision No": "" if is_survey else label,
                        "Total Area (sqm)": round(total_a, 2),
                        "Affected Area (sqm)": round(affected_a, 2),
                    })

    update_progress(95)

    # Forest
    if survey_geoms:
        intersecting_surveys = []
        if survey_tree:
            idxs = tree_query_indices(survey_tree, corridor, survey_geoms)
            for idx in idxs:
                intersecting_surveys.append(survey_geoms[idx])
        
        if intersecting_surveys:
            occupied = safe_fix_geom(unary_union(intersecting_surveys))
            forest_geom = safe_fix_geom(corridor.difference(occupied))
        else:
            forest_geom = corridor 

        forest_area = safe_area(forest_geom)
        if forest_area > 0.01:
             area_records.append({
                "District Name": d_name,
                "Taluk Name": t_name,
                "Village Name": village_name,
                "Village Code": village_code,
                "Type": "Forest",
                "Survey No": "Reserve Forest",
                "Subdivision No": "",
                "Total Area (sqm)": round(forest_area, 2),
                "Affected Area (sqm)": round(forest_area, 2),
            })

    df_area = pd.DataFrame(area_records)
    if not df_area.empty:
        df_area = df_area.groupby(["District Name", "Taluk Name", "Village Name", "Village Code", "Type", "Survey No", "Subdivision No"], as_index=False).agg({
            "Total Area (sqm)": "sum",
            "Affected Area (sqm)": "sum",
        })
        df_area["Total Area (sqm)"] = df_area["Total Area (sqm)"].round(2)
        df_area["Affected Area (sqm)"] = df_area["Affected Area (sqm)"].round(2)
        df_area = df_area[df_area["Affected Area (sqm)"] > 0.01]
        # Numeric-aware sort for Survey No / Subdivision No
        def _num_key2(s):
            try: return float(re.split(r'[/A-Za-z]', str(s))[0]) if str(s).strip() else 0
            except: return 0
        df_area["_sn"] = df_area["Survey No"].apply(_num_key2)
        df_area["_subn"] = df_area["Subdivision No"].apply(_num_key2)
        df_area = df_area.sort_values(["District Name", "Village Name", "Type", "_sn", "_subn"]).drop(columns=["_sn", "_subn"]).reset_index(drop=True)
    else:
        df_area = pd.DataFrame(columns=[
            "District Name", "Taluk Name", 
            "Village Name", "Village Code",
            "Type", "Survey No", "Subdivision No", 
            "Total Area (sqm)", "Affected Area (sqm)",
        ])

    # Totals
    if not df_area.empty:
        total_existing = df_area["Total Area (sqm)"].sum()
        total_affected = df_area["Affected Area (sqm)"].sum()
    else:
        total_existing = 0.0
        total_affected = 0.0

    total_row = pd.DataFrame([{
        "District Name": "TOTAL",
        "Taluk Name": "",
        "Village Name": "",
        "Village Code": "",
        "Type": "",
        "Survey No": "",
        "Subdivision No": "",
        "Total Area (sqm)": round(total_existing, 2),
        "Affected Area (sqm)": round(total_affected, 2),
    }])
    df_area = pd.concat([df_area, total_row], ignore_index=True)

    # 6. Save Excel
    with pd.ExcelWriter(OUTPUT_EXCEL_PATH, engine="openpyxl") as writer:
        df_len.to_excel(writer, index=False, sheet_name="Length_Inside")
        df_area.to_excel(writer, index=False, sheet_name="Area_Total_Affected")

    # 6b. Save Shapefile
    OUTPUT_SHP_BASE = f"{village_name}_{village_code}_centerline_areas"
    OUTPUT_SHP_PATH = os.path.join(output_dir, OUTPUT_SHP_BASE)

    try:
        # Build lookup maps: (type, label) -> length and area records
        len_map = {}   # key: (type, survey_no, subdiv_no) -> length
        for _, row in df_len.iterrows():
            if str(row.get("District Name", "")) == "TOTAL":
                continue
            key = (str(row.get("Type", "")), str(row.get("Survey No", "")), str(row.get("Subdivision No", "")))
            len_map[key] = float(row.get("Length (m)", 0) or 0)

        area_map = {}  # key: (type, survey_no, subdiv_no) -> (total_area, affected_area)
        for _, row in df_area.iterrows():
            if str(row.get("District Name", "")) == "TOTAL":
                continue
            key = (str(row.get("Type", "")), str(row.get("Survey No", "")), str(row.get("Subdivision No", "")))
            area_map[key] = (
                float(row.get("Total Area (sqm)", 0) or 0),
                float(row.get("Affected Area (sqm)", 0) or 0),
            )

        with shapefile.Writer(OUTPUT_SHP_PATH, shapeType=shapefile.POLYGON) as shp_writer:
            # Define fields
            shp_writer.field("DIST_NAME", "C", 80)
            shp_writer.field("TLUK_NAME", "C", 80)
            shp_writer.field("VILL_NAME", "C", 80)
            shp_writer.field("VILL_CODE", "C", 20)
            shp_writer.field("TYPE",      "C", 20)
            shp_writer.field("SURVEY_NO", "C", 40)
            shp_writer.field("SUBDIV_NO", "C", 40)
            shp_writer.field("LENGTH_M",  "N", 18, 4)
            shp_writer.field("TOT_AREA",  "N", 18, 4)
            shp_writer.field("AFF_AREA",  "N", 18, 4)

            def _write_polygon(poly, dist_n, tluk_n, vill_n, vill_c, type_str, survey_no, subdiv_no):
                """Write ALL polygons (full drawing). Attributes populated only for affected parcels."""
                key = (type_str, str(survey_no), str(subdiv_no))
                length_m = len_map.get(key, 0.0)
                tot_area, aff_area = area_map.get(key, (0.0, 0.0))

                # Write geometry
                if poly.geom_type == "Polygon":
                    exterior = [list(c[:2]) for c in poly.exterior.coords]
                    rings = [exterior]
                    for hole in poly.interiors:
                        rings.append([list(c[:2]) for c in hole.coords])
                    shp_writer.poly(rings)
                elif poly.geom_type == "MultiPolygon":
                    all_rings = []
                    for part in poly.geoms:
                        all_rings.append([list(c[:2]) for c in part.exterior.coords])
                        for hole in part.interiors:
                            all_rings.append([list(c[:2]) for c in hole.coords])
                    shp_writer.poly(all_rings)
                else:
                    return

                # Always write full attributes — AFF_AREA=0 means not affected by corridor
                shp_writer.record(
                    DIST_NAME=str(dist_n)[:80],
                    TLUK_NAME=str(tluk_n)[:80],
                    VILL_NAME=str(vill_n)[:80],
                    VILL_CODE=str(vill_c)[:20],
                    TYPE=str(type_str)[:20],
                    SURVEY_NO=str(survey_no)[:40],
                    SUBDIV_NO=str(subdiv_no)[:40],
                    LENGTH_M=length_m,
                    TOT_AREA=tot_area,
                    AFF_AREA=aff_area,
                )

            # Write survey polygons
            for item in survey_info:
                poly = item["poly"]
                label = item.get("label", "")
                _write_polygon(
                    poly,
                    dist_n=item.get("district_name", d_name),
                    tluk_n=item.get("taluk_name", t_name),
                    vill_n=item.get("village_name", v_name),
                    vill_c=item.get("village_code", v_code),
                    type_str="Survey",
                    survey_no=label,
                    subdiv_no="",
                )

            # Write subdivision polygons
            for item in subdiv_info:
                poly = item["poly"]
                label = item.get("label", "")
                _write_polygon(
                    poly,
                    dist_n=item.get("district_name", d_name),
                    tluk_n=item.get("taluk_name", t_name),
                    vill_n=item.get("village_name", v_name),
                    vill_c=item.get("village_code", v_code),
                    type_str="Subdivision",
                    survey_no="",
                    subdiv_no=label,
                )

        # Write .prj file (WGS84 / geographic – update if your data uses a projected CRS)
        prj_path = OUTPUT_SHP_PATH + ".prj"
        with open(prj_path, "w") as prj_f:
            prj_f.write(
                'GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],'
                'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]'
            )
    except Exception as shp_err:
        print(f"[WARN] Shapefile generation failed: {shp_err}")
        OUTPUT_SHP_BASE = None

    # 7. Output DXF
    out_doc = ezdxf.new(setup=True)
    out_doc.units = 6 
    msp = out_doc.modelspace()

    # Layers
    ensure_layer(out_doc, "CENTERLINE", color=1)        
    ensure_layer(out_doc, "CL_OFFSET_L_30", color=3)    
    ensure_layer(out_doc, "CL_OFFSET_R_30", color=5)    
    ensure_layer(out_doc, "TABLE", color=7)             
    ensure_layer(out_doc, "CORRIDOR_BOX", color=6)      
    ensure_layer(out_doc, "CHAINAGE", color=7) # White

    # Assign layer and colors
    village_colors = {}
    assigned_colors_count = 0
    _ALL_COLORS = [8, 9, 10, 11, 12, 13, 14, 15, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 140, 150, 160, 170, 180, 190, 200, 210, 220, 230, 240, 250]
    
    def get_village_color(v_name):
        nonlocal assigned_colors_count
        if v_name not in village_colors:
            color = _ALL_COLORS[assigned_colors_count % len(_ALL_COLORS)]
            village_colors[v_name] = color
            assigned_colors_count += 1
        return village_colors[v_name]

    for s_doc, fv_name in survey_docs:
        color = get_village_color(fv_name)
        layer_name = str(fv_name) if fv_name else "Unknown"
        ensure_layer(s_doc, layer_name, color=color)
        for e in s_doc.modelspace():
            e.dxf.layer = layer_name
            e.dxf.color = 256 # ByLayer

    for s_doc, fv_name in subdiv_docs:
        color = get_village_color(fv_name)
        layer_name = str(fv_name) if fv_name else "Unknown"
        ensure_layer(s_doc, layer_name, color=color)
        for e in s_doc.modelspace():
            e.dxf.layer = layer_name
            e.dxf.color = 256 # ByLayer

    # Import all models
    for s_doc, fv_name in survey_docs:
        ensure_layer(out_doc, str(fv_name), color=village_colors[fv_name])
        imp = Importer(s_doc, out_doc)
        imp.import_modelspace()
        imp.finalize()

    for s_doc, fv_name in subdiv_docs:
        ensure_layer(out_doc, str(fv_name), color=village_colors[fv_name])
        imp = Importer(s_doc, out_doc)
        imp.import_modelspace()
        imp.finalize()

    # Draw Centerline
    msp.add_lwpolyline(list(map(tuple, pts.tolist())), dxfattribs={"layer": "CENTERLINE", "color": 1})

    # Draw chainages
    if chainages:
        for (x, y), ch in zip(pts, chainages):
            ch_str = str(ch).strip()
            if ch_str and ch_str.lower() != "nan":
                msp.add_text(ch_str, dxfattribs={
                    "layer": "CHAINAGE", 
                    "height": 2.0, 
                    "color": 7
                }).set_placement(
                    (x, y),
                    align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER
                )

    # Draw offsets
    if cl_left is not None:
        msp.add_lwpolyline(list(cl_left.coords), dxfattribs={"layer": "CL_OFFSET_L_30", "color": 3})
    if cl_right is not None:
        msp.add_lwpolyline(list(cl_right.coords), dxfattribs={"layer": "CL_OFFSET_R_30", "color": 5})

    # Draw Corridor
    if corridor is not None and not corridor.is_empty:
        def draw_boundary(geom):
            if geom.geom_type == 'Polygon':
                msp.add_lwpolyline(list(geom.exterior.coords), dxfattribs={"layer": "CORRIDOR_BOX", "color": 6, "closed": True})
            elif geom.geom_type == 'MultiPolygon':
                for g in geom.geoms:
                    draw_boundary(g)
        draw_boundary(corridor)

    # Tables
    try:
        ext = bbox.extents(msp, fast=True)
        minx, miny = float(ext.extmin.x), float(ext.extmin.y)
        maxx, maxy = float(ext.extmax.x), float(ext.extmax.y)
    except Exception:
        minx, miny, maxx, maxy = 0, 0, 100, 100

    table_x = minx + max((maxx - minx) * 0.02, 10.0)
    table_y_top = miny - TABLE_MARGIN_BELOW

    len_cols = [
        ("District Name", 30.0),
        ("Taluk Name", 30.0),
        ("Village Name", 30.0),
        ("Village Code", 25.0),
        ("Type", 35.0),
        ("Survey No", 35.0),
        ("Subdivision No", 40.0),
        ("Length (m)", 35.0),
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

    area_cols = [
        ("District Name", 30.0),
        ("Taluk Name", 30.0),
        ("Village Name", 30.0),
        ("Village Code", 25.0),
        ("Type", 35.0),
        ("Survey No", 35.0),
        ("Subdivision No", 40.0),
        ("Total Area (sqm)", 35.0),
        ("Affected Area (sqm)", 40.0),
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

    out_doc.saveas(OUTPUT_DXF_PATH)

    # Zip it up
    zip_filename = f"{village_name}_{village_code}_centerline_output.zip"
    zip_path = os.path.join(output_dir, zip_filename)
    
    with zipfile.ZipFile(zip_path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zipf:
        zipf.write(OUTPUT_DXF_PATH, OUTPUT_DXF_NAME)
        zipf.write(OUTPUT_EXCEL_PATH, OUTPUT_EXCEL_NAME)
        # Include shapefile components if generated
        if OUTPUT_SHP_BASE:
            for ext in [".shp", ".dbf", ".shx", ".prj"]:
                fpath = OUTPUT_SHP_PATH + ext
                if os.path.exists(fpath):
                    zipf.write(fpath, os.path.basename(fpath))
        
    update_progress(100)
    return zip_path
