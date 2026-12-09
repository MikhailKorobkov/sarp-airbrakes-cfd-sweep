# Airbrakes CAD-to-CFD Automated Pipeline (ANSYS Fluent 2026 R1)

End-to-end automated workflow for characterizing rocket airbrake aerodynamics from SolidWorks CAD export through headless ANSYS Fluent 2026 R1 meshing, compressible RANS solving, automated QA plotting, and 10-view off-screen flow rendering.

Validated across all **38 configurations** (`Pointed_0`–`Pointed_90` and `Slant_0`–`Slant_90` in `5°` deployment increments) at **Mach 0.70, Sea-Level ISA**, achieving **38/38 `OK`** with zero solver warnings and deterministic mesh quality.

---

## Mach 0.70 Sea-Level Unified Sweep — Key Results

| Metric | Validated Unified Dataset (`M07_SL_Unified`) |
| :--- | :--- |
| **Configurations** | **38 / 38 `OK`** (19 `Pointed` + 19 `Slant`, `0°`–`90°` in `5°` steps), **38 / 38 converged** |
| **Mesh Size** | `1.44M` cells stowed (`0°`) / `1.60M–1.65M` cells deployed (`5°–90°`), median `1.61M` |
| **Min Orthogonal Quality** | **`0.1081 – 0.1471`** (median `0.1295`, QA gate `≥ 0.08`) |
| **Wall $y^+$ (Area-Weighted Avg)** | **`9.33 – 12.62`** (median `11.65`) |
| **Relative Mass Imbalance** | Median **`0.00046%`**, max **`0.0163%`** (QA gate `≤ 0.10%`) |
| **Pointed Shroud $C_D$ (`0° → 90°`)** | **`0.3390 → 3.7237`** (net added $\Delta C_D = +3.3847$) |
| **Slant Shroud $C_D$ (`0° → 90°`)** | **`0.3365 → 3.7158`** (net added $\Delta C_D = +3.3793$) |
| **Total Compute Time** | `~16.5 hr` across 38 runs (median `24.0 min/case` on 6-core Ryzen 5 2600X) |

### Drag Performance & Component Breakdown

![Sweep Drag Performance vs Deployment Angle](results/M07_SL_Unified/plots/sweep_cd_vs_angle.png)

![Drag Component Breakdown](results/M07_SL_Unified/plots/sweep_drag_breakdown.png)

### Sweep-Wide Quality Assurance Monitor
---

## Animated Flow Sweeps (`0° → 90°`)

| View | Pointed Shroud (`0° → 90°`) | Slant Shroud (`0° → 90°`) |
| :--- | :---: | :---: |
| **Upper Flap 45° Meridional Mach** | ![Pointed Flap Mach](results/M07_SL_Unified/plots/Pointed_mach_flap_upper_sweep.gif) | ![Slant Flap Mach](results/M07_SL_Unified/plots/Slant_mach_flap_upper_sweep.gif) |
| **Cross-Stream Slice (`X = 1.48 m`) Mach** | ![Pointed Cross-Stream Mach](results/M07_SL_Unified/plots/Pointed_mach_xslice_ab_sweep.gif) | ![Slant Cross-Stream Mach](results/M07_SL_Unified/plots/Slant_mach_xslice_ab_sweep.gif) |
| **Symmetry Plane (`Z = 0`) Zoom Mach** | ![Pointed Symmetry Mach](results/M07_SL_Unified/plots/Pointed_mach_zoom_sweep.gif) | ![Slant Symmetry Mach](results/M07_SL_Unified/plots/Slant_mach_zoom_sweep.gif) |
| **3D Surface $C_p$ + Mach Pathlines** | ![Pointed 3D Hero](results/M07_SL_Unified/plots/Pointed_hero_3d_sweep.gif) | ![Slant 3D Hero](results/M07_SL_Unified/plots/Slant_hero_3d_sweep.gif) |



![Sweep QA and Health Monitor](results/M07_SL_Unified/plots/sweep_qa_health.png)

---

## How the End-to-End Pipeline Works

The workflow is split into three sequential phases so CAD geometry, fluid domain preparation, and CFD execution stay modular and reproducible:

### Phase 1 — SolidWorks Batch Export (`01_cad_export/`)
- **`export_all_configs.swp`** iterates through every airbrake deployment configuration (`0°`–`90°` in `5°` increments) for both the `Pointed` and `Slant` shroud assemblies in SolidWorks and exports clean solid geometry files ready for ANSYS Discovery/SpaceClaim.

### Phase 2 — Fluid Enclosure & Named-Selection Prep (`02_cad_prep/`)
- **`prep_rocket_single.py`** automates half-domain fluid enclosure creation (`Z ≤ 0`, `X ∈ [-6, 22.92] m`, `Y ∈ [-3, 3] m`, `Z ∈ [-3, 0] m`), boolean vehicle subtraction, symmetry-plane splitting, unit verification (`meters`), and Named Selection assignment, then exports a `.pmdb` mesh-ready model.
- **`batch_prep_pmdb.py`** and **`run_cli_wrapper.py`** drive `prep_rocket_single.py` headlessly across all 38 exported CAD configs to populate `PMDB_exports/`.
- **`geometry_inspection_read_script.dscript`** is a Discovery diagnostic helper used to inspect face counts, topology, and Named Selection integrity on individual models.

Every `.pmdb` must be exported in **meters** with these **11 exact Named Selections**:
`inlet`, `outlet`, `walls`, `symmetry-plane`, `nosecone`, `shroud`, `airbrakes`, `ubt`, `fins`, `base`, `lbt`.

### Phase 3 — Headless ANSYS Fluent 26.1 Sweep (`03_cfd_sweep/run_cfd_sweep.py`)
For each `.pmdb` in `PMDB_exports/`, `run_cfd_sweep.py` automatically executes four stages:

1. **Stage A — Deterministic Headless Meshing (`templates/rocket_master.wft`)**
   - Loads the Watertight Geometry workflow template, swaps the `Import Geometry` target to the active `.pmdb`, and executes through `Improve Volume Mesh`.
   - **Locked to `-t4` (`MESH_PROCS = 4`)** regardless of PC idle state so parallel mesh partitioning stays 100% deterministic (matching GUI runs and preventing thread-dependent low-quality cells in tight `10°` blade seams).
   - Key mesh settings: `2.0 mm` global min / local airbrake sizing, `3` cells per gap on `airbrakes`, `16 mm` box wake BOI (`X ∈ [0.8, 6.5] m`), `10` prism boundary layers (`last-ratio`, `0.05 mm` first height), `ModifyAtInvalidNormals = no`, and `20` volume quality improvement iterations targeting `≥ 0.15` orthogonal quality.
   - Automatically deletes temporary `FM_*` scratch folders (`CLEAN_FM_SCRATCH = True`) while keeping `<config>.msh.h5`.

2. **Stage B — Two-Stage Compressible Solve + Escalating Auto-Retry (`templates/M07_SL_SST_CurvCorr.set`)**
   - **Physics:** Steady, pressure-based Coupled pseudo-transient RANS, ideal-gas compressible air, SST $k$-$\omega$ turbulence with **Curvature Correction**, Mach `0.70` Sea-Level ISA (`pressure-far-field` boundaries, half-model reference area so reported $C_D$ equals full-vehicle $C_D$).
   - **Hybrid Initialization:** Runs 10 Laplace potential-flow sweeps (`/solve/initialize/hyb-initialization`) so streamlines wrap smoothly around `80°–90°` blades before iteration 1.
   - **Stage 1 (Warmup — 30 iters):** First-Order Upwind across all equations with damped pseudo-time controls (`Auto Time Scale Factor = 0.25`, explicit `momentum/pressure = 0.35 / 0.35`, `temperature/density = 0.50 / 0.50`).
   - **Stage 2 (Cruise — up to 320 iters):** Second-Order Upwind + High-Order Term Relaxation (`HOTR = 0.50`), `Auto Time Scale Factor = 0.35`, explicit `momentum/pressure = 0.45 / 0.45`, `temperature = 0.75`. Auto-stops cleanly once `cd-converged` triggers.
   - **Escalating Auto-Retry:** If Attempt 1 detects AMG divergence or a floating-point exception, the script wipes partial outputs and automatically runs Attempt 2 with heavy damping (`60`-iter warmup, `ts = 0.15 → 0.20`, `P-V = 0.25 → 0.30`, `HOTR = 0.25`, `T = 0.40 → 0.60`, `rho = 0.35 → 0.40`).

