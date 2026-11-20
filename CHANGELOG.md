# Changelog

## Unreleased

### Vents: rays to open exits, tied by an aureole
- Vents are now **rays that run from the far end of the piece to open exits at the flask surface**, replacing the loose rods. Each ray:
  1. leaves the inner face at the far edge (where the metal arrives last);
  2. turns 180° over the edge and runs back down the outside of the piece, 2 mm clear of its widest point;
  3. continues beside the stem to the base;
  4. flares outward and lands flat on the base `exit_margin_mm` (2 mm) outside the button (`button_d_mm`).
- The exit is left open, so in the inverted flask the gas leaves the far end and goes all the way up to the investment surface, away from where the metal is poured.
- Three rings tie the rays together, and none of them touch the tree:
  - the aureole, at the level of the piece's base-side edge;
  - a middle ring, halfway along the run beside the stem (skipped on a short stub, where there is no room);
  - a base ring, joining all the exits on the base.
- Each ray is also held at both ends (piece and base). The rays are Ø1.3 mm and the rings Ø1.73 mm.
- It prints stem-down **without supports**:
  - Every ray starts on the build plate (its exit).
  - The flare rises at 45° (flatter only on a short stub, with a warning).
  - The 180° turn is a pointed arch with both sides at least `vents.min_slope_deg` (35°).
  - The aureole and the middle ring are arched between rays, and the base ring lies on the plate.
- `--vents auto` gives 6 rays, with the fan rotated toward where metal arrives last. `--vents N` gives N rays (minimum 3). The rays are spread evenly and turned to stay clear of the feeders.
- New profile keys: `vents.halo_d_mm` (1.73), `halo_gap_mm` (2.0), `exit_margin_mm` (2.0), `min_slope_deg` (35) and `clearance_mm` (1.0). The `count` default changes from 2 to 6, `d_mm` from 1.2 to 1.3, and `len_mm` from 5 to 1.5 (now the rise before the turn). `proposal.json` gains `vent_paths` and `vent_knots`, and v0.4 proposals still load and apply.
- Validation changes:
  - A ray or any of the rings cutting into the ring is an error.
  - A printing island in the vent region (sliced every 0.1 mm) is a warning.
  - The outer-face check now looks for the ring's own outer-surface hit, so rays passing outside with a gap are allowed.
- If the vents don't fit in `ring_space_mm`, no vents are added and a warning says how much room they need.

## 0.4.0 — 2026-09-27

### License
- The code is now MIT (was PolyForm Noncommercial 1.0.0) and the alloy dataset is CC BY 4.0 (was CC BY-NC-SA 4.0). Commercial use is allowed.
- Installable with Homebrew: `brew install jctec/spruegen/spruegen`.

### Stem
- The downstem is editable: `--stem 12x40` on `propose`/`batch`, or the Ø and length fields in the app. The chosen size is what locks and validation check; the fixed "standard Ø10 × 35" warning is gone.
- The downstem is optional: `--stem off` (or *Stub only* in the app) ends the feeders in a short stub (`stub_d_mm` × `stub_h_mm`, Ø6 × 5 by default) to wax onto your own tree. It's planned as a small stem, so routing and every check still apply.
- New profile keys `stem_kind`, `stub_d_mm`, `stub_h_mm`; `stem_kind` is locked by default, so `job.json` can't switch it.

### App
- Disabled fields now look disabled, and static files are revalidated on every load so edits show up after a refresh.

## 0.3.0 — 2026-09-26

### Architecture
- The package is split into layers: `mesh/`, `detect/`, `plan/`, `construct/`, `config/`, `materials/` and `report/`. Module contents are unchanged apart from their imports.
- New `spruegen.pipeline` holds the orchestration (`run_*`) that used to live in `cli.py`. The CLI, the GUI and the demo gallery all call the pipeline. `spruegen.cli` still re-exports `run_*` for 0.2 scripts.
- Exceptions moved to `spruegen.errors` (`spruegen.schemas` re-exports them).

### Metallurgy
- New `spruegen.materials`: a cited alloy database (23 alloys, 52 sources, 27 sprueing rules). Every value has a source and locator.
- `Profile.alloy` links a preset to the database, and `proposal.json` gets a `casting` sheet: grams of metal, pour and flask windows by section class, investment type, rule checks and bibliography.
- New CLI commands: `spruegen materials list | show | rules | check`.
- Presets now inherit through `"extends"`. New presets: `pt950`, `au18k_white_pd`. `bronze` is mapped to C87600 and `brass` to C85700.

### Open source
- Licensed under PolyForm Noncommercial 1.0.0 (code) and CC BY-NC-SA 4.0 (data).
- Added CONTRIBUTING, CI workflow, issue and PR templates, and an English README (the Spanish manual moved to `docs/README.es.md`).

## 0.2.0
- Feeding analysis (thermal modulus, set cover), spider and Y trees, vents, presets, casting log, render and gallery, local GUI.

## 0.1.0
- A single inner feeder and a Ø10 × 35 mm stem, with validation.
