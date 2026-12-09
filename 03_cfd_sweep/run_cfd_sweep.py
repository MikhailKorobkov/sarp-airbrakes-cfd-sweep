import argparse
import csv
import ctypes
import re
import shutil
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

# ========================== DEFAULTS ==========================
FLUENT_EXE = Path(r"D:\ANSYS Inc\v261\fluent\ntbin\win64\fluent.exe")
PMDB_DIR = Path(r"C:\airbrakes_CFD\PMDB_exports")
DEFAULT_WFT = Path(r"C:\airbrakes_CFD\templates\rocket_master.wft")
DEFAULT_SET = Path(r"C:\airbrakes_CFD\templates\M07_SL_SST_CurvCorr.set")
DEFAULT_VIEWS = Path(r"C:\airbrakes_CFD\templates\cfd_views.vw")
DEFAULT_OUT = Path(r"D:\airbrakes_CFD_runs_M07_SL_CurvCorr")

ACTIVE_PROCS = 4           # Used when you are at the PC or gaming (leaves 2 full cores free)
IDLE_PROCS = 6             # Used automatically when AFK
MESH_PROCS = 4             # Locked for Stage A meshing so every mesh is deterministic (matches GUI)
RENDER_PROCS = 2           # Lightweight Fluent pass for off-screen PNG renders
IDLE_MINUTES = 10.0        # Minutes of no mouse/keyboard input to count as AFK
ACTIVE_APPS = {}            # Always force ACTIVE_PROCS if any of these are running (lowercase)


WARMUP_ITERS = 30          # Stage 1: First Order Upwind + damped explicit relaxation
RETRY_WARMUP_ITERS = 60    # Extended Stage 1 warmup used automatically if a solve diverges once
MAIN_ITERS = 320           # Stage 2: Second Order Upwind (auto-stops via cd-converged)
MEAN_WINDOW = 30           # Trailing iterations averaged for oscillation-resistant Cd reporting
MIN_FREE_GB = 5.0          # Pause sweep cleanly if output drive drops below this free space
CLEAN_FM_SCRATCH = True    # Deletes temporary FM_* meshing folders, keeps full .msh/.cas/.dat

# Stage 1 damped warmup -> Stage 2 converged cruise (Attempt 1)
STAGE1_RELAX = {"temperature": 0.50, "density": 0.50}
STAGE2_RELAX = {"temperature": 0.75, "density": 0.50}
STAGE1_PV = (0.35, 0.35)      # (momentum, pressure) explicit relaxation
STAGE2_PV = (0.45, 0.45)
STAGE1_TS_FACTOR = 0.25       # Auto pseudo-time scale factor (Stage 1)
STAGE2_TS_FACTOR = 0.35       # Auto pseudo-time scale factor (Stage 2)

# Heavy-damping fallback profile used automatically on Attempt 2 if Attempt 1 diverges
RETRY_STAGE1_RELAX = {"temperature": 0.40, "density": 0.35}
RETRY_STAGE2_RELAX = {"temperature": 0.60, "density": 0.40}
RETRY_STAGE1_PV = (0.25, 0.25)
RETRY_STAGE2_PV = (0.30, 0.30)
RETRY_STAGE1_TS_FACTOR = 0.15
RETRY_STAGE2_TS_FACTOR = 0.20
RETRY_HOTR_FACTOR = 0.25

# Off-screen Fluent render settings (Stage D)
RENDER_WIDTH = 1920
RENDER_HEIGHT = 1080
PATHLINE_SKIP = 160        # Matches your tuned value from render_template.jou
ROCKET_WALLS = "airbrakes base fins lbt nosecone shroud ubt"
RENDER_TARGETS = [
    ("auto-mach-sym", "view-full", "mach_sym_full.png"),
    ("auto-mach-sym", "view-zoom", "mach_sym_zoom.png"),
    ("auto-cp-sym", "view-zoom", "cp_sym_zoom.png"),
    ("auto-mach-flap-upper", "view-flap-upper", "mach_flap_upper.png"),
    ("auto-cp-flap-upper", "view-flap-upper", "cp_flap_upper.png"),
    ("auto-mach-flap-lower", "view-flap-lower", "mach_flap_lower.png"),
    ("auto-cp-flap-lower", "view-flap-lower", "cp_flap_lower.png"),
    ("auto-mach-xslice-ab", "view-xslice-ab", "mach_xslice_ab.png"),
    ("auto-scene-hero", "view-iso3d", "hero_3d_pathlines.png"),
    ("auto-yplus-walls", "view-iso3d", "yplus_3d.png"),
]

REPORT_FILES = [
    "mach-walls-max-rfile",
    "yplus-max-rfile",
    "yplus-avg-rfile",
    "cd-shroud-rfile",
    "cd-fins-rfile",
    "cd-airbrakes-rfile",
    "cd-base-rfile",
    "cd-total-rfile",
]

CSV_COLUMNS = [
    "config",
    "status",
    "converged",
    "procs_used",
    "cells",
    "min_ortho_quality",
    "final_iter",
    "cd_total",
    "cd_total_mean30",
    "cd_total_std30",
    "cd_airbrakes",
    "cd_airbrakes_mean30",
    "cd_fins",
    "cd_shroud",
    "cd_base",
    "yplus_avg",
    "yplus_max",
    "mach_walls_max",
    "mass_inlet_kg_s",
    "mass_net_kg_s",
    "mass_imbalance_pct",
    "mesh_min",
    "solve_min",
    "total_min",
    "warnings",
    "timestamp",
]

BELOW_NORMAL_PRIORITY_CLASS = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
ITER_LINE_RE = re.compile(r"^\s*(\d+)\s+[+-]?\d+\.\d+e[+-]\d+")
RESIDUAL_LINE_RE = re.compile(
    r"^\s*(\d+)"
    r"\s+([+-]?\d+\.\d+e[+-]\d+)"
    r"\s+([+-]?\d+\.\d+e[+-]\d+)"
    r"\s+([+-]?\d+\.\d+e[+-]\d+)"
    r"\s+([+-]?\d+\.\d+e[+-]\d+)"
    r"\s+([+-]?\d+\.\d+e[+-]\d+)"
    r"\s+([+-]?\d+\.\d+e[+-]\d+)"
    r"\s+([+-]?\d+\.\d+e[+-]\d+)"
)


# ========================== SYSTEM IDLE / GAME DETECTION ==========================
def get_idle_minutes() -> float:
    """Return minutes since last mouse or keyboard input on Windows."""
    if sys.platform != "win32":
        return 0.0
    try:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        tick_now = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
        elapsed_ms = (tick_now - lii.dwTime) & 0xFFFFFFFF
        return elapsed_ms / 60000.0
    except Exception:
        return 0.0


def find_running_active_apps() -> list[str]:
    """Return any processes from ACTIVE_APPS currently running on Windows."""
    if sys.platform != "win32" or not ACTIVE_APPS:
        return []
    try:
        out = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"],
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        found = set()
        for row in csv.reader(out.splitlines()):
            if row:
                name = row[0].strip().lower()
                if name in ACTIVE_APPS:
                    found.add(name)
        return sorted(found)
    except Exception:
        return []


def choose_procs(fixed_procs, active_procs: int, idle_procs: int, idle_minutes: float) -> tuple[int, str]:
    """Select MPI core count before starting a mesh or solve stage."""
    if fixed_procs is not None:
        return fixed_procs, f"fixed --procs {fixed_procs}"

    running_apps = find_running_active_apps()
    if running_apps:
        return active_procs, f"active app detected ({', '.join(running_apps)})"

    idle_min = get_idle_minutes()
    if idle_min >= idle_minutes:
        return idle_procs, f"PC idle for {idle_min:.1f} min (>= {idle_minutes:.0f} min)"
    return active_procs, f"PC active (idle {idle_min:.1f} min < {idle_minutes:.0f} min)"


# ========================== HELPERS ==========================
def natural_sort_key(path: Path):
    m = re.match(r"([A-Za-z_]+?)(\d+)$", path.stem)
    if m:
        return (m.group(1).lower(), int(m.group(2)))
    return (path.stem.lower(), 0)


def parse_config_name(cfg: str):
    """Parse 'Pointed_45' -> ('Pointed', 45.0)."""
    m = re.match(r"^([A-Za-z]+)[_-]?(\d+(?:\.\d+)?)$", cfg.strip())
    if m:
        return m.group(1), float(m.group(2))
    return cfg, None


