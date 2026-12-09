# Python Script, API Version = V261
import gc
import math
import os
import time

# --- SETTINGS ---
IN_DIR = r"C:\airbrakes_CFD\CAD_exports"
OUT_DIR = r"C:\airbrakes_CFD\PMDB_exports"
LOG_CSV = os.path.join(OUT_DIR, "batch_prep_log.csv")
SKIP_EXISTING = False  # Flip to True to resume without regenerating existing PMDBs

X_INLET_M = -6.0
X_OUTLET_M = 22.92094
R_ENC_M = 3.0
R_BODY_MM = 78.232
X_NOSE_END_MM = 609.54
X_BAY_START_MM = 1371.54
X_BAY_END_MM = 1523.94
X_BASE_AFT_MM = 2920.94

NS_ORDER = (
    "inlet", "outlet", "walls", "symmetry-plane",
    "nosecone", "shroud", "airbrakes", "ubt", "fins", "base", "lbt"
)

if not os.path.exists(OUT_DIR):
    os.makedirs(OUT_DIR)


def sort_key(fname):
    stem = os.path.splitext(fname)[0]
    parts = stem.split("_")
    try:
        return (parts[0].lower(), int(parts[-1]))
    except Exception:
        return (stem.lower(), 0)


def get_bb_mm(obj):
    bb = obj.Shape.GetBoundingBox(Matrix.Identity)
    return (
        bb.MinCorner.X * 1000.0, bb.MaxCorner.X * 1000.0,
        bb.MinCorner.Y * 1000.0, bb.MaxCorner.Y * 1000.0,
        bb.MinCorner.Z * 1000.0, bb.MaxCorner.Z * 1000.0,
    )


def bb_inside(inner, outer, tol=1.5):
    return (
        inner[0] >= outer[0] - tol and inner[1] <= outer[1] + tol and
        inner[2] >= outer[2] - tol and inner[3] <= outer[3] + tol and
        inner[4] >= outer[4] - tol and inner[5] <= outer[5] + tol
    )


def face_rmax_mm(face):
    geom = face.Shape.Geometry
    if isinstance(geom, Cylinder):
        ax = geom.Axis.Direction
        orig = geom.Axis.Origin
        if abs(ax.X) > 0.999 and math.hypot(orig.Y, orig.Z) * 1000.0 < 2.0:
            return geom.Radius * 1000.0
    rmax = 0.0
    for e in face.Edges:
        for pt in (e.Shape.StartPoint, e.Shape.EndPoint):
            r = math.hypot(pt.Y, pt.Z) * 1000.0
            if r > rmax:
                rmax = r
    return rmax


def is_coaxial_body_cyl(face, tol=0.5):
    geom = face.Shape.Geometry
    if not isinstance(geom, Cylinder):
        return False
    ax = geom.Axis.Direction
    orig = geom.Axis.Origin
    if abs(ax.X) < 0.999 or math.hypot(orig.Y, orig.Z) * 1000.0 > 2.0:
        return False
    return abs(geom.Radius * 1000.0 - R_BODY_MM) < tol


def create_ns(faces, name):
    sel = FaceSelection.Create(faces)
    res = NamedSelection.Create(sel, Selection.Empty())
    try:
        res.CreatedNamedSelection.SetName(name)
    except Exception:
        NamedSelection.Rename("Group1", name)


def classify_body(b):
    names = [b.GetName().strip().lower()]
    if b.Parent:
        names.append(b.Parent.GetName().strip().lower())
    for tag in ("rocket body solid", "slant shroud", "pointed shroud", "closed airbrakes", "flap + linkage"):
        if tag in names:
            return tag

    # Fallback when File.Open strips Parasolid body names
    x0, x1, y0, y1, z0, z1 = get_bb_mm(b)
    if x0 < 50.0 and x1 > 2800.0:
        return "rocket body solid"
    if x0 > 900.0 and x1 < 1100.0 and y1 < -50.0:
        return "pointed shroud" if y0 <= -98.0 else "slant shroud"
    if x0 > 1200.0 and x1 < 1700.0:
        if y0 < -70.0 and y1 > 70.0 and z0 < -70.0 and z1 > 70.0:
            return "closed airbrakes"
        return "flap + linkage"
    return "unknown"


