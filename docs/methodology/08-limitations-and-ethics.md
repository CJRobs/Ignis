# 08 Limitations, and what can and cannot be claimed

This file gathers every caveat from the other files in one place, and turns them into plain rules
for what the platform can and cannot be used to say. In short: the history is observed but
incomplete, the model finds associations not causes, the risk layer is conditional on a fire
starting, and the simulator produces scenarios, not forecasts.

Code: all modules; the interface carries the same caveats (`results.json` → `caveats`,
`GET /api/meta` → `caveats`, `GET /api/sim/defaults` → `assumptions`).

## Claims the platform supports, and claims it does not

| You can say | You cannot say |
|---|---|
| "EFFIS mapped 2,488 fires in Albania between 2016-04-17 and 2026-11-05." | "Albania had 2,488 fires." (Small fires are under-recorded; coverage before 2016 is missing.) |
| "Mapped fire counts were low in 2016 and 2018." | "Fire activity fell in 2018." (May reflect mapping coverage.) |
| "Among mapped fires, those in neighbourhoods with many recent fires, far from built-up land and roads, and on steeper ground were more often large, in this model." | "Remoteness causes large fires" or "more roads would prevent large fires." (Associations; the model cannot separate suppression, fuel and mapping effects.) |
| "Under spatial and temporal validation the model ranks fires with an AUC of about 0.75 and roughly doubles precision over chance." | "The model predicts which fires will become large." (Moderate skill; it is not an operational tool.) |
| "The risk layer shows where the model thinks a fire, if one started on a typical hot summer day, would be more likely to reach 100 ha." | "The risk layer shows where fires will happen" or "the chance of fire here is 40%." (Ignitions are not modelled; probabilities are not calibrated.) |
| "In the simulator, this firebreak reduced burned area by X% compared with the same fire without it; across 30 runs it was crossed in Y% of them." | "This firebreak would stop a real fire." (Scenario, not forecast; breaching follows grass-fire experiments; firefighting is optimistic; one scenario.) |
| "After calibration, simulated area at the mapped duration matches on average, within about a factor of two per fire." | "The simulator predicts where a fire will go." (It does not beat a wind ellipse at shape.) |

## Consolidated caveats

### Fire record (observed, incomplete)

1. Public EFFIS data for Albania starts in 2016.
2. EFFIS targets fires of roughly 30 ha or more; 53% of records are below 30 ha, and that set is
   incomplete.
3. Year-to-year counts mix fire activity with mapping coverage.
4. Dates are satellite mapping dates; duration is a lower bound; there is no ignition time or point.
5. Fires are located by an interior point of the burned area, not the ignition point.
6. Reburned land is counted again in summed areas.
7. EFFIS province labels are out of date; regions come from our own spatial join.

### Landscape and weather inputs

8. WorldCover is from 2021: for earlier fires it can show the post-fire landscape.
9. WorldCover labels much Mediterranean maquis as grass or trees (7% shrubland inside burn scars
   against about a third in EFFIS's CORINE-based breakdown).
10. No national fuel map exists; fuel models are assigned from land cover.
11. ERA5 is ~25 km reanalysis: regional weather, not site conditions; no valley winds or sea breezes.
12. FWI codes use daily extremes instead of noon values, fixed start-up dates and day-length tables
    for about 46°N.
13. WorldPop is a modelled population distribution.
14. OSM completeness varies, which affects distance-to-road values.
15. "Distance to sea" is the distance to water outside the country mask, which includes the foreign
    parts of the border lakes.

### Machine-learning model

16. Associations, not causes. SHAP describes the model, not the world.
17. "Large" means large among mapped fires.
18. Suppression, ignition cause and ground fuel moisture are not observed.
19. Landscape inputs are measured around a point inside the burn, so for large fires the 1 km circle
    overlaps the burned area.
20. Fixed hyperparameters, no probability calibration check.
21. (Fixed December 2026.) The burn-history count used a bounding-box test in training and a true disk in
    the risk layer; both now use a true 10 km disk (02-features.md).
22. The risk layer uses one artificial "median" weather day and one sample cell per km².

### Simulator

23. Surface fire only: no crown fire, no fire-atmosphere coupling, no pyroconvection.
24. Uniform wind over the window; no terrain steering.
25. Firefighting is a simplified model (line built and held within published intensity limits at
    published production rates). Replayed against past fires it is far too effective, so its
    results are optimistic (chapter 06, section 6). Crews are not moved, rested or prioritised.
26. Dead fuel moisture from equilibrium moisture with a simple rain rule; live moisture has no effect
    under the default fuel mapping.
27. Fuel recovery times and treatment residuals are assumptions.
28. Spotting is a seeded heuristic.
29. Stored intensity is head-fire intensity at each cell (a worst case).
30. One calibration factor (0.5) absorbs suppression and fuel-map error; it was fitted on squares
    with spotting off and is reused on hexagons, with spotting on and with firefighting on. It slows
    travel only; intensity and everything that depends on it use the uncalibrated rate.
30a. Firebreak crossing uses Wilson's (1988) grass-fire experiments (breaks 1.5 to 15 m) for every
    fuel and width, and treats each cell's crossing attempt as one of his trials.
31. Interventions are drawn at grid resolution; the searches test a small fixed set of options with
    one seed.

### Validation

32. Ignition location and start time are estimated.
33. Only fires of 300 ha or more are replayed.
34. The simulator matches area on average but does not beat a wind ellipse at shape.

## Data-quality flags

| Flag | Fires | Meaning | Treatment |
|---|---|---|---|
| `flag_outside_albania` | 6 | Interior point outside every county (border or coastal fires) | Kept in the History data, can be hidden in the app; excluded from the model and validation |
| `flag_zero_area` | 33 | Reported area 0 ha | As above |
| `flag_area_mismatch` | 0 | Reported and measured area differ by more than 25% and 5 ha | Would be excluded from the model (not from validation, which checks only the first two flags) |

From `fires_summary.json`. The History tab's "include flagged" filter acts on the first two flags
(`backend/app/data.py`).

## Ethics and responsible use

- **Not operational.** The README and every simulated output say so. Nothing here should inform
  live decisions about evacuation, deployment or safety. Real operations need local knowledge, live
  observations and accountable professional judgement.
- **No blame for places or people.** The model's strongest signals are recurrent-fire neighbourhoods
  and remoteness. These must not be read as evidence that particular communities, land uses or
  practices (for example pasture burning) cause fires; the data cannot show that.
- **Uncertainty shown, not hidden.** Every value carries its provenance label, validation results
  are shown with the simple models that beat or match the simulator, and missing values stay
  missing.
- **Open data and attribution.** All sources are open; their licences require attribution (EFFIS,
  geoBoundaries, Copernicus DEM, WorldCover, WorldPop, OpenStreetMap under ODbL, ERA5 via
  Open-Meteo, Sentinel-2).
- **Population figures** are modelled counts per cell, used only to compare scenarios. They are not
  a census of who lives where.
- **Other countries.** The code can be pointed at any EFFIS country, but the fuel mapping and the
  calibration were made for Albania and should be revisited before use elsewhere.