def safe_float(val):
    try:
        if val is None or str(val).strip() == "":
            return None
        return float(val)
    except (ValueError, TypeError):
        return None


def check_free_space_gb(path: Path) -> float:
    usage = shutil.disk_usage(path)
    return usage.free / (1024 ** 3)


def run_fluent(args, cwd: Path, log_path: Path, echo_keywords=(), echo_every_n_iters=0):
    """Launch Fluent headless at Below Normal priority and stream output to log_path."""
    creationflags = BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0
    cmd = [str(FLUENT_EXE)] + args

    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        creationflags=creationflags,
    )

    try:
        with open(log_path, "w", encoding="utf-8", errors="replace") as logf:
            for line in proc.stdout:
                logf.write(line)
                logf.flush()
                stripped = line.strip()
                if not stripped:
                    continue
                if any(k in stripped for k in echo_keywords):
                    print(f"    | {stripped}")
                elif echo_every_n_iters > 0:
                    m = ITER_LINE_RE.match(line)
                    if m and int(m.group(1)) % echo_every_n_iters == 0:
                        print(f"    | {stripped}")
        rc = proc.wait()
    except KeyboardInterrupt:
        print("\n[!] Interrupt received — terminating active Fluent process tree...")
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        raise
    return rc


def write_mesh_scripts(wft_file: Path, pmdb_path: Path, run_dir: Path, msh_path: Path):
    driver_py = run_dir / "mesh_driver.py"
    mesh_jou = run_dir / "mesh.jou"

    driver_code = (
        f'workflow.LoadWorkflow(FilePath=r"{wft_file.as_posix()}")\n'
        'imp = workflow.TaskObject["Import Geometry"]\n'
        'try:\n'
        '    saved_unit = imp.Arguments.getState().get("LengthUnit", "m")\n'
        'except Exception:\n'
        '    saved_unit = "m"\n'
        'try:\n'
        '    if getattr(imp, "State", "") == "Executed":\n'
        '        imp.Revert()\n'
        'except Exception:\n'
        '    pass\n'
        f'imp.Arguments.setState({{"FileName": r"{pmdb_path.as_posix()}", "LengthUnit": saved_unit}})\n'
        'try:\n'
        '    target = workflow.TaskObject["Improve Volume Mesh"]\n'
        'except Exception:\n'
        '    target = workflow.TaskObject["Generate the Volume Mesh"]\n'
        'target.ExecuteUpstreamNonExecutedAndThisTask()\n'
    )
    driver_py.write_text(driver_code, encoding="utf-8")

    jou_lines = [
        "/file/confirm-overwrite? no",
        f'(%py-exec "exec(open(r\'{driver_py.as_posix()}\').read())")',
        f'/file/write-mesh "{msh_path.as_posix()}"',
        "/exit",
        "yes",
    ]
    mesh_jou.write_text("\n".join(jou_lines) + "\n", encoding="utf-8")
    return mesh_jou


def write_solve_journal(
    set_file: Path,
    run_dir: Path,
    msh_path: Path,
    cas_path: Path,
    warmup_iters: int = WARMUP_ITERS,
    damped_relax: bool = True,
    retry_mode: bool = False,
):
    solve_jou = run_dir / "solve.jou"
    s1_relax = RETRY_STAGE1_RELAX if retry_mode else STAGE1_RELAX
    s2_relax = RETRY_STAGE2_RELAX if retry_mode else STAGE2_RELAX
    s1_mom, s1_pres = RETRY_STAGE1_PV if retry_mode else STAGE1_PV
    s2_mom, s2_pres = RETRY_STAGE2_PV if retry_mode else STAGE2_PV
    s1_ts = RETRY_STAGE1_TS_FACTOR if retry_mode else STAGE1_TS_FACTOR
    s2_ts = RETRY_STAGE2_TS_FACTOR if retry_mode else STAGE2_TS_FACTOR
    hotr_rf = RETRY_HOTR_FACTOR if retry_mode else 0.5

    lines = [
        "/file/set-batch-options no yes no",
        f'/file/read-case "{msh_path.as_posix()}"',
        "/mesh/check",
        f'/file/read-settings "{set_file.as_posix()}"',
    ]

    for rfile in REPORT_FILES:
        out_path = (run_dir / f"{rfile}.out").as_posix()
        lines.append(f'/solve/report-files/edit {rfile} file-name "{out_path}" q')

    # Hybrid Initialization wraps streamlines smoothly around 80-90 deg blades before iter 1
    lines.append("/solve/initialize/hyb-initialization")

    # Stage 1: First Order Upwind warmup (+ damped pseudo-time & coupled explicit relaxation)
    for var in ("density", "mom", "k", "omega", "temperature"):
        lines.append(f"/solve/set/discretization-scheme/{var} 0")
    if damped_relax:
        lines.append(f"/solve/set/pseudo-time-method/global-time-step-settings yes 1 {s1_ts}")
        lines.append(f"/solve/set/p-v-controls {s1_mom} {s1_pres}")
        for var, val in s1_relax.items():
            lines.append(f"/solve/set/pseudo-time-method/relaxation-factors/{var} {val}")
    lines.append(f"/solve/iterate {warmup_iters}")

    # Stage 2: Second Order Upwind + HOTR + Stage 2 pseudo-time controls to convergence
    for var in ("density", "mom", "k", "omega", "temperature"):
        lines.append(f"/solve/set/discretization-scheme/{var} 1")
    lines.append("/solve/set/high-order-term-relaxation/enable yes")
    lines.append(f"/solve/set/high-order-term-relaxation/options/relaxation-factor {hotr_rf}")
    if damped_relax:
        lines.append(f"/solve/set/pseudo-time-method/global-time-step-settings yes 1 {s2_ts}")
        lines.append(f"/solve/set/p-v-controls {s2_mom} {s2_pres}")
        for var, val in s2_relax.items():
            lines.append(f"/solve/set/pseudo-time-method/relaxation-factors/{var} {val}")
    lines.append(f"/solve/iterate {MAIN_ITERS}")

    lines.append(f'/file/write-case-data "{cas_path.as_posix()}"')
    lines.append("/report/fluxes/mass-flow yes no")
    lines.append("/exit")
    lines.append("yes")

    solve_jou.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return solve_jou


def write_render_journal(cas_path: Path, views_file: Path, renders_dir: Path):
    """Build pure-TUI Fluent 26.1 journal for off-screen (-gu -driver null) flow renders."""
    render_jou = renders_dir.parent / "render.jou"
    lines = [
        "/file/set-batch-options no yes no",
        f'/file/read-case-data "{cas_path.as_posix()}"',
        "/display/open-window 1",
        "/display/set-window 1",
        "/display/set/picture/driver png",
        "/display/set/picture/color-mode color",
        f"/display/set/picture/x-resolution {RENDER_WIDTH}",
        f"/display/set/picture/y-resolution {RENDER_HEIGHT}",
        f'/display/views/read-views "{views_file.as_posix()}"',
        # 1. Smooth Mach contour on symmetry-plane (locked 0 to 1.1)
        "/display/objects/create contour auto-mach-sym field mach-number "
        "surfaces-list symmetry-plane () "
        "range-option auto-range-off minimum 0 maximum 1.1 q q q",
        # 2. Smooth Pressure Coefficient contour on symmetry-plane (locked -0.8 to 1.0)
        "/display/objects/create contour auto-cp-sym field pressure-coefficient "
        "surfaces-list symmetry-plane () "
        "range-option auto-range-off minimum -0.8 maximum 1.0 q q q",
        # 3. 3D surface Pressure Coefficient on all 7 rocket walls (locked -0.8 to 1.0)
        f"/display/objects/create contour auto-cp-walls field pressure-coefficient "
        f"surfaces-list {ROCKET_WALLS} () "
        f"range-option auto-range-off minimum -0.8 maximum 1.0 q q q",
        # 4. 3D surface Wall Yplus on all 7 rocket walls (locked 0 to 100)
        f"/display/objects/create contour auto-yplus-walls field y-plus "
        f"surfaces-list {ROCKET_WALLS} () "
        f"range-option auto-range-off minimum 0 maximum 100 q q q",
        # 5. 3D Mach-colored ribbon pathlines from airbrakes + shroud (skip=160)
        f"/display/objects/create pathlines auto-pathlines-3d field mach-number "
        f"style-attribute style ribbon q skip {PATHLINE_SKIP} step 500 "
        f"surfaces-list airbrakes shroud () q",
        # 6. 3D Hero Scene combining surface Cp + 3D Mach ribbons
        "/display/objects/create scene auto-scene-hero "
        "graphics-objects add auto-cp-walls q add auto-pathlines-3d q q q",
        # 7. Per-flap meridional planes (45 deg from Z=0) + cross-stream slice at X=1.48 m
        "/surface/plane-surface plane-flap-upper three-points 0 0 0 1 0 0 0 1 -1 no",
        "/surface/plane-surface plane-flap-lower three-points 0 0 0 1 0 0 0 -1 -1 no",
        "/surface/plane-surface plane-xslice-ab yz-plane 1.48",
        # 8. Upper flap (+Y, -Z) Mach and Cp contours
        "/display/objects/create contour auto-mach-flap-upper field mach-number "
        "surfaces-list plane-flap-upper () "
        "range-option auto-range-off minimum 0 maximum 1.1 q q q",
        "/display/objects/create contour auto-cp-flap-upper field pressure-coefficient "
        "surfaces-list plane-flap-upper () "
        "range-option auto-range-off minimum -0.8 maximum 1.0 q q q",
        # 9. Lower flap (-Y, -Z) Mach and Cp contours
        "/display/objects/create contour auto-mach-flap-lower field mach-number "
        "surfaces-list plane-flap-lower () "
        "range-option auto-range-off minimum 0 maximum 1.1 q q q",
        "/display/objects/create contour auto-cp-flap-lower field pressure-coefficient "
        "surfaces-list plane-flap-lower () "
        "range-option auto-range-off minimum -0.8 maximum 1.0 q q q",
        # 10. Cross-stream Mach contour at airbrake station (both flaps visible)
        "/display/objects/create contour auto-mach-xslice-ab field mach-number "
        "surfaces-list plane-xslice-ab () "
        "range-option auto-range-off minimum 0 maximum 1.1 q q q",
    ]

    for obj_name, view_name, png_name in RENDER_TARGETS:
        out_png = (renders_dir / png_name).as_posix()
        lines.append(f"/display/objects/display {obj_name}")
        lines.append(f"/display/views/restore-view {view_name}")
        lines.append(f'/display/save-picture "{out_png}"')

    lines.append("/exit")
    lines.append("yes")

    render_jou.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return render_jou


