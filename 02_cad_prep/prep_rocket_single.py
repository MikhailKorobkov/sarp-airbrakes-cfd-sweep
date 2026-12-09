# Python Script, API Version = V261
import math
import os

# --- SETTINGS ---
OUT_DIR = r"C:\airbrakes_CFD\PMDB_exports"
X_INLET_M = -6.0
X_OUTLET_M = 22.92094
R_ENC_M = 3.0
R_BODY_MM = 78.232
X_NOSE_END_MM = 609.54
X_BAY_START_MM = 1371.54
X_BAY_END_MM = 1523.94
X_BASE_AFT_MM = 2920.94

if not os.path.exists(OUT_DIR):
    os.makedirs(OUT_DIR)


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


root = GetRootPart()
model_name = root.GetName()
print("=== PREPARING: %s ===" % model_name)

# 1. Validate body inventory before merging
all_bodies = list(root.GetAllBodies())
rocket_core = [b for b in all_bodies if b.GetName() == "rocket body solid"]
slant_shroud = [b for b in all_bodies if b.GetName() == "slant shroud"]
pointed_shroud = [b for b in all_bodies if b.GetName() == "pointed shroud"]
closed_ab = [b for b in all_bodies if b.GetName() == "closed airbrakes"]
open_ab = [b for b in all_bodies if b.GetName() == "flap + linkage"]

assert len(rocket_core) == 1, "Expected 1 rocket body solid, found %d" % len(rocket_core)

is_slant = model_name.lower().startswith("slant_")
is_pointed = model_name.lower().startswith("pointed_")
is_zero = model_name.endswith("_0")

if is_slant:
    assert len(slant_shroud) == 1 and len(pointed_shroud) == 0, "Shroud mismatch in %s" % model_name
    shroud_bodies = slant_shroud
elif is_pointed:
    assert len(pointed_shroud) == 1 and len(slant_shroud) == 0, "Shroud mismatch in %s" % model_name
    shroud_bodies = pointed_shroud
else:
    shroud_bodies = slant_shroud + pointed_shroud
    assert len(shroud_bodies) == 1, "Unexpected shroud count in %s" % model_name

if is_zero:
    assert len(closed_ab) == 1 and len(open_ab) == 0, "Zero-deg airbrake mismatch in %s" % model_name
    ab_bodies = closed_ab
else:
    assert len(open_ab) == 4 and len(closed_ab) == 0, "Open airbrake mismatch in %s" % model_name
    ab_bodies = open_ab

# Save pre-combine bounding boxes (mm)
shroud_bb = get_bb_mm(shroud_bodies[0])
ab_bbs = [get_bb_mm(b) for b in ab_bodies]

# 2. Merge rocket bodies into one solid
try:
    Combine.Merge(BodySelection.Create(all_bodies))
except Exception:
    Combine.Merge(BodySelection.Create(all_bodies[0]), BodySelection.Create(all_bodies[1:]))

merged_bodies = list(root.GetAllBodies())
assert len(merged_bodies) == 1, "Rocket merge produced %d bodies instead of 1" % len(merged_bodies)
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

# Keep only the main fluid cylinder; delete rocket scraps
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

# 6. Classify every single face into 11 mutually exclusive buckets
buckets = {
    "inlet": [],
    "outlet": [],
    "walls": [],
    "symmetry-plane": [],
    "nosecone": [],
    "shroud": [],
    "airbrakes": [],
    "ubt": [],
    "fins": [],
    "base": [],
    "lbt": [],
}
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

print("--- FACE CLASSIFICATION SUMMARY ---")
for k in ("inlet", "outlet", "walls", "symmetry-plane", "nosecone", "shroud", "airbrakes", "ubt", "fins", "base", "lbt"):
    print("  %-15s : %d faces" % (k, len(buckets[k])))

if unassigned:
    print("UNASSIGNED FACES:")
    for item in unassigned:
        print("  ", item)
    raise Exception("%d unassigned faces in %s" % (len(unassigned), model_name))

for k, flist in buckets.items():
    assert len(flist) > 0, "Named Selection '%s' is empty in %s!" % (k, model_name)
    create_ns(flist, k)

# 7. Export PMDB
out_pmdb = os.path.join(OUT_DIR, model_name + ".pmdb")
if os.path.exists(out_pmdb):
    os.remove(out_pmdb)
DocumentSave.Execute(out_pmdb, ExportOptions.Create())
print("SUCCESS -> Saved %s" % out_pmdb)