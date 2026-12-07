# Automated Rocket Airbrake CFD Sweep Pipeline (ANSYS Fluent 2026 R1)

End-to-end headless CFD automation pipeline for evaluating rocket airbrake aerodynamic performance across **38 geometric configurations** (two blade geometries × 19 deployment angles from `0°` to `90°` in `5°` increments) using **ANSYS Fluent 2026 R1** and Python.

> **Development & Debugging Log:** Full step-by-step troubleshooting, sensitivity studies, and TUI verification history: [Development Chat Transcript](https://share.gemini.google/oHVHGcvva1v0)

---

## 1. Project Overview

This pipeline eliminates manual GUI repetition across large aerodynamic parameter sweeps while enforcing identical meshing controls, convergence gates, QA checks, and locked-camera flow visualizations for every geometry.

### What It Automates per Configuration
1. **Stage A — Headless Meshing:** Loads a standardized Fluent Watertight Geometry workflow (`.wft`), swaps the input `.pmdb` CAD geometry, generates and improves a poly-hexcore volume mesh with boundary layer inflation, writes `{config}.msh.h5`, and cleans temporary `FM_*` scratch directories.
2. **Stage B — Headless Two-Stage Solve:** Loads the mesh and standardized solver settings (`.set`), runs a damped First-Order Upwind warmup (Stage 1), switches to Second-Order Upwind with full relaxation (Stage 2) until the drag convergence monitor triggers, logs mass conservation fluxes, and automatically retries once with an extended 60-iteration warmup if divergence occurs.
3. **Stage C — Metric Extraction, QA & Matplotlib Dashboards:** Parses mesh quality, residuals, mass imbalance, and trailing 30-iteration drag statistics (`mean30 ± std30`); updates a sorted master `sweep_summary.csv`; generates a 4-panel per-run engineering dashboard; and refreshes sweep-wide comparison and health plots.
4. **Stage D — Off-Screen Fluent Flow Renders & Animations:** Launches a lightweight off-screen Fluent graphics pass (`-gu -driver null`) using locked camera views (`cfd_views.vw`) and locked color scales to export five `1920×1080` PNG flow visualizations per run, then stitches `0° → 90°` deployment sequences into animated GIFs.

### Resource Management & Fault Tolerance
* **Auto Idle/Active CPU Scaling (Windows):** Before each mesh and solve stage, queries Windows `GetLastInputInfo` and running processes (`tasklist`). Runs at **`-t4`** (`Below Normal` priority) when the workstation is active or specified apps are open, and scales up to **`-t6`** automatically after 10 minutes of inactivity.
* **Crash-Safe Resumability:** Writes a `DONE.ok` marker only after `.dat.h5` and CSV rows succeed. Stopping the sweep with `Ctrl + C` cleanly terminates the active Fluent subprocess; re-running the same command skips completed cases automatically.
* **Disk Space Guard:** Pauses cleanly before starting a new config if free disk space drops below `5.0 GB`.

---

## 2. Sweep Results Preview

*(Auto-generated in `results/M07_SL_CurvCorr/plots/` during the sweep.)*

| Drag & Net $\Delta C_D$ vs. Angle | Component Drag Breakdown |
| :---: | :---: |
| ![Drag vs Angle](results/M07_SL_CurvCorr/plots/sweep_cd_vs_angle.png) | ![Component Breakdown](results/M07_SL_CurvCorr/plots/sweep_drag_breakdown.png) |

| Slant Deployment Mach Sweep (`0° → 90°`) | Pointed Deployment Mach Sweep (`0° → 90°`) |
| :---: | :---: |
| ![Slant Mach Zoom](results/M07_SL_CurvCorr/plots/Slant_mach_zoom_sweep.gif) | ![Pointed Mach Zoom](results/M07_SL_CurvCorr/plots/Pointed_mach_zoom_sweep.gif) |

![Sweep QA Health](results/M07_SL_CurvCorr/plots/sweep_qa_health.png)

---

## 3. Repository Structure

```text
.
├── README.md                              # Full technical documentation & reproduction guide
├── run_cfd_sweep.py                       # Master automation script (Stages A–D + CLI)
├── requirements.txt                       # Python dependencies (matplotlib, Pillow)
├── templates/
│   ├── rocket_master.wft                  # Fluent Watertight Geometry meshing workflow
│   ├── M07_SL_SST_CurvCorr.set            # Fluent solver settings (Mach 0.70, Sea Level)
│   └── cfd_views.vw                       # Locked camera views (view-full, view-zoom, view-iso3d)
└── results/
    └── M07_SL_CurvCorr/
        ├── sweep_summary.csv              # Master aerodynamic & QA metrics for all 38 configs
        └── plots/
            ├── sweep_cd_vs_angle.png      # Pointed vs. Slant total Cd and net delta-Cd
            ├── sweep_drag_breakdown.png   # Stacked component drag vs. deployment angle
            ├── sweep_qa_health.png        # Ortho quality, mass imbalance, y+, runtime scorecard
            └── *_sweep.gif                # 0° -> 90° Mach, Cp, and 3D hero animations
```

### Attached Archives (GitHub Releases — `v1.0`)
To stay within repository size limits, the per-configuration visual archive and raw CAD geometries are hosted under **Releases** in the right sidebar:
* **`configs_dashboards_and_renders_*runs.zip`** — Individual folders for each completed configuration containing:
  * `<ConfigName>_dashboard.png` (4-panel residuals, drag convergence, component breakdown, and $y^+$ QA plot)
  * `renders/mach_sym_full.png`, `mach_sym_zoom.png`, `cp_sym_zoom.png`, `hero_3d_pathlines.png`, and `yplus_3d.png` (`1920×1080` off-screen Fluent renders)
* **`PMDB_exports_38configs.zip`** — All 38 exported `.pmdb` half-domain CAD geometries (`Pointed_0`–`Pointed_90`, `Slant_0`–`Slant_90`).

*Note: Binary Fluent `.msh.h5`, `.cas.h5`, and `.dat.h5` solution files (~25–40 GB total) and run logs are excluded from GitHub and can be regenerated deterministically using `run_cfd_sweep.py`, the templates above, and the `.pmdb` archive.*

## 4. Aerodynamic & Numerical Model Specification

### Geometry & Domain
* **Configurations (38 total):** `Pointed_0` through `Pointed_90` (19 angles) and `Slant_0` through `Slant_90` (19 angles) in `5°` increments.
* **Reference Dimensions:** Rocket outer diameter $D = 156.5\text{ mm}$, vehicle length $L = 2.92\text{ m}$.
* **Symmetry:** Half-domain cut along the true symmetry plane (`Z = 0`), with half reference frontal area $A_{\text{ref}} = 0.009614\text{ m}^2$.
* **Required Named Selections (exact names expected by `.wft`, `.set`, and `run_cfd_sweep.py`):**
  * **Rocket Walls (7):** `nosecone`, `ubt`, `lbt`, `shroud`, `airbrakes`, `fins`, `base`
  * **Far-Field & Domain (4):** `inlet`, `outlet`, `walls` (pressure-far-field), `symmetry-plane` (symmetry)
  * **Fluid Volume:** `enclosure`

### Meshing Setup (`templates/rocket_master.wft`)
* **Mesh Type:** Fluent Watertight Geometry poly-hexcore volume mesh.
* **Boundary Layer Inflation:** 10 prism layers with smooth growth (`1.2`), sized to maintain non-colliding prism stacks inside tight `5°` airbrake flap slots (`y+_avg ≈ 9.6–11.8` at Sea Level Mach `0.70`).
* **Local Sizing:** Airbrake proximity sizing (`Cells Per Gap = 3`) and a wake Body of Influence (BOI) targeting `16 mm`.
* **Quality Improvement:** `Improve Volume Mesh` targeting `0.15` minimum orthogonal quality.
* **Typical Output:** `1.45M–2.26M` cells per configuration; minimum orthogonal quality `0.107–0.140` (`0.08` hard QA gate).

### Solver Physics (`templates/M07_SL_SST_CurvCorr.set`)
* **Solver:** 3D Double Precision (`3ddp`), Pressure-Based, Coupled, Steady RANS.
* **Fluid Model:** Compressible Ideal Gas air, Sutherland viscosity, Energy equation enabled.
* **Turbulence Model:** $k$-$\omega$ SST with **Curvature Correction** enabled (improves curved shear-layer and boattail wake prediction).
* **Primary Operating Point (Sea Level, Mach `0.70`):**
  * Static Pressure: $P_\infty = 101,325\text{ Pa}$ | Static Temperature: $T_\infty = 288.15\text{ K}$
  * Mach Number: $M_\infty = 0.70$ | Reynolds Number: $Re_L \approx 4.76 \times 10^7$
* **Two-Stage Numerical Schedule:**
  * **Stage 1 (Iterations `1–30`):** First Order Upwind on `density`, `mom`, `k`, `omega`, and `temperature`, with damped pseudo-time explicit temperature relaxation (`0.50`). *(Auto-retries once at `60` warmup iterations if divergence occurs.)*
  * **Stage 2 (Iterations `31–250`):** Second Order Upwind across all equations, restoring temperature relaxation (`0.75`).
* **Stopping Criterion:** Report monitor `cd-converged` on `cd-total` (`Ignore Iterations Before = 120`, `15`-iteration window, relative tolerance `< 0.001` — earliest eligible stop is iteration `136`).

### Tracked Monitors & Automated QA Gates
Each run logs 8 report files (`cd-total`, `cd-airbrakes`, `cd-fins`, `cd-shroud`, `cd-base`, `yplus-avg`, `yplus-max`, `mach-walls-max`) plus net domain mass flux. A run is flagged `CHECK_WARNINGS` in `sweep_summary.csv` if any of the following trigger:
* `min_ortho_quality < 0.08`
* `mass_imbalance_pct > 0.1%`
* `yplus_max > 1000`
* `max_iters_reached` (reached iteration `250` without triggering `cd-converged`)
* `temp_limited`, `amg_stabilized`, `retried_extended_warmup`, or `solver_error`

To guard against bluff-body wake oscillations at mid-to-high angles (`30°–75°`), `sweep_summary.csv` records both the final iteration value and the **trailing 30-iteration mean and standard deviation** (`cd_total_mean30`, `cd_total_std30`, `cd_airbrakes_mean30`).

---

## 5. Verification & Sensitivity Studies

Before launching the 38-configuration sweep, three validation gates were executed and documented:

### A. Turbulence Curvature Correction Sensitivity (`Slant_5` & `Slant_90`)
| Metric | `Slant_5` Base | `Slant_5` CurvCorr | Shift | `Slant_90` Base | `Slant_90` CurvCorr | Shift |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`cd_total`** | `0.426888` | **`0.417399`** | `-2.22%` | `3.756986` | **`3.725014`** | `-0.85%` |
| **`cd_airbrakes`** | `0.103454` | **`0.100783`** | `-2.58%` | `3.525623` | **`3.498416`** | `-0.77%` |
| **`final_iter`** | `162` | **`136`** | `-26` iters | `136` | **`136`** | `0` |
| **`mach_walls_max`** | `0.70025` | `0.70025` | `0.00%` | — | `0.70060` | No blockage |

* **Finding:** Net airbrake drag increment $\Delta C_D(90^\circ - 5^\circ)$ shifted by only **`-0.68%`** (`3.3301` → `3.3076`), while `Slant_5` converged `26` iterations sooner and `mach_walls_max = 0.70060` confirmed zero far-field blockage at full `90°` deployment. Curvature Correction was retained for the full sweep.

### B. Grid Independence & Boundary Layer Study (`rocket_master.wft` vs. `4.2×` Refined Mesh)
A refined workflow tightened the wake BOI (`16 mm → 12 mm`), increased `Cells Per Gap` (`3 → 4`), and raised first prism layer height to `0.12 mm` (total 10-layer prism stack thickness `3.12 mm`):

| Metric (`Slant_90`, CurvCorr) | Production Mesh (`rocket_master.wft`) | Refined Mesh (`yp40_12mmWake.wft`) | Difference |
| :--- | :---: | :---: | :---: |
| **Cell Count** | `1,625,732` | `6,814,745` | **`4.19×`** |
| **Min Orthogonal Quality** | `0.1073` | `0.1504` | `+0.043` |
| **`cd_total`** | **`3.725014`** | **`3.701332`** | **`-0.64%`** |
| **`cd_airbrakes`** | **`3.498416`** | **`3.477965`** | **`-0.58%`** |
| **Total Runtime (Mesh + Solve)** | **`38.3 min`** (`-t4`) | **`110.8 min`** (`-t4`) | **`2.89×`** |

* **Finding:** Quadrupling cell count changed `Slant_90` drag by only **`-0.64%`** at nearly `3×` the runtime. On `Slant_5` (`7,662,800` cells), the `3.12 mm` prism stack collided across the narrow `5°` flap slot (`min_ortho_quality = 0.119`), triggering supersonic spikes and divergence. `rocket_master.wft` was locked as the production mesh template.

### C. Retracted `0°` Baseline & Parallel Scaling Gatekeeper (`-t6`)
* **`Pointed_0` (`-t6`):** `1,456,386` cells | `min_ortho_quality = 0.1400` | `cd_total = 0.338473` | `cd_airbrakes = 0.010560` | `mass_imb = 0.000035%` | `18.7 min`.
* **`Slant_0` (`-t6`):** `1,454,038` cells | `min_ortho_quality = 0.1379` | `cd_total = 0.337995` | `cd_airbrakes = 0.010896` | `mass_imb = 0.000019%` | `19.3 min`.
* **Parallel Scaling:** Running `-t6` on a 6-core/12-thread CPU achieved a **`1.86×` normalized speedup** per million cells over `-t4` (`~5.17` vs. `9.64 s/iter/M-cells`).

---

## 6. Complete From-Scratch Reproduction Guide

Follow these steps to recreate all templates and run the pipeline on a new machine or new rocket geometry.

### Prerequisites
* **ANSYS Fluent 2026 R1** (update `FLUENT_EXE` at the top of `run_cfd_sweep.py` to match your installation path).
* **Python 3.10+** with packages installed:
  ```powershell
  pip install -r requirements.txt
  ```
* Disable Windows Sleep while plugged in (**Settings → System → Power & sleep → Sleep: Never**) and verify at least **40 GB free disk space** on the output drive.

### Step 1: Prepare CAD & Export `.pmdb` Geometries
1. Build the half-rocket fluid enclosure cut cleanly along the true symmetry plane (`Z = 0`), including an aft wake Body of Influence (BOI) solid.
2. Assign exact Named Selections matching Section 4 (`nosecone`, `ubt`, `lbt`, `shroud`, `airbrakes`, `fins`, `base`, `inlet`, `outlet`, `walls`, `symmetry-plane`, `enclosure`).
3. Export each deployment configuration as `<Family>_<Angle>.pmdb` (e.g., `Pointed_0.pmdb` … `Slant_90.pmdb`) into `C:\airbrakes_CFD\PMDB_exports\`.

### Step 2: Create the Meshing Workflow Template (`rocket_master.wft`)
1. Launch **Fluent 2026 R1 (Meshing, 3D, Double Precision)** and open the **Watertight Geometry** workflow.
2. **Import Geometry:** Load one representative deployed `.pmdb` (e.g., `Slant_5.pmdb`).
3. **Add Local Sizing:** Add proximity/curvature sizing on `airbrakes` (`Cells Per Gap = 3`) and BOI sizing (`16 mm`) on the wake box.
4. **Generate the Surface Mesh → Describe Geometry** (fluid region only, no voids, no capping) → **Update Boundaries** (verify `symmetry-plane` = `symmetry`, `inlet`/`outlet`/`walls` = `pressure-far-field`, rocket parts = `wall`) → **Update Regions** (`enclosure` = `fluid`).
5. **Add Boundary Layers:** Smooth/uniform 10-layer prism inflation (`Growth Rate = 1.2`), verified not to pinch inside `5°` slots.
6. **Generate the Volume Mesh** (`poly-hexcore`) and insert **Improve Volume Mesh** (`Orthogonal Quality = 0.15`).
7. Save via **File → Write → Workflow...** to `C:\airbrakes_CFD\templates\rocket_master.wft`.

### Step 3: Create the Solver Settings Template (`M07_SL_SST_CurvCorr.set`)
1. Switch to **Fluent Solution**, check **Pressure-Based**, **Steady**, enable **Energy**, set **Air** to `ideal-gas` with `sutherland` viscosity, and select **$k$-$\omega$ SST** with **Curvature Correction** enabled.
2. Set `inlet`, `outlet`, and `walls` (`pressure-far-field`) to `M = 0.70`, `P_gauge = 0 Pa`, `T = 288.15 K`, Operating Pressure = `101,325 Pa`.
3. Set **Reference Values** (`Area = 0.009614 m²`, `Length = 2.92 m`, compute from `inlet`).
4. Under **Solution → Methods**, select **Coupled** with **Pseudo Time Method** enabled; set **Time Scale Factor = `0.5`** under **Run Calculation**.
5. Create all 8 **Report Definitions** + **Report Files** with exact names:
   * `cd-total`, `cd-airbrakes`, `cd-fins`, `cd-shroud`, `cd-base` (Drag Coefficient on corresponding walls)
   * `yplus-avg` (Area-Weighted Average Wall Yplus on all 7 rocket walls), `yplus-max` (Facet Maximum Wall Yplus)
   * `mach-walls-max` (Facet Maximum Mach Number on `walls`)
6. Under **Monitors → Convergence Conditions**, create `cd-converged` on `cd-total` (`Stop Criterion = 0.001`, `Ignore Iterations Before = 120`, `Iterations = 15`).
7. Save settings via TUI:
   ```text
   /file/write-settings "C:/airbrakes_CFD/templates/M07_SL_SST_CurvCorr.set"
   ```

### Step 4: Create Locked Camera Views (`cfd_views.vw`)
1. Load a solved `Slant_90` case/data in Fluent GUI (largest wake ensures framing covers every smaller angle).
2. Open **Display → Views...** and save three exact view names:
   * `view-full`: Flat onto `symmetry-plane`, full rocket + ~2–3 m of wake.
   * `view-zoom`: Tight crop on shroud, airbrakes, fins, and boattail wake.
   * `view-iso3d`: 3/4 isometric view showing deployed blades and fins in 3D.
3. Click **Write...**, select all three views, and save to `C:\airbrakes_CFD\templates\cfd_views.vw`.

---

## 7. Running the Automation Script (`run_cfd_sweep.py`)

### Standard Commands
```powershell
# Run full 38-config sweep (auto -t4 active / -t6 idle, auto-skips finished runs)
python C:\airbrakes_CFD\run_cfd_sweep.py

# Run specific configs only (e.g., gatekeeper check)
python C:\airbrakes_CFD\run_cfd_sweep.py --only Pointed_0 Slant_0 --procs 6

# Force re-run of a single config
python C:\airbrakes_CFD\run_cfd_sweep.py --only Slant_5 --force

# Regenerate all Matplotlib dashboards, summary plots, and GIFs without launching Fluent
python C:\airbrakes_CFD\run_cfd_sweep.py --plots-only

# Run Stage D off-screen Fluent renders retroactively on completed .cas.h5 files
python C:\airbrakes_CFD\run_cfd_sweep.py --render-only
python C:\airbrakes_CFD\run_cfd_sweep.py --render-only --only Slant_90 --force
```

### Sweeping New Flight Regimes Without Remeshing (`20,000 ft` or Wind Tunnel)
Once all 38 `.msh.h5` meshes exist in `D:\airbrakes_CFD_runs_M07_SL_CurvCorr`, reuse them directly with `--skip-mesh --mesh-dir`:
```powershell
# Example: 20,000 ft ISA Mach 0.70 sweep (reuses all 38 meshes)
python C:\airbrakes_CFD\run_cfd_sweep.py `
  --skip-mesh `
  --mesh-dir D:\airbrakes_CFD_runs_M07_SL_CurvCorr `
  --set C:\airbrakes_CFD\templates\M07_20kft_SST_CurvCorr.set `
  --out D:\airbrakes_CFD_runs_M07_20kft_CurvCorr

# Example: Subsonic wind tunnel (50 psf) sweep
python C:\airbrakes_CFD\run_cfd_sweep.py `
  --skip-mesh `
  --mesh-dir D:\airbrakes_CFD_runs_M07_SL_CurvCorr `
  --set C:\airbrakes_CFD\templates\WT_50psf_SST_CurvCorr.set `
  --out D:\airbrakes_CFD_runs_WT_50psf_CurvCorr
```

### Key CLI Flags
| Flag | Default | Purpose |
| :--- | :--- | :--- |
| `--only <cfg ...>` | All `.pmdb` files | Run/render only named configs |
| `--procs <N>` | Auto (`4` / `6`) | Lock fixed MPI core count (disables idle switching) |
| `--active-procs <N>` / `--idle-procs <N>` | `4` / `6` | Configure auto-switcher core targets |
| `--idle-min <M>` | `10.0` | Idle minutes before switching to `--idle-procs` |
| `--wft` / `--set` / `--views` | `C:\airbrakes_CFD\templates\*` | Override meshing, solver, or camera templates |
| `--out <dir>` | `D:\airbrakes_CFD_runs_M07_SL_CurvCorr` | Output directory |
| `--skip-mesh --mesh-dir <dir>` | Off | Reuse existing `.msh.h5` meshes from another sweep |
| `--no-plots` / `--no-renders` / `--no-damped-warmup` | Off | Toggle individual pipeline stages |
| `--plots-only` / `--render-only` | Off | Post-process existing results without solving |

---

## 8. Known Modeling Limitations & Usage Notes

* **Compressibility (`M = 0.70` vs. Low-Speed Wind Tunnel):** At Mach `0.70`, local flow over deployed flaps reaches supersonic speeds (`M ≈ 1.04`). Do **not** apply Mach `0.70` $C_D$ directly to incompressible wind tunnel speeds (`40–60 psf`, $M \approx 0.16\text{–}0.20$); run a dedicated Wind Tunnel `.set` sweep reusing the saved meshes.
* **Altitude / Reynolds Number Shift:** At `20,000 ft` ISA ($M = 0.70$), $Re_L$ drops `44%` (`4.76e7 → 2.65e7`), increasing smooth-wall skin friction by `~9%` at low angles while shifting `y+_avg` down from `~11.4` to `~6.7` (and `~3.4` at `50 psf` wind tunnel conditions).
* **Steady RANS & Smooth Walls:** Expect `~5–15%` absolute drag uncertainty on bluff-body wakes (`30°–90°`) and uncalibrated smooth walls ($k_s = 0$). Relative geometry comparisons (`Pointed` vs. `Slant`) and net $\Delta C_D(\theta)$ benefit from systematic bias cancellation; calibrate baseline $C_{D,0}$ against wind tunnel or flight altimeter data.
* **Low-Angle Wall Treatment:** Grid independence (`-0.64%`) is verified at `Slant_90` (`93.9%` pressure drag). For maximum precision on clean-rocket baseline $C_{D,0}$, optionally spot-check `Slant_0` with a wall-resolved ($y^+ \approx 1$) prism layer.