def render_fluent_visuals(cfg: str, run_dir: Path, cas_path: Path, views_file: Path):
    """Run Stage D headless Fluent graphics pass (-gu -driver null) safely."""
    if not views_file.exists():
        print(f"[RENDER SKIP] Missing views file: {views_file}")
        return []

    renders_dir = run_dir / "renders"
    renders_dir.mkdir(parents=True, exist_ok=True)
    render_log = run_dir / "render.log"

    for _, _, png_name in RENDER_TARGETS:
        p = renders_dir / png_name
        if p.exists():
            p.unlink()

    render_jou = write_render_journal(cas_path, views_file, renders_dir)
    print(f"[RENDER] Generating {len(RENDER_TARGETS)} Fluent flow visuals (-gu -driver null)...")
    t_r0 = time.time()
    rc = run_fluent(
        ["3ddp", "-gu", "-driver", "null", f"-t{RENDER_PROCS}", "-i", str(render_jou)],
        cwd=run_dir,
        log_path=render_log,
        echo_keywords=("Error", "invalid command", "Writing ", "Saving "),
    )
    elapsed_s = time.time() - t_r0

    created = [
        renders_dir / png_name
        for _, _, png_name in RENDER_TARGETS
        if (renders_dir / png_name).exists() and (renders_dir / png_name).stat().st_size > 0
    ]
    if len(created) == len(RENDER_TARGETS):
        print(f"[RENDER] Saved {len(created)}/{len(RENDER_TARGETS)} PNGs in {elapsed_s:.1f}s -> {renders_dir}")
    else:
        print(
            f"[RENDER WARN] Created {len(created)}/{len(RENDER_TARGETS)} PNGs (rc={rc}, {elapsed_s:.1f}s). "
            f"Check {render_log}"
        )
    return created


def build_sweep_gifs(out_dir: Path, duration_ms: int = 450):
    """Stitch per-angle Fluent renders into 0->90 deg animated GIFs if Pillow is installed."""
    try:
        from PIL import Image
    except ImportError:
        return []

    plots_dir = out_dir / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)

    families = {}
    for sub in out_dir.iterdir():
        if not sub.is_dir():
            continue
        fam, ang = parse_config_name(sub.name)
        if ang is None:
            continue
        if (sub / "renders").is_dir():
            families.setdefault(fam, []).append((ang, sub / "renders"))
    for fam in families:
        families[fam].sort(key=lambda x: x[0])

    created_gifs = []
    gif_targets = [
        ("mach_sym_full.png", "mach_full"),
        ("mach_sym_zoom.png", "mach_zoom"),
        ("cp_sym_zoom.png", "cp_zoom"),
        ("mach_flap_upper.png", "mach_flap_upper"),
        ("cp_flap_upper.png", "cp_flap_upper"),
        ("mach_flap_lower.png", "mach_flap_lower"),
        ("mach_xslice_ab.png", "mach_xslice_ab"),
        ("hero_3d_pathlines.png", "hero_3d"),
    ]

    for fam, items in sorted(families.items()):
        if len(items) < 2:
            continue
        for png_name, tag in gif_targets:
            frame_paths = [rdir / png_name for _, rdir in items if (rdir / png_name).exists()]
            if len(frame_paths) < 2:
                continue
            frames = []
            for fp in frame_paths:
                with Image.open(fp) as im:
                    frames.append(im.convert("RGB").resize((960, 540), Image.Resampling.LANCZOS))
            gif_path = plots_dir / f"{fam}_{tag}_sweep.gif"
            durations = [duration_ms] * (len(frames) - 1) + [duration_ms * 3]
            frames[0].save(
                gif_path,
                save_all=True,
                append_images=frames[1:],
                duration=durations,
                loop=0,
                optimize=True,
            )
            created_gifs.append(gif_path)

    if created_gifs:
        print(f"[GIF] Updated {len(created_gifs)} sweep animation(s) in {plots_dir}")
    return created_gifs


def parse_mesh_metrics(mesh_log: Path):
    if not mesh_log.exists():
        return None, None
    text = mesh_log.read_text(encoding="utf-8", errors="replace")
    matches = re.findall(
        r"Overall Summary\s+\S+\s+\d+\s+([0-9.eE+-]+)\s+(\d+)", text
    )
    if matches:
        min_q, cells = matches[-1]
        return int(cells), float(min_q)
    return None, None


def parse_rfile_series(out_path: Path):
    """Return (iters_list, vals_list) from a Fluent .out report file."""
    if not out_path.exists():
        return [], []
    iters, vals = [], []
    for line in out_path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[0].isdigit():
            try:
                iters.append(int(parts[0]))
                vals.append(float(parts[1]))
            except ValueError:
                pass
    return iters, vals


def parse_rfile_stats(out_path: Path, window: int = MEAN_WINDOW):
    """Return (last_iter, last_val, mean_window, std_window) from a Fluent .out report file."""
    iters, vals = parse_rfile_series(out_path)
    if not vals:
        return None, None, None, None
    tail = vals[-window:]
    mean_v = statistics.mean(tail)
    std_v = statistics.stdev(tail) if len(tail) > 1 else 0.0
    return iters[-1], vals[-1], mean_v, std_v


def parse_residuals_from_log(solve_log: Path):
    """Parse residual histories and Stage 1->2 switch iteration from solve.log."""
    names = ("continuity", "x-velocity", "y-velocity", "z-velocity", "energy", "k", "omega")
    data = {n: [] for n in names}
    iters = []
    stage2_iter = None
    seen = set()

    if not solve_log.exists():
        return iters, data, stage2_iter

    for line in solve_log.read_text(encoding="utf-8", errors="replace").splitlines():
        m = RESIDUAL_LINE_RE.match(line)
        if not m:
            continue
        it = int(m.group(1))
        if it in seen:
            stage2_iter = it
            continue
        seen.add(it)
        iters.append(it)
        for idx, n in enumerate(names, 2):
            val = float(m.group(idx))
            data[n].append(max(val, 1e-16))
    return iters, data, stage2_iter