3. **Stage C — Automated QA, Master CSV & Matplotlib Dashboards**
   - Extracts component drags (`cd_total`, `cd_airbrakes`, `cd_fins`, `cd_shroud`, `cd_base`), trailing 30-iteration mean and standard deviation (`cd_total_mean30 ± cd_total_std30`), wall $y^+$, max wall Mach, and net mass-flow imbalance into `sweep_summary.csv`.
   - Applies automatic QA gates (`min_ortho_quality < 0.08`, `mass_imbalance_pct > 0.1%`, `yplus_max > 1000`, `amg_stabilized` `≥ 3` times in Stage 2, `temp_limited`, or `max_iters_reached`), marking each config `OK` or `CHECK_WARNINGS`.
   - Generates a 4-panel per-run convergence dashboard (`<config>_dashboard.png`) and updates the 3 sweep-wide plots in `plots/`.

4. **Stage D — 10-View Off-Screen Fluent Renders & Sweep GIFs (`templates/cfd_views.vw`)**
   - All 4 airbrake flaps are clocked `45°` off the `Z = 0` symmetry plane (putting 2 full blades inside the `Z ≤ 0` half-domain).
   - Runs a lightweight `-gu -driver null -t2` Fluent graphics pass generating 10 locked-range `1920×1080` PNGs per config: full/zoom symmetry Mach & $C_p$, meridional `45°` upper-flap (`Y + Z = 0`) and lower-flap (`Y - Z = 0`) Mach & $C_p$, cross-stream Mach at `X = 1.48 m`, 3D surface $C_p$ + Mach ribbon pathlines, and 3D wall $y^+$.
   - Automatically stitches all completed angles into `0° → 90°` animated sweep GIFs (`plots/<Family>_<view>_sweep.gif`).

### Smart Workstation Management & Safe Pause/Resume
- **Dynamic Core Allocation:** Solves use `-t4` (`ACTIVE_PROCS`) while you are at the PC or when listed apps (`ACTIVE_APPS`) are running, and automatically scale up to `-t6` (`IDLE_PROCS`) once the PC has been idle for `10+` minutes (`IDLE_MINUTES`). All Fluent processes launch at Windows `BELOW_NORMAL` priority.
- **Disk & Interrupt Safety:** Pauses cleanly if free disk space drops below `5 GB` (`MIN_FREE_GB`). Pressing `Ctrl + C` terminates the active Fluent tree cleanly; re-running the same command skips every config with a `DONE.ok` marker and resumes where it left off.

---

## Repository Structure

```text
.
├── README.md                                   # Full workflow documentation and usage guide
├── 01_cad_export/
│   └── export_all_configs.swp                  # SolidWorks macro to batch-export all 38 CAD configs
├── 02_cad_prep/
│   ├── batch_prep_pmdb.py                      # Batch driver for headless SpaceClaim/Discovery PMDB prep
│   ├── prep_rocket_single.py                   # Single-config enclosure, symmetry cut, and Named Selections
│   ├── run_cli_wrapper.py                      # CLI execution wrapper for Discovery/SpaceClaim
│   └── geometry_inspection_read_script.dscript # Geometry & topology inspection helper
├── 03_cfd_sweep/
│   ├── run_cfd_sweep.py                        # Unified headless Mesh -> Solve -> QA Plot -> 10-View Render driver
│   └── requirements.txt                        # matplotlib, pillow (optional for plots & GIFs)
├── templates/
│   ├── rocket_master.wft                       # Validated unified full-scale Watertight Geometry meshing template
│   ├── M07_SL_SST_CurvCorr.set                 # Mach 0.70 Sea-Level ISA SST k-omega + Curvature Correction settings
│   ├── cfd_views.vw                            # 6 saved cameras (full, zoom, iso3d, upper/lower 45 deg flaps, X=1.48 slice)
│   ├── render_template.jou                     # Reference Fluent TUI render journal
│   └── warmup_controls.jou                     # Reference Fluent TUI warmup controls journal
├── PMDB_exports/                               # All 38 prepped half-domain .pmdb geometries (19.2 MB total)
└── results/
    └── M07_SL_Unified/
        ├── sweep_summary.csv                   # Master 38/38 OK quantitative dataset
        └── plots/                              # Sweep-wide drag, component breakdown, and QA monitor PNGs
```

*(Large per-run binary artifacts — `.msh.h5`, `.cas.h5`, `.dat.h5`, `.trn`, and raw per-run logs — are excluded from GitHub because a full 38-case run folder is ~30 GB, and every run is fully reproducible from the templates and `.pmdb` files above.)*

---

## Replicating the Sweep on Another Machine

### 1. Prerequisites
- **ANSYS Fluent `2026 R1` (`v261`) or newer** (`.wft` and `.set` files are generally not backward-compatible with older Fluent releases such as `2024 R2` or `2025 R1`).
- **Python 3.10+** (standard library is enough to mesh and solve with `--no-plots`; install plotting dependencies for dashboards and GIFs):

```powershell
pip install -r 03_cfd_sweep\requirements.txt
```

### 2. Configure Local Paths
Open `03_cfd_sweep\run_cfd_sweep.py` and update the two path constants at the top of the file to match your machine (or mirror `C:\airbrakes_CFD\`):
- `FLUENT_EXE` — path to your `fluent.exe` (e.g., `C:\Program Files\ANSYS Inc\v261\fluent\ntbin\win64\fluent.exe`)
- `PMDB_DIR` — path to the `PMDB_exports` folder

*(Template paths and the output folder can be overridden directly from the command line via `--wft`, `--set`, `--views`, and `--out`.)*

### 3. Common CLI Commands

**Single-config smoke test (`Slant_90`, ~25 min):**
```powershell
python 03_cfd_sweep\run_cfd_sweep.py --wft templates\rocket_master.wft --set templates\M07_SL_SST_CurvCorr.set --views templates\cfd_views.vw --out D:\airbrakes_CFD_runs --only Slant_90
```

**Full 38-configuration sweep (resumable):**
```powershell
python 03_cfd_sweep\run_cfd_sweep.py --wft templates\rocket_master.wft --set templates\M07_SL_SST_CurvCorr.set --views templates\cfd_views.vw --out D:\airbrakes_CFD_runs
```

**Run a new flight regime (e.g., 20,000 ft ISA) reusing existing `.msh.h5` meshes:**
```powershell
python 03_cfd_sweep\run_cfd_sweep.py --set templates\M07_20kft_ISA.set --skip-mesh --mesh-dir D:\airbrakes_CFD_runs_M07_SL_Unified --out D:\airbrakes_CFD_runs_M07_20kft
```

**Re-render visuals or rebuild Matplotlib plots without re-solving:**
```powershell
python 03_cfd_sweep\run_cfd_sweep.py --out D:\airbrakes_CFD_runs --render-only --force
python 03_cfd_sweep\run_cfd_sweep.py --out D:\airbrakes_CFD_runs --plots-only
```

**Useful flags:** `--procs N` (lock fixed MPI core count), `--force` (overwrite completed runs), `--no-plots`, `--no-renders`, `--active-procs`, `--idle-procs`, `--idle-min`.

---

## Key Engineering Notes
- **Half-Model Reference Area:** Because the domain models half of the rocket (`Z ≤ 0` symmetry plane), Reference Area in `.set` is set to **half** the full rocket frontal area ($A_{\text{ref,half}} = \frac{1}{2}\pi R^2$). That way Fluent directly reports full-vehicle $C_D$ with no manual factor-of-2 scaling.
- **Updating Reference Values:** Open any `.cas.h5` in Fluent Solution → **Setup → Reference Values** → **Compute from `inlet`**, set half-area and characteristic length, and export via `/file/write-settings`.
- **Oscillation-Resistant Drag Reporting:** `cd_total_mean30` and `cd_total_std30` average the final 30 iterations so high-angle bluff-body wakes (`75°–90°`) have quantified numerical uncertainty bounds alongside point values.