def process_one(xt_path, model_name):
    File.ResetProject()
    try:
        File.Open(xt_path, ImportOptions.Create())
    except TypeError:
        File.Open(xt_path)
    gc.collect()

    root = GetRootPart()

    # 1. Validate body inventory before merging
    all_bodies = list(root.GetAllBodies())
    grouped = {
        "rocket body solid": [],
        "slant shroud": [],
        "pointed shroud": [],
        "closed airbrakes": [],
        "flap + linkage": [],
        "unknown": [],
    }
    for b in all_bodies:
        grouped[classify_body(b)].append(b)

    assert len(grouped["unknown"]) == 0, "Unrecognized body count=%d" % len(grouped["unknown"])
    assert len(grouped["rocket body solid"]) == 1, "Expected 1 rocket core, found %d" % len(grouped["rocket body solid"])

    is_slant = model_name.lower().startswith("slant_")
    is_pointed = model_name.lower().startswith("pointed_")
    is_zero = model_name.endswith("_0")

    if is_slant:
        assert len(grouped["slant shroud"]) == 1 and len(grouped["pointed shroud"]) == 0, "Shroud mismatch"
        shroud_bodies = grouped["slant shroud"]
    elif is_pointed:
        assert len(grouped["pointed shroud"]) == 1 and len(grouped["slant shroud"]) == 0, "Shroud mismatch"
        shroud_bodies = grouped["pointed shroud"]
    else:
        shroud_bodies = grouped["slant shroud"] + grouped["pointed shroud"]
        assert len(shroud_bodies) == 1, "Unexpected shroud count"

    if is_zero:
        assert len(grouped["closed airbrakes"]) == 1 and len(grouped["flap + linkage"]) == 0, "Zero-deg airbrake mismatch"
        ab_bodies = grouped["closed airbrakes"]
    else:
        assert len(grouped["flap + linkage"]) == 4 and len(grouped["closed airbrakes"]) == 0, "Open airbrake mismatch"
        ab_bodies = grouped["flap + linkage"]

    shroud_bb = get_bb_mm(shroud_bodies[0])
    ab_bbs = [get_bb_mm(b) for b in ab_bodies]

    # 2. Merge rocket bodies into one solid (identical to prep_rocket_single.py)
    try:
        Combine.Merge(BodySelection.Create(all_bodies))
    except Exception:
        Combine.Merge(BodySelection.Create(all_bodies[0]), BodySelection.Create(all_bodies[1:]))

    merged_bodies = list(root.GetAllBodies())
    assert len(merged_bodies) == 1, "Rocket merge produced %d bodies" % len(merged_bodies)
    rocket_solid = merged_bodies[0]

    # 3. Create 3.0 m radius full cylinder enclosure
    cyl_res = CylinderBody.Create(
        Point.Create(X_INLET_M, 0.0, 0.0),
        Point.Create(X_OUTLET_M, 0.0, 0.0),
        Point.Create(X_OUTLET_M, R_ENC_M, 0.0),
        ExtrudeType.ForceIndependent
    )
    enclosure = cyl_res.CreatedBodies[0]

    # 4. Subtract merged rocket from enclosure
    opts = MakeSolidsOptions()
    opts.KeepCutter = False
    Combine.Intersect(BodySelection.Create(enclosure), BodySelection.Create(rocket_solid), opts)

    enclosure = None
    scraps = []
    for b in list(root.GetAllBodies()):
        bb = get_bb_mm(b)
        if bb[0] < -5000.0 and bb[1] > 20000.0:
            enclosure = b
        else:
            scraps.append(b)
    assert enclosure is not None, "Fluid enclosure not found after rocket subtraction"
    if scraps:
        Delete.Execute(BodySelection.Create(scraps))

    # 5. Cut Z >= 0 half-space to create Z <= 0 symmetry domain
    cut_res = BlockBody.Create(
        Point.Create(X_INLET_M - 1.0, -(R_ENC_M + 1.0), 0.0),
        Point.Create(X_OUTLET_M + 1.0, (R_ENC_M + 1.0), R_ENC_M + 1.0),
        ExtrudeType.ForceIndependent
    )
    half_cutter = cut_res.CreatedBodies[0]
    Combine.Intersect(BodySelection.Create(enclosure), BodySelection.Create(half_cutter), opts)

    fluid_half = None
    scraps = []
    for b in list(root.GetAllBodies()):
        bb = get_bb_mm(b)
        if bb[0] < -5000.0 and bb[1] > 20000.0 and bb[4] < -2500.0 and bb[5] < 5.0:
            fluid_half = b
        else:
            scraps.append(b)
    assert fluid_half is not None, "Half-cylinder fluid body not found after symmetry split"
    if scraps:
        Delete.Execute(BodySelection.Create(scraps))

    fluid_half.SetName("enclosure")

    # 6. Classify every face into 11 mutually exclusive buckets (identical to prep_rocket_single.py)
    buckets = dict((k, []) for k in NS_ORDER)
    unassigned = []

    for f in fluid_half.Faces:
        geom = f.Shape.Geometry
        fbb = get_bb_mm(f)
        x0, x1, y0, y1, z0, z1 = fbb
        rmax = face_rmax_mm(f)

        if isinstance(geom, Plane) and x1 < (X_INLET_M * 1000.0 + 10.0):
            buckets["inlet"].append(f)
        elif isinstance(geom, Plane) and x0 > (X_OUTLET_M * 1000.0 - 10.0):
            buckets["outlet"].append(f)
        elif isinstance(geom, Cylinder) and (geom.Radius * 1000.0) > 2000.0:
            buckets["walls"].append(f)
        elif isinstance(geom, Plane) and abs(z0) < 1.0 and abs(z1) < 1.0 and (x1 - x0) > 10000.0:
            buckets["symmetry-plane"].append(f)
        elif x1 <= X_NOSE_END_MM + 1.0:
            buckets["nosecone"].append(f)
        elif bb_inside(fbb, shroud_bb, tol=1.5) and not is_coaxial_body_cyl(f):
            buckets["shroud"].append(f)
        elif (not (is_coaxial_body_cyl(f) and (x0 < 1300.0 or x1 > 1600.0))) and (
            any(bb_inside(fbb, abb, tol=1.5) for abb in ab_bbs) or
            (x0 >= X_BAY_START_MM - 1.5 and x1 <= X_BAY_END_MM + 1.5)
        ):
            buckets["airbrakes"].append(f)
        elif x1 <= X_BAY_START_MM + 2.0:
            buckets["ubt"].append(f)
        elif x0 >= X_BAY_END_MM - 2.0 and rmax > R_BODY_MM + 1.2:
            buckets["fins"].append(f)
        elif (isinstance(geom, Plane) and x0 >= X_BASE_AFT_MM - 1.0) or (x0 >= 2880.0 and rmax < 65.0):
            buckets["base"].append(f)
        elif (x0 >= X_BAY_END_MM - 2.0 or (is_coaxial_body_cyl(f) and x0 >= X_BAY_START_MM - 2.0 and x1 > X_BAY_END_MM + 10.0)) and rmax <= R_BODY_MM + 1.2:
            buckets["lbt"].append(f)
        else:
            unassigned.append((type(geom).__name__, fbb, rmax))

    if unassigned:
        raise Exception("%d unassigned faces: %s" % (len(unassigned), str(unassigned[0])))

    for k in NS_ORDER:
        assert len(buckets[k]) > 0, "Named Selection '%s' is empty" % k
        create_ns(buckets[k], k)

    # 7. Export PMDB
    out_pmdb = os.path.join(OUT_DIR, model_name + ".pmdb")
    if os.path.exists(out_pmdb):
        os.remove(out_pmdb)
    DocumentSave.Execute(out_pmdb, ExportOptions.Create())

    return dict((k, len(buckets[k])) for k in NS_ORDER)


# --- BATCH RUNNER ---
xt_files = sorted(
    [f for f in os.listdir(IN_DIR) if f.lower().endswith(".x_t")],
    key=sort_key
)
print("=== STARTING BATCH PREP: %d FILES ===" % len(xt_files))

t0_all = time.time()
passed = []
failed = []
log_lines = ["config,status," + ",".join(NS_ORDER) + ",elapsed_s,error"]

for idx, fname in enumerate(xt_files, 1):
    model_name = os.path.splitext(fname)[0]
    xt_path = os.path.join(IN_DIR, fname)
    out_pmdb = os.path.join(OUT_DIR, model_name + ".pmdb")

    if SKIP_EXISTING and os.path.exists(out_pmdb):
        print("[%2d/%d] SKIP  %s (exists)" % (idx, len(xt_files), model_name))
        continue

    t0 = time.time()
    try:
        counts = process_one(xt_path, model_name)
        dt = time.time() - t0
        passed.append(model_name)
        count_str = ",".join(str(counts[k]) for k in NS_ORDER)
        log_lines.append("%s,OK,%s,%.1f," % (model_name, count_str, dt))
        print("[%2d/%d] OK    %-12s (ab=%2d shroud=%2d base=%d lbt=%d) %.1fs" % (
            idx, len(xt_files), model_name,
            counts["airbrakes"], counts["shroud"], counts["base"], counts["lbt"], dt
        ))
    except Exception as e:
        dt = time.time() - t0
        err_msg = str(e).replace(",", ";").replace("\n", " ")
        failed.append((model_name, err_msg))
        zeros = ",".join(["0"] * len(NS_ORDER))
        log_lines.append("%s,FAIL,%s,%.1f,%s" % (model_name, zeros, dt, err_msg))
        print("[%2d/%d] FAIL  %-12s -> %s" % (idx, len(xt_files), model_name, err_msg))
        if idx == 1:
            print("Aborting early on file 1.")
            break

File.ResetProject()

with open(LOG_CSV, "w") as fp:
    fp.write("\n".join(log_lines) + "\n")

total_dt = time.time() - t0_all
print("=== BATCH COMPLETE: %d PASSED, %d FAILED (%.1fs) ===" % (len(passed), len(failed), total_dt))
if failed:
    print("FAILED CONFIGS:")
    for name, msg in failed:
        print("  %s : %s" % (name, msg))
print("Log saved -> %s" % LOG_CSV)