def parse_mass_flux(solve_log: Path):
    if not solve_log.exists():
        return None, None, None
    text = solve_log.read_text(encoding="utf-8", errors="replace")
    idx = text.rfind("Mass Flow Rate")
    if idx == -1:
        return None, None, None
    block = text[idx : idx + 1500]

    def grab(label):
        m = re.search(
            rf"^\s*{label}\s+([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)",
            block,
            re.MULTILINE,
        )
        return float(m.group(1)) if m else None

    m_in = grab("inlet")
    m_net = grab("Net")
    imb = (abs(m_net) / abs(m_in) * 100.0) if (m_net is not None and m_in) else None
    return m_in, m_net, imb


def analyze_solve_log(solve_log: Path):
    """Return (converged_bool, warning_flags_list, diverged_bool)."""
    if not solve_log.exists():
        return False, ["missing_solve_log"], False
    text = solve_log.read_text(encoding="utf-8", errors="replace")
    converged = "solution is converged" in text
    diverged = (
        "Divergence detected" in text
        or "floating point exception" in text
    )

    stage2_marker = "/solve/set/discretization-scheme/density 1"
    stage2_text = text.split(stage2_marker, 1)[1] if stage2_marker in text else text
    tail_text = "\n".join(text.splitlines()[-250:])

    flags = []
    if not converged:
        flags.append("max_iters_reached")
    if "temperature limited to" in tail_text:
        flags.append("temp_limited")
    if stage2_text.count("Stabilizing ") >= 3:
        flags.append("amg_stabilized")
    if "Error:" in text or "Failed to allocate" in text or diverged:
        flags.append("solver_error")
    return converged, flags, diverged


def update_summary_csv(csv_path: Path, row: dict):
    rows = []
    if csv_path.exists():
        with open(csv_path, "r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = [r for r in reader if r.get("config") != row["config"]]
    rows.append(row)
    rows.sort(key=lambda r: natural_sort_key(Path(r["config"] + ".pmdb")))

    tmp_path = csv_path.with_suffix(".csv.tmp")
    with open(tmp_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in CSV_COLUMNS})
    tmp_path.replace(csv_path)


def backfill_existing_row(cfg: str, run_dir: Path, csv_path: Path):
    """Ensure previously completed runs have the new mean30/std30/converged columns populated."""
    if not csv_path.exists():
        return None
    with open(csv_path, "r", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    target = next((r for r in rows if r.get("config") == cfg), None)
    if target is None:
        return None

    if not (target.get("cd_total_mean30") and target.get("converged")):
        _, _, cd_tot_m, cd_tot_s = parse_rfile_stats(run_dir / "cd-total-rfile.out")
        _, _, cd_ab_m, _ = parse_rfile_stats(run_dir / "cd-airbrakes-rfile.out")
        converged, _, _ = analyze_solve_log(run_dir / "solve.log")

        target["converged"] = "True" if converged else "False"
        if cd_tot_m is not None:
            target["cd_total_mean30"] = f"{cd_tot_m:.6f}"
            target["cd_total_std30"] = f"{cd_tot_s:.6f}"
        if cd_ab_m is not None:
            target["cd_airbrakes_mean30"] = f"{cd_ab_m:.6f}"
        update_summary_csv(csv_path, target)
    return target


# ========================== VISUALIZATIONS (MATPLOTLIB) ==========================
def _get_pyplot():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def plot_run_dashboard(cfg: str, run_dir: Path, row: dict):
    """Generate a 4-panel convergence & component drag dashboard PNG for a single run."""
    plt = _get_pyplot()

    solve_log = run_dir / "solve.log"
    res_iters, res_data, stage2_it = parse_residuals_from_log(solve_log)
    if stage2_it is None:
        stage2_it = WARMUP_ITERS

    it_tot, cd_tot = parse_rfile_series(run_dir / "cd-total-rfile.out")
    it_ab, cd_ab = parse_rfile_series(run_dir / "cd-airbrakes-rfile.out")
    it_yavg, yavg = parse_rfile_series(run_dir / "yplus-avg-rfile.out")
    it_ymax, ymax = parse_rfile_series(run_dir / "yplus-max-rfile.out")

    plt.rcParams.update({
        "figure.facecolor": "#0f172a",
        "axes.facecolor": "#1e293b",
        "axes.edgecolor": "#475569",
        "axes.labelcolor": "#e2e8f0",
        "text.color": "#f8fafc",
        "xtick.color": "#cbd5e1",
        "ytick.color": "#cbd5e1",
        "grid.color": "#334155",
        "grid.linestyle": "--",
        "grid.alpha": 0.6,
        "font.size": 9.5,
    })

    fig, axes = plt.subplots(2, 2, figsize=(14, 9), dpi=160)
    status = row.get("status", "UNKNOWN")
    conv_str = "CONVERGED" if str(row.get("converged", "")).lower() == "true" else "MAX ITERS"
    fig.suptitle(
        f"{cfg}  |  {status} ({conv_str})  |  $C_{{D,\\mathrm{{total}}}}$ = {row.get('cd_total', '—')}  |  "
        f"$C_{{D,\\mathrm{{airbrakes}}}}$ = {row.get('cd_airbrakes', '—')}",
        fontsize=13,
        fontweight="bold",
        y=0.98,
    )

    ax = axes[0, 0]
    res_colors = {
        "continuity": "#f87171",
        "x-velocity": "#38bdf8",
        "y-velocity": "#60a5fa",
        "z-velocity": "#818cf8",
        "energy": "#fbbf24",
        "k": "#34d399",
        "omega": "#c084fc",
    }
    if res_iters:
        for name, vals in res_data.items():
            ax.semilogy(res_iters, vals, label=name, color=res_colors[name], lw=1.4)
        ax.axvline(stage2_it, color="#facc15", ls=":", lw=1.2, label=f"2nd-Order switch (it {stage2_it})")
        ax.legend(loc="upper right", ncol=2, fontsize=7.5, frameon=True, facecolor="#0f172a", edgecolor="#475569")
    else:
        ax.text(0.5, 0.5, "No residual log data", ha="center", va="center", transform=ax.transAxes)
    ax.set_title("Scaled Residuals", fontweight="bold")
    ax.set_xlabel("Iteration")
    ax.set_ylabel("Residual")
    ax.grid(True, which="both")

    ax = axes[0, 1]
    if it_tot:
        ax.plot(it_tot, cd_tot, color="#38bdf8", lw=2.0, label="cd-total")
        if it_ab:
            ax.plot(it_ab, cd_ab, color="#fb7185", lw=1.8, label="cd-airbrakes")
        ax.axvline(stage2_it, color="#facc15", ls=":", lw=1.2, label=f"2nd-Order (it {stage2_it})")

        if len(it_tot) >= 5:
            win_start = it_tot[-min(MEAN_WINDOW, len(it_tot))]
            ax.axvspan(win_start, it_tot[-1], color="#38bdf8", alpha=0.14, label=f"Mean window (last {MEAN_WINDOW})")

        mean30 = safe_float(row.get("cd_total_mean30"))
        std30 = safe_float(row.get("cd_total_std30"))
        if mean30 is not None and std30 is not None:
            ax.axhline(mean30, color="#7dd3fc", ls="--", lw=1.0, alpha=0.8)
            ax.text(
                0.02, 0.06,
                f"Last {MEAN_WINDOW} iters: {mean30:.5f} ± {std30:.5f}",
                transform=ax.transAxes,
                fontsize=8.5,
                bbox=dict(boxstyle="round,pad=0.3", facecolor="#0f172a", edgecolor="#38bdf8", alpha=0.9),
            )
        ax.legend(loc="upper right", fontsize=8, frameon=True, facecolor="#0f172a", edgecolor="#475569")
    else:
        ax.text(0.5, 0.5, "No drag history data", ha="center", va="center", transform=ax.transAxes)
    ax.set_title("Drag Coefficient Convergence", fontweight="bold")
    ax.set_xlabel("Iteration")
    ax.set_ylabel("$C_D$")
    ax.grid(True)

    ax = axes[1, 0]
    cd_t = safe_float(row.get("cd_total")) or 0.0
    cd_a = safe_float(row.get("cd_airbrakes")) or 0.0
    cd_f = safe_float(row.get("cd_fins")) or 0.0
    cd_s = safe_float(row.get("cd_shroud")) or 0.0
    cd_b = safe_float(row.get("cd_base")) or 0.0
    cd_body = max(cd_t - (cd_a + cd_f + cd_s + cd_b), 0.0) if cd_t > 0 else 0.0

    labels = ["Airbrakes", "Body (Nose+UBT+LBT)", "Fins", "Base", "Shroud"]
    values = [cd_a, cd_body, cd_f, cd_b, cd_s]
    colors = ["#fb7185", "#38bdf8", "#a78bfa", "#fbbf24", "#34d399"]

    y_pos = list(range(len(labels)))
    bars = ax.barh(y_pos, values, color=colors, edgecolor="#0f172a", height=0.6)
    ax.set_yticks(y_pos)
    ax.set_yticklabels(labels)
    ax.invert_yaxis()
    max_v = max(values) if values else 1.0
    ax.set_xlim(0, max(max_v * 1.32, 0.05))
    for bar, val in zip(bars, values):
        pct = (val / cd_t * 100.0) if cd_t > 0 else 0.0
        ax.text(
            val + max_v * 0.02,
            bar.get_y() + bar.get_height() / 2,
            f"{val:.4f}  ({pct:.1f}%)",
            va="center",
            fontsize=8.5,
            color="#f8fafc",
        )
    ax.set_title("Final Component Drag Breakdown", fontweight="bold")
    ax.set_xlabel("Drag Coefficient ($C_D$)")
    ax.grid(True, axis="x")

    ax = axes[1, 1]
    if it_yavg:
        ax.plot(it_yavg, yavg, color="#34d399", lw=2.0, label="y+ avg")
        if it_ymax:
            ax2 = ax.twinx()
            ax2.plot(it_ymax, ymax, color="#f97316", lw=1.4, ls="--", alpha=0.85, label="y+ max (right)")
            ax2.set_ylabel("y+ max", color="#fdba74")
            ax2.tick_params(axis="y", colors="#fdba74")
            ax2.spines["right"].set_color("#475569")
            ax2.spines["top"].set_color("#475569")
        ax.axhspan(5, 30, color="#fbbf24", alpha=0.10, label="Buffer layer (5–30)")
        ax.legend(loc="upper left", fontsize=8, frameon=True, facecolor="#0f172a", edgecolor="#475569")

    cells_val = safe_float(row.get("cells"))
    cells_txt = f"{int(cells_val):,}" if cells_val else "—"
    qa_text = (
        f"Cells: {cells_txt}\n"
        f"Min Ortho Q: {row.get('min_ortho_quality', '—')}\n"
        f"Mass Imbal: {row.get('mass_imbalance_pct', '—')}%\n"
        f"Mach Walls: {row.get('mach_walls_max', '—')}\n"
        f"Final Iter: {row.get('final_iter', '—')}  (-t{row.get('procs_used', '?')})\n"
        f"Time: {row.get('total_min', '—')} min"
    )
    ax.text(
        0.98, 0.05, qa_text,
        transform=ax.transAxes,
        ha="right", va="bottom",
        fontsize=8.2,
        family="monospace",
        bbox=dict(boxstyle="round,pad=0.4", facecolor="#0f172a", edgecolor="#475569", alpha=0.92),
    )
    ax.set_title("Wall $y^+$ History & QA Summary", fontweight="bold")
    ax.set_xlabel("Iteration")
    ax.set_ylabel("y+ avg", color="#6ee7b7")
    ax.grid(True)

    fig.tight_layout(rect=[0, 0, 1, 0.94])
    out_png = run_dir / f"{cfg}_dashboard.png"
    fig.savefig(out_png, facecolor=fig.get_facecolor())
    plt.close(fig)
    return out_png


def plot_sweep_summaries(csv_path: Path, out_dir: Path):
    """Generate/update sweep-wide comparison plots in <out_dir>/plots/ from sweep_summary.csv."""
    if not csv_path.exists():
        return []

    with open(csv_path, "r", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    valid = [r for r in rows if r.get("status") != "FAILED" and safe_float(r.get("cd_total")) is not None]
    if not valid:
        return []

    plt = _get_pyplot()
    plots_dir = out_dir / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)

    plt.rcParams.update({
        "figure.facecolor": "#0f172a",
        "axes.facecolor": "#1e293b",
        "axes.edgecolor": "#475569",
        "axes.labelcolor": "#e2e8f0",
        "text.color": "#f8fafc",
        "xtick.color": "#cbd5e1",
        "ytick.color": "#cbd5e1",
        "grid.color": "#334155",
        "grid.linestyle": "--",
        "grid.alpha": 0.6,
        "font.size": 10,
    })

    families = {}
    for r in valid:
        fam, ang = parse_config_name(r["config"])
        if ang is None:
            continue
        r_copy = dict(r)
        r_copy["_angle"] = ang
        families.setdefault(fam, []).append(r_copy)
    for fam in families:
        families[fam].sort(key=lambda x: x["_angle"])

    palette = {"Pointed": "#38bdf8", "Slant": "#fb7185"}
    markers = {"Pointed": "o", "Slant": "s"}
    saved = []

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 5.8), dpi=160)
    fig.suptitle(
        f"Airbrake Sweep Performance  ({len(valid)} completed configs)",
        fontsize=13.5, fontweight="bold", y=0.98,
    )

    for fam, items in sorted(families.items()):
        color = palette.get(fam, "#34d399")
        marker = markers.get(fam, "^")
        angles = [x["_angle"] for x in items]
        cd_tot = [safe_float(x.get("cd_total_mean30")) or safe_float(x.get("cd_total")) for x in items]
        cd_std = [safe_float(x.get("cd_total_std30")) or 0.0 for x in items]
        cd_ab = [safe_float(x.get("cd_airbrakes_mean30")) or safe_float(x.get("cd_airbrakes")) for x in items]

        cd0 = next((c for a, c in zip(angles, cd_tot) if a == 0.0), None)
        delta_cd = [(c - cd0) if cd0 is not None else c for c in cd_tot]

        ax1.errorbar(
            angles, cd_tot, yerr=cd_std, color=color, marker=marker, ms=6.5, lw=2.2,
            capsize=3, label=f"{fam} (Total $C_D$)",
        )
        ax1.plot(angles, cd_ab, color=color, ls="--", lw=1.4, alpha=0.75, label=f"{fam} (Airbrakes only)")

        lbl2 = f"{fam} ($\\Delta C_D = C_D(\\theta) - C_D(0^\\circ)$)" if cd0 is not None else f"{fam} (Total $C_D$)"
        ax2.plot(angles, delta_cd, color=color, marker=marker, ms=6.5, lw=2.2, label=lbl2)

        for a, c, dc, item in zip(angles, cd_tot, delta_cd, items):
            if str(item.get("converged", "")).lower() == "false":
                ax1.scatter([a], [c], s=110, facecolors="none", edgecolors="#facc15", lw=1.8, zorder=5)
                ax2.scatter([a], [dc], s=110, facecolors="none", edgecolors="#facc15", lw=1.8, zorder=5)

    ax1.set_title("Total & Airbrake-Only Drag vs. Deployment Angle", fontweight="bold")
    ax1.set_xlabel("Deployment Angle (deg)")
    ax1.set_ylabel("Drag Coefficient ($C_D$)")
    ax1.grid(True)
    ax1.legend(frameon=True, facecolor="#0f172a", edgecolor="#475569", fontsize=8.5)

    ax2.set_title("Net Added Drag ($\\Delta C_D$) vs. Deployment Angle", fontweight="bold")
    ax2.set_xlabel("Deployment Angle (deg)")
    ax2.set_ylabel("$\\Delta C_D$")
    ax2.grid(True)
    ax2.legend(frameon=True, facecolor="#0f172a", edgecolor="#475569", fontsize=8.5)

    fig.tight_layout(rect=[0, 0, 1, 0.93])
    p1 = plots_dir / "sweep_cd_vs_angle.png"
    fig.savefig(p1, facecolor=fig.get_facecolor())
    plt.close(fig)
    saved.append(p1)

    fam_names = sorted(families.keys())
    ncols = max(len(fam_names), 1)
    fig, axes = plt.subplots(1, ncols, figsize=(7.2 * ncols, 5.5), dpi=160, sharey=True)
    if ncols == 1:
        axes = [axes]
    fig.suptitle("Drag Component Breakdown Across Deployment Angles", fontsize=13.5, fontweight="bold", y=0.98)

    comp_colors = [
        ("Airbrakes", "#fb7185"),
        ("Body (Nose+UBT+LBT)", "#38bdf8"),
        ("Fins", "#a78bfa"),
        ("Base", "#fbbf24"),
        ("Shroud", "#34d399"),
    ]

    for ax, fam in zip(axes, fam_names):
        items = families[fam]
        x_idx = list(range(len(items)))
        x_labels = [f"{int(it['_angle']) if it['_angle'].is_integer() else it['_angle']}°" for it in items]

        ab_vals, body_vals, fin_vals, base_vals, shroud_vals = [], [], [], [], []
        for it in items:
            ct = safe_float(it.get("cd_total")) or 0.0
            ca = safe_float(it.get("cd_airbrakes")) or 0.0
            cf = safe_float(it.get("cd_fins")) or 0.0
            cs = safe_float(it.get("cd_shroud")) or 0.0
            cb = safe_float(it.get("cd_base")) or 0.0
            cbody = max(ct - (ca + cf + cs + cb), 0.0)
            ab_vals.append(ca)
            body_vals.append(cbody)
            fin_vals.append(cf)
            base_vals.append(cb)
            shroud_vals.append(cs)

        stacks = [ab_vals, body_vals, fin_vals, base_vals, shroud_vals]
        bottoms = [0.0] * len(items)
        for (lbl, col), vals in zip(comp_colors, stacks):
            ax.bar(x_idx, vals, bottom=bottoms, color=col, edgecolor="#0f172a", width=0.68, label=lbl)
            bottoms = [b + v for b, v in zip(bottoms, vals)]

        ax.set_xticks(x_idx)
        ax.set_xticklabels(x_labels, rotation=45 if len(items) > 10 else 0, fontsize=8.5)
        ax.set_title(f"{fam} Configurations", fontweight="bold")
        ax.set_xlabel("Deployment Angle")
        ax.grid(True, axis="y")
        ax.legend(loc="upper left", frameon=True, facecolor="#0f172a", edgecolor="#475569", fontsize=8)

    axes[0].set_ylabel("Drag Coefficient ($C_D$)")
    fig.tight_layout(rect=[0, 0, 1, 0.93])
    p2 = plots_dir / "sweep_drag_breakdown.png"
    fig.savefig(p2, facecolor=fig.get_facecolor())
    plt.close(fig)
    saved.append(p2)

    fig, axes = plt.subplots(2, 2, figsize=(14, 8.5), dpi=160)
    fig.suptitle(f"Sweep QA & Health Monitor  ({len(valid)} configs)", fontsize=13.5, fontweight="bold", y=0.98)

    cfg_names = [r["config"] for r in valid]
    x = list(range(len(valid)))
    tick_fs = 7.0 if len(valid) > 16 else 8.5

    ax = axes[0, 0]
    ortho_vals = [safe_float(r.get("min_ortho_quality")) or 0.0 for r in valid]
    bar_cols = ["#f87171" if q < 0.08 else "#34d399" for q in ortho_vals]
    ax.bar(x, ortho_vals, color=bar_cols, edgecolor="#0f172a")
    ax.axhline(0.08, color="#f87171", ls="--", lw=1.2, label="Min gate (0.08)")
    ax.set_title("Minimum Orthogonal Quality", fontweight="bold")
    ax.set_ylabel("Min Ortho Quality")
    ax.set_xticks(x)
    ax.set_xticklabels(cfg_names, rotation=60, ha="right", fontsize=tick_fs)
    ax.legend(fontsize=8, frameon=True, facecolor="#0f172a", edgecolor="#475569")
    ax.grid(True, axis="y")

    ax = axes[0, 1]
    imb_vals = [safe_float(r.get("mass_imbalance_pct")) or 0.0 for r in valid]
    bar_cols = ["#f87171" if v > 0.1 else "#38bdf8" for v in imb_vals]
    ax.bar(x, imb_vals, color=bar_cols, edgecolor="#0f172a")
    ax.axhline(0.1, color="#f87171", ls="--", lw=1.2, label="Max gate (0.1%)")
    ax.set_title("Relative Mass Flow Imbalance (%)", fontweight="bold")
    ax.set_ylabel("Imbalance (%)")
    ax.set_xticks(x)
    ax.set_xticklabels(cfg_names, rotation=60, ha="right", fontsize=tick_fs)
    ax.legend(fontsize=8, frameon=True, facecolor="#0f172a", edgecolor="#475569")
    ax.grid(True, axis="y")

    ax = axes[1, 0]
    yp_vals = [safe_float(r.get("yplus_avg")) or 0.0 for r in valid]
    ax.bar(x, yp_vals, color="#a78bfa", edgecolor="#0f172a")
    ax.axhspan(5, 30, color="#fbbf24", alpha=0.12, label="Buffer layer (5–30)")
    ax.set_title("Area-Weighted Average Wall $y^+$", fontweight="bold")
    ax.set_ylabel("$y^+_{\\mathrm{avg}}$")
    ax.set_xticks(x)
    ax.set_xticklabels(cfg_names, rotation=60, ha="right", fontsize=tick_fs)
    ax.legend(fontsize=8, frameon=True, facecolor="#0f172a", edgecolor="#475569")
    ax.grid(True, axis="y")

    ax = axes[1, 1]
    t_vals = [safe_float(r.get("total_min")) or 0.0 for r in valid]
    p_cols = []
    for r in valid:
        p = str(r.get("procs_used", "")).strip()
        p_cols.append("#34d399" if p == "6" else ("#38bdf8" if p == "4" else "#fbbf24"))
    ax.bar(x, t_vals, color=p_cols, edgecolor="#0f172a")
    ax.set_title("Total Runtime per Config (Green=-t6, Blue=-t4)", fontweight="bold")
    ax.set_ylabel("Time (min)")
    ax.set_xticks(x)
    ax.set_xticklabels(cfg_names, rotation=60, ha="right", fontsize=tick_fs)
    ax.grid(True, axis="y")

    fig.tight_layout(rect=[0, 0, 1, 0.94])
    p3 = plots_dir / "sweep_qa_health.png"
    fig.savefig(p3, facecolor=fig.get_facecolor())
    plt.close(fig)
    saved.append(p3)

    return saved


