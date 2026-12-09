# Airbrakes CAD-to-CFD Automated Pipeline (ANSYS Fluent 2026 R1)

End-to-end workflow for exporting rocket airbrake configurations from SolidWorks, prepping half-domain fluid enclosures into `.pmdb`, and running automated headless meshing, solving, QA plotting, and 10-view flow rendering across all 38 configurations (`Pointed_0`–`Pointed_90` and `Slant_0`–`Slant_90`).

## Repository Structure

- `01_cad_export/`
  - `export_all_configs.swp` — SolidWorks macro to batch-export all deployment angle configurations.
- `02_cad_prep/`
  - `batch_prep_pmdb.py` — Batch orchestrator that prepares enclosures and exports `.pmdb` files.
  - `prep_rocket_single.py` — Single-config SpaceClaim/Discovery enclosure, symmetry-cut, and named-selection script.
  - `run_cli_wrapper.py` — CLI wrapper for headless CAD prep execution.
  - `geometry_inspection_read_script.dscript` — Discovery inspection script for verifying geometry/named selections.
- `03_cfd_sweep/`
  - `run_cfd_sweep.py` — Headless Fluent 2026 R1 sweep driver (Stage A deterministic `-t4` meshing, Stage B Hybrid-Init two-stage SST k-omega solve with escalating auto-retry, Stage C CSV + Matplotlib dashboards, Stage D 10-view off-screen renders + sweep GIFs).
  - `requirements.txt` — Optional Python plotting dependencies (`matplotlib`, `pillow`).
- `templates/`
  - `rocket_master.wft` — Validated unified full-scale Watertight Geometry meshing template (`2.0 mm` local airbrake sizing, `ModifyAtInvalidNormals = no`, `Gap Factor = 0.5`, `20` volume quality improvement iterations).
  - `M07_SL_SST_CurvCorr.set` — Mach 0.70 Sea-Level ISA solver settings (SST k-omega with Curvature Correction, Coupled pseudo-transient, ideal-gas compressible, `cd-converged` stop rule).
  - `cfd_views.vw` — 6 saved Fluent camera views (`view-full`, `view-zoom`, `view-iso3d`, `view-flap-upper`, `view-flap-lower`, `view-xslice-ab`).
  - `render_template.jou` / `warmup_controls.jou` — Reference TUI journals used to tune rendering and warmup controls.
- `PMDB_exports/` — All 38 prepped half-domain `.pmdb` geometry files (meters, 11 required named selections).
- `results/M07_SL_Unified/` — Validated 38/38 `OK` master summary (`sweep_summary.csv`) and sweep summary plots (`plots/`).

## Quick Start (Replicating the CFD Sweep)

1. Install **ANSYS Fluent 2026 R1 (`v261`)** and Python 3.10+ (`pip install -r 03_cfd_sweep/requirements.txt`).
2. Update `FLUENT_EXE` and `PMDB_DIR` at the top of `03_cfd_sweep/run_cfd_sweep.py` to match your local install paths (or mirror `C:\airbrakes_CFD\`).
3. Run a single config test or the full 38-config sweep:

    python 03_cfd_sweep/run_cfd_sweep.py --wft templates/rocket_master.wft --set templates/M07_SL_SST_CurvCorr.set --views templates/cfd_views.vw --out D:\airbrakes_CFD_runs --only Slant_90

4. Reuse existing `.msh.h5` meshes for new flight regimes (e.g., different altitude/Mach `.set` files) with `--skip-mesh --mesh-dir <existing_runs_folder>`.