def generate_plots_safely(cfg: str, run_dir: Path, row: dict, csv_path: Path, out_dir: Path):
    """Run Matplotlib plotting without ever letting a plot error fail a completed CFD run."""
    try:
        dash = plot_run_dashboard(cfg, run_dir, row)
        sweep_imgs = plot_sweep_summaries(csv_path, out_dir)
        print(f"[PLOT] Saved {dash.name} + {len(sweep_imgs)} sweep summary plots in {out_dir / 'plots'}")
    except Exception as exc:
        print(f"[PLOT WARN] Plotting skipped for {cfg}: {exc}")


# ========================== MAIN PIPELINE ==========================
def run_single_config(
    pmdb_path: Path,
    wft_file: Path,
    set_file: Path,
    views_file: Path,
    out_dir: Path,
    mesh_dir: Path,
    fixed_procs,
    active_procs: int,
    idle_procs: int,
    idle_minutes: float,
    force: bool,
    skip_mesh: bool,
    no_plots: bool,
    no_renders: bool,
    no_damped_warmup: bool,
    csv_path: Path,
) -> float | None:
    """Run one config; returns elapsed minutes if executed, or None if skipped."""
    cfg = pmdb_path.stem
    run_dir = out_dir / cfg
    run_dir.mkdir(parents=True, exist_ok=True)

    done_marker = run_dir / "DONE.ok"
    local_msh = run_dir / f"{cfg}.msh.h5"
    ext_msh = mesh_dir / cfg / f"{cfg}.msh.h5"
    cas_path = run_dir / f"{cfg}.cas.h5"
    dat_path = run_dir / f"{cfg}.dat.h5"
    mesh_log = run_dir / "mesh.log"
    ext_mesh_log = mesh_dir / cfg / "mesh.log"
    solve_log = run_dir / "solve.log"

    if done_marker.exists() and dat_path.exists() and not force:
        row = backfill_existing_row(cfg, run_dir, csv_path)
        dash_path = run_dir / f"{cfg}_dashboard.png"
        if not no_plots and row is not None and not dash_path.exists():
            generate_plots_safely(cfg, run_dir, row, csv_path, out_dir)
        if not no_renders and cas_path.exists():
            renders_dir = run_dir / "renders"
            missing_renders = any(not (renders_dir / png).exists() for _, _, png in RENDER_TARGETS)
            if missing_renders:
                render_fluent_visuals(cfg, run_dir, cas_path, views_file)
                build_sweep_gifs(out_dir)
        print(f"[SKIP] {cfg} (already completed — use --force to rerun)")
        return None

    free_gb = check_free_space_gb(out_dir)
    if free_gb < MIN_FREE_GB:
        raise SystemExit(
            f"[STOP] Low disk space on {out_dir} ({free_gb:.2f} GB free < {MIN_FREE_GB:.1f} GB). "
            "Free up space and re-run to resume."
        )

    mesh_procs = fixed_procs if fixed_procs is not None else MESH_PROCS
    mesh_reason = (
        f"fixed --procs {fixed_procs}"
        if fixed_procs is not None
        else f"deterministic meshing lock -t{MESH_PROCS}"
    )
    print(f"\n==================== {cfg} ====================")
    print(f"[CPU] Mesh using -t{mesh_procs} ({mesh_reason}) | Disk free: {free_gb:.1f} GB")
    t_start = time.time()
    mesh_min = 0.0
    solve_min = 0.0

    # ---------- STAGE A: HEADLESS MESHING ----------
    if skip_mesh and local_msh.exists() and local_msh.stat().st_size > 0:
        msh_to_use = local_msh
        log_to_parse = mesh_log
        print(f"[MESH] Reusing local {msh_to_use}")
    elif skip_mesh and ext_msh.exists() and ext_msh.stat().st_size > 0:
        msh_to_use = ext_msh
        log_to_parse = ext_mesh_log
        print(f"[MESH] Reusing external {msh_to_use}")
    else:
        msh_to_use = local_msh
        log_to_parse = mesh_log
        if local_msh.exists():
            local_msh.unlink()
        mesh_jou = write_mesh_scripts(wft_file, pmdb_path, run_dir, local_msh)
        print(f"[MESH] Launching Fluent Meshing (-t{mesh_procs}, {wft_file.name})...")
        t_m0 = time.time()
        rc = run_fluent(
            ["3ddp", "-meshing", "-g", f"-t{mesh_procs}", "-i", str(mesh_jou)],
            cwd=run_dir,
            log_path=mesh_log,
            echo_keywords=(
                "Surface Meshing of",
                "Surface Quality improvement",
                "cells were created",
                "Minimum Orthogonal Quality",
                "final minimum Orthogonal Quality",
                "Error",
            ),
        )
        mesh_min = (time.time() - t_m0) / 60.0

        if not local_msh.exists() or local_msh.stat().st_size == 0:
            raise RuntimeError(f"Meshing failed (rc={rc}) — {local_msh.name} not created. Check {mesh_log}")

        if CLEAN_FM_SCRATCH:
            for fm_dir in run_dir.glob("FM_*"):
                if fm_dir.is_dir():
                    shutil.rmtree(fm_dir, ignore_errors=True)

        print(f"[MESH] Done in {mesh_min:.2f} min -> {local_msh.name}")

    cells, min_q = parse_mesh_metrics(log_to_parse)
    if cells:
        print(f"[MESH] Summary: {cells:,} cells | min orthogonal quality = {min_q:.4f}")

    # Re-check idle/active state right before launching the solve stage
    procs, reason = choose_procs(fixed_procs, active_procs, idle_procs, idle_minutes)
    print(f"[CPU] Solve using -t{procs} ({reason})")

    # ---------- STAGE B: HEADLESS TWO-STAGE SOLVE (WITH 1 AUTO-RETRY ON DIVERGENCE) ----------
    retried = False
    for attempt, warmup in enumerate((WARMUP_ITERS, RETRY_WARMUP_ITERS), 1):
        for old_out in run_dir.glob("*-rfile*.out"):
            old_out.unlink()
        for old_res in (cas_path, dat_path, done_marker):
            if old_res.exists():
                old_res.unlink()

        use_damped = (not no_damped_warmup) or (attempt > 1)
        is_retry = attempt > 1
        solve_jou = write_solve_journal(
            set_file, run_dir, msh_to_use, cas_path,
            warmup_iters=warmup, damped_relax=use_damped, retry_mode=is_retry
        )
        tag = (
            ""
            if not is_retry
            else f" [RETRY heavy-damping: {warmup}-iter warmup, ts={RETRY_STAGE1_TS_FACTOR}/{RETRY_STAGE2_TS_FACTOR}]"
        )
        print(f"[SOLVE] Launching Fluent Solution (-t{procs}, {set_file.name}){tag}...")
        t_s0 = time.time()
        rc = run_fluent(
            ["3ddp", "-g", f"-t{procs}", "-i", str(solve_jou)],
            cwd=run_dir,
            log_path=solve_log,
            echo_keywords=(
                "iter  continuity",
                "solution is converged",
                "Calculation complete",
                "temperature limited",
                "Stabilizing ",
                "Divergence detected",
                "Error",
                "Failed to allocate",
            ),
            echo_every_n_iters=10,
        )
        solve_min += (time.time() - t_s0) / 60.0

        if dat_path.exists() and dat_path.stat().st_size > 0:
            break

        _, _, diverged = analyze_solve_log(solve_log)
        if attempt == 1 and diverged:
            retried = True
            print(
                f"[WARN] {cfg} diverged on Attempt 1 — retrying once with heavy damping "
                f"({RETRY_WARMUP_ITERS}-iter warmup, ts={RETRY_STAGE1_TS_FACTOR}/{RETRY_STAGE2_TS_FACTOR})..."
            )
            continue
        raise RuntimeError(f"Solve failed (rc={rc}) — {dat_path.name} not created. Check {solve_log}")

    # ---------- STAGE C: EXTRACT METRICS, LOG CSV & MATPLOTLIB PLOTS ----------
    rstats = {}
    final_iter = None
    for rf in REPORT_FILES:
        it, val, mean_v, std_v = parse_rfile_stats(run_dir / f"{rf}.out")
        rstats[rf] = (val, mean_v, std_v)
        if it is not None:
            final_iter = it

    m_in, m_net, imb_pct = parse_mass_flux(solve_log)
    converged, warn_flags, _ = analyze_solve_log(solve_log)
    if retried:
        warn_flags.append("retried_heavy_damping")
    if min_q is not None and min_q < 0.08:
        warn_flags.append("low_ortho_quality")
    if imb_pct is not None and imb_pct > 0.1:
        warn_flags.append("mass_imbalance_gt_0.1pct")
    if rstats["yplus-max-rfile"][0] and rstats["yplus-max-rfile"][0] > 1000:
        warn_flags.append("high_yplus_max")

    status = "OK" if not warn_flags else "CHECK_WARNINGS"
    total_min = (time.time() - t_start) / 60.0

    def fmt(val, spec):
        return format(val, spec) if val is not None else ""

    cd_tot_v, cd_tot_m, cd_tot_s = rstats["cd-total-rfile"]
    cd_ab_v, cd_ab_m, _ = rstats["cd-airbrakes-rfile"]

    row = {
        "config": cfg,
        "status": status,
        "converged": "True" if converged else "False",
        "procs_used": procs,
        "cells": cells or "",
        "min_ortho_quality": fmt(min_q, ".5f"),
        "final_iter": final_iter or "",
        "cd_total": fmt(cd_tot_v, ".6f"),
        "cd_total_mean30": fmt(cd_tot_m, ".6f"),
        "cd_total_std30": fmt(cd_tot_s, ".6f"),
        "cd_airbrakes": fmt(cd_ab_v, ".6f"),
        "cd_airbrakes_mean30": fmt(cd_ab_m, ".6f"),
        "cd_fins": fmt(rstats["cd-fins-rfile"][0], ".6f"),
        "cd_shroud": fmt(rstats["cd-shroud-rfile"][0], ".6f"),
        "cd_base": fmt(rstats["cd-base-rfile"][0], ".6f"),
        "yplus_avg": fmt(rstats["yplus-avg-rfile"][0], ".4f"),
        "yplus_max": fmt(rstats["yplus-max-rfile"][0], ".4f"),
        "mach_walls_max": fmt(rstats["mach-walls-max-rfile"][0], ".5f"),
        "mass_inlet_kg_s": fmt(m_in, ".4f"),
        "mass_net_kg_s": fmt(m_net, ".6e"),
        "mass_imbalance_pct": fmt(imb_pct, ".6f"),
        "mesh_min": f"{mesh_min:.2f}",
        "solve_min": f"{solve_min:.2f}",
        "total_min": f"{total_min:.2f}",
        "warnings": ";".join(warn_flags),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    update_summary_csv(csv_path, row)
    done_marker.write_text(f"{status}\n", encoding="utf-8")

    print(
        f"[DONE] {cfg} ({status}, conv={converged}, -t{procs}) | iter={final_iter} "
        f"| cd-total={row['cd_total']} (mean30={row['cd_total_mean30']} +/- {row['cd_total_std30']}) "
        f"| cd-ab={row['cd_airbrakes']} | y+avg={row['yplus_avg']} "
        f"| mass_imb={row['mass_imbalance_pct']}% | {total_min:.1f} min"
    )

    if not no_plots:
        generate_plots_safely(cfg, run_dir, row, csv_path, out_dir)

    # ---------- STAGE D: OFF-SCREEN FLUENT FLOW VISUALS & SWEEP GIFS ----------
    if not no_renders and cas_path.exists():
        try:
            render_fluent_visuals(cfg, run_dir, cas_path, views_file)
            build_sweep_gifs(out_dir)
        except Exception as exc:
            print(f"[RENDER WARN] Stage D failed for {cfg} (solve data unaffected): {exc}")

    return total_min


def regenerate_all_plots(out_dir: Path, csv_path: Path):
    """Regenerate per-run dashboards and sweep summary plots for all completed runs without running Fluent."""
    if not csv_path.exists():
        sys.exit(f"[ERROR] No summary CSV found at {csv_path}")
    with open(csv_path, "r", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    count = 0
    for r in rows:
        cfg = r.get("config")
        if not cfg or r.get("status") == "FAILED":
            continue
        run_dir = out_dir / cfg
        if not run_dir.exists():
            continue
        updated = backfill_existing_row(cfg, run_dir, csv_path) or r
        try:
            plot_run_dashboard(cfg, run_dir, updated)
            count += 1
        except Exception as exc:
            print(f"[PLOT WARN] Failed dashboard for {cfg}: {exc}")
    imgs = plot_sweep_summaries(csv_path, out_dir)
    build_sweep_gifs(out_dir)
    print(f"[PLOT] Regenerated {count} per-run dashboard(s) and {len(imgs)} sweep plot(s) in {out_dir / 'plots'}")


def run_render_only(out_dir: Path, views_file: Path, only_list, force: bool):
    """Render Fluent flow visuals for already-completed runs without re-solving."""
    if not views_file.exists():
        sys.exit(f"[ERROR] Missing views file: {views_file}")

    run_dirs = sorted(
        [d for d in out_dir.iterdir() if d.is_dir() and (d / f"{d.name}.cas.h5").exists()],
        key=natural_sort_key,
    )
    if only_list:
        wanted = {name.removesuffix(".pmdb").lower() for name in only_list}
        run_dirs = [d for d in run_dirs if d.name.lower() in wanted]

    if not run_dirs:
        sys.exit(f"[ERROR] No solved .cas.h5 runs found in {out_dir}")

    print(f"Rendering Fluent visuals for {len(run_dirs)} config(s) using {views_file.name}")
    for idx, rdir in enumerate(run_dirs, 1):
        cfg = rdir.name
        renders_dir = rdir / "renders"
        if not force and all((renders_dir / png).exists() for _, _, png in RENDER_TARGETS):
            print(f"[{idx}/{len(run_dirs)}] [SKIP] {cfg} renders already exist (use --force to re-render)")
            continue
        print(f"\n>>> [{idx}/{len(run_dirs)}] Rendering {cfg}")
        render_fluent_visuals(cfg, rdir, rdir / f"{cfg}.cas.h5", views_file)

    build_sweep_gifs(out_dir)


def main():
    parser = argparse.ArgumentParser(description="Headless Fluent 26.1 airbrake CFD sweep")
    parser.add_argument("--only", nargs="+", help="Run only specific config names (e.g. --only Slant_5 Slant_90)")
    parser.add_argument("--procs", type=int, default=None, help="Force fixed MPI processes (disables auto idle/active switching)")
    parser.add_argument("--active-procs", type=int, default=ACTIVE_PROCS, help=f"Cores when active/gaming (default: {ACTIVE_PROCS})")
    parser.add_argument("--idle-procs", type=int, default=IDLE_PROCS, help=f"Cores when PC is idle (default: {IDLE_PROCS})")
    parser.add_argument("--idle-min", type=float, default=IDLE_MINUTES, help=f"Idle minutes before switching to idle-procs (default: {IDLE_MINUTES})")
    parser.add_argument("--set", dest="set_file", type=Path, default=DEFAULT_SET, help="Solver .set template path")
    parser.add_argument("--wft", dest="wft_file", type=Path, default=DEFAULT_WFT, help="Meshing .wft template path")
    parser.add_argument("--views", dest="views_file", type=Path, default=DEFAULT_VIEWS, help="Saved Fluent .vw views file")
    parser.add_argument("--out", dest="out_dir", type=Path, default=DEFAULT_OUT, help="Output runs directory")
    parser.add_argument("--mesh-dir", type=Path, default=None, help="Existing runs folder to reuse .msh.h5 from with --skip-mesh")
    parser.add_argument("--force", action="store_true", help="Re-run configs (or re-render with --render-only)")
    parser.add_argument("--skip-mesh", action="store_true", help="Reuse existing .msh.h5 if present")
    parser.add_argument("--no-plots", action="store_true", help="Disable automatic Matplotlib plot generation")
    parser.add_argument("--no-renders", action="store_true", help="Disable automatic Stage D Fluent image renders")
    parser.add_argument("--no-damped-warmup", action="store_true", help="Skip lowered relaxation factors during Stage 1")
    parser.add_argument("--plots-only", action="store_true", help="Regenerate Matplotlib dashboards/plots/GIFs without running Fluent")
    parser.add_argument("--render-only", action="store_true", help="Run Stage D Fluent flow renders on completed runs without re-solving")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = args.out_dir / "sweep_summary.csv"

    if args.plots_only:
        regenerate_all_plots(args.out_dir, csv_path)
        return

    if args.render_only:
        if not FLUENT_EXE.exists():
            sys.exit(f"[ERROR] Missing Fluent exe: {FLUENT_EXE}")
        run_render_only(args.out_dir, args.views_file, args.only, args.force)
        return

    mesh_dir = args.mesh_dir or args.out_dir

    for label, p in [
        ("Fluent exe", FLUENT_EXE),
        ("PMDB folder", PMDB_DIR),
        ("Workflow template", args.wft_file),
        ("Settings template", args.set_file),
    ]:
        if not p.exists():
            sys.exit(f"[ERROR] Missing {label}: {p}")

    pmdb_files = sorted(PMDB_DIR.glob("*.pmdb"), key=natural_sort_key)
    if args.only:
        wanted = {name.removesuffix(".pmdb").lower() for name in args.only}
        pmdb_files = [p for p in pmdb_files if p.stem.lower() in wanted]

    if not pmdb_files:
        sys.exit("[ERROR] No matching .pmdb files found.")

    cpu_mode = f"fixed -t{args.procs}" if args.procs else f"auto (-t{args.active_procs} active / -t{args.idle_procs} idle >= {args.idle_min:.0f}m)"
    print(
        f"Queued {len(pmdb_files)} config(s) | cpu={cpu_mode} "
        f"| wft={args.wft_file.name} | set={args.set_file.name} | out={args.out_dir}"
    )

    completed_durations = []
    for idx, pmdb in enumerate(pmdb_files, 1):
        print(f"\n>>> [{idx}/{len(pmdb_files)}] Starting {pmdb.stem}")
        try:
            elapsed = run_single_config(
                pmdb, args.wft_file, args.set_file, args.views_file, args.out_dir, mesh_dir,
                args.procs, args.active_procs, args.idle_procs, args.idle_min,
                args.force, args.skip_mesh, args.no_plots, args.no_renders,
                args.no_damped_warmup, csv_path
            )
            if elapsed is not None:
                completed_durations.append(elapsed)
                remaining = len(pmdb_files) - idx
                if remaining > 0:
                    avg_m = statistics.mean(completed_durations)
                    eta_hr = (remaining * avg_m) / 60.0
                    print(
                        f"[PROGRESS] {idx}/{len(pmdb_files)} processed | "
                        f"session avg {avg_m:.1f} min/case | est remaining: ~{eta_hr:.1f} hr"
                    )
        except KeyboardInterrupt:
            print("\n[PAUSED] Sweep stopped by user. Re-run the same command to resume where you left off.")
            sys.exit(130)
        except Exception as exc:
            print(f"[FAIL] {pmdb.stem}: {exc}")
            update_summary_csv(
                csv_path,
                {
                    "config": pmdb.stem,
                    "status": "FAILED",
                    "converged": "False",
                    "warnings": str(exc)[:200],
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                },
            )

    print(f"\nAll queued runs finished. Master summary: {csv_path}")


if __name__ == "__main__":
    main()