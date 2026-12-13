export type Position = [number, number]

export interface FireProps extends FireExtras {
  fire_id: string
  fire_date: string
  final_date: string
  area_ha_reported: number
  area_ha_geom: number
  perimeter_km: number
  natura2000_pct: number | null
  effis_province: string | null
  effis_commune: string | null
  year: number
  month: number
  season: string
  duration_days: number
  lon: number
  lat: number
  size_class: string
  dominant_landcover: string | null
  county: string | null
  district: string | null
  flag_outside_albania: boolean
  flag_zero_area: boolean
  flag_area_mismatch: boolean
  [landcover: `lc_${string}_pct`]: number | null
}

export interface FireFeature {
  type: 'Feature'
  properties: FireProps
  geometry: { type: 'Polygon' | 'MultiPolygon'; coordinates: unknown }
}

export interface FeatureCollection<F = FireFeature> {
  type: 'FeatureCollection'
  features: F[]
}

export interface Filters {
  yearMin: number
  yearMax: number
  months: number[]
  counties: string[]
  areaMin: number
  includeFlagged: boolean
}

export interface Bucket<K = string | number> {
  key: K
  fires: number
  area_ha: number
}

export interface Stats {
  fires: number
  area_ha?: number
  median_area_ha?: number
  large_fires_500ha?: number
  top10pct_area_share?: number | null
  largest?: { fire_id: string; area_ha: number; date: string; county: string | null }
  by_year?: Bucket<number>[]
  by_month?: Bucket<number>[]
  by_county?: Bucket<string>[]
  by_size_class?: Bucket<string>[]
  by_landcover?: Bucket<string>[]
  top_fires?: {
    fire_id: string; area_ha: number; date: string; county: string | null
    district: string | null; lon: number; lat: number
  }[]
}

export interface Meta {
  years: [number, number]
  counties: string[]
  area_range_ha: [number, number]
  summary: { fires: number; first_fire: string; last_fire: string; total_area_ha_reported: number; flags: Record<string, number> }
  sources: { name: string; provider: string; coverage: string; type: string }[]
  caveats: string[]
}

export interface LayerToggles {
  perimeters: boolean
  hexes: boolean
  heatmap: boolean
  counties: boolean
  districts: boolean
}

export type TimelineMode = 'cumulative' | 'month'

// ---------- Phase 2-3 fields joined onto fires (null when unavailable) ----------
export interface FireExtras {
  tmax_c?: number | null; rh_min_pct?: number | null; wind_max_kmh?: number | null; wind_dir_deg?: number | null
  precip_30d_mm?: number | null; days_since_rain?: number | null; fwi?: number | null; isi?: number | null; bui?: number | null
  sev_dnbr_mean?: number | null; sev_pct_high?: number | null; sev_pct_moderate?: number | null; sev_pct_low?: number | null
  sev_pct_unburned?: number | null; sev_pre_date?: string | null; sev_post_date?: string | null; sev_image_bounds?: string | null
  p_large_spatial_oof?: number | null; pred_area_ha_spatial_oof?: number | null
}

export type Mode = 'history' | 'trends' | 'drivers' | 'simulate' | 'validate'
export type RasterLayer = 'none' | 'fuel' | 'hillshade' | 'population' | 'burn_count' | 'risk'

export interface RasterMeta {
  bounds: [number, number, number, number]
  legend: { type: string; provenance: string; items?: { label: string; color: number[] }[]; min?: string; max?: string; colors?: string[]; note?: string }
}

// ---------- ML ----------
export interface ModelScores { label: string; roc_auc?: number; avg_precision?: number; brier?: number; mae_log10?: number; spearman?: number }
export interface SchemeMetrics {
  n_test: number; positive_rate: number
  prev: ModelScores; lin: ModelScores; cat: ModelScores; reg_median: ModelScores; reg_lin: ModelScores; reg_cat: ModelScores
}
export interface MlSummary {
  task: { large_ha: number; n_fires: number; positive_rate: number; years: [number, number] }
  features: Record<string, { feature: string; label: string }[]>
  baseline_features: string[]
  metrics: Record<'random' | 'spatial' | 'temporal', SchemeMetrics>
  importance: { feature: string; label: string; group: string; mean_abs_shap: number }[]
  group_importance: Record<string, number>
  caveats: string[]
  expected_log_odds: number
}
export interface MlFire {
  fire_id: string; p_large_spatial_oof: number; pred_area_ha_spatial_oof: number
  top_shap: { feature: string; label: string; value: number | null; shap: number }[]
}

// ---------- Simulation ----------
export type LonLat = [number, number]
export type Intervention =
  | { type: 'firebreak'; line: LonLat[]; width_m: number }
  | { type: 'prescribed_burn'; polygon: LonLat[]; years_since: number }
  | { type: 'backburn'; line: LonLat[]; start_min: number; control_width_m: number }

export interface SimWeather {
  mode: 'manual' | 'hourly'
  temp_c: number; rh_pct: number; wind_kmh: number; wind_from_deg: number; live_moisture_pct: number; diurnal: boolean
  hourly?: { temp_c: number[]; rh_pct: number[]; wind_kmh: number[]; wind_from_deg: number[]; precip_mm: number[] } | null
}

export interface ScenarioSpec {
  ignitions: { lon: number; lat: number }[]
  start: string
  hours: number
  weather: SimWeather
  interventions: Intervention[]
  spotting: boolean
  seed: number
  domain_km: number
  fuel_mapping: 'default' | 'alt'
  ros_adj?: number | null
  centre_lonlat?: LonLat
  exclude_fire_ids?: string[]
  grid?: 'hex' | 'square'
  acceleration?: boolean // point-source build-up to full spread rate (McAlpine & Wakimoto 1991)
  suppression?: Suppression
}

/** Firefighting resources (sim/suppression.py). */
export interface Suppression {
  enabled: boolean
  hand_crews: number; crew_arrival_min: number
  dozers: number; dozer_arrival_min: number
  aircraft: boolean; aircraft_arrival_min: number
}

export interface SimSeries {
  t_min: number[]; burned_ha: number[]; active_ha: number[]; population: number[]; built_ha: number[]
  backburn_ha: number[]; intensity_p90: number[]
}
export interface SimSummary {
  notes: string[]
  series: SimSeries
  settlements_reached: { name: string; place: string; t_min: number }[]
  totals: {
    burned_ha: number; backburn_ha: number; population_in_burned_cells: number; built_up_ha_burned: number
    max_ros_m_min: number; p90_intensity_kw_m: number; max_flame_m: number; spot_fires: number; reached_domain_edge: boolean
    firebreak_breaches: number; backburn_escape_ha: number; last_spread_min: number; stopped_spreading: boolean
  }
  firefighting: {
    hand_line_km: number; dozer_line_km: number; line_cells: number; line_crossed: number
    line_held_attempts: number; breaks_held_by_crews: number
  } | null
}
export interface SimGrid {
  bounds: [number, number, number, number]; width: number; height: number
  arrival: string; intensity: string; kind: string; barrier: string
}
export interface HexGrid { h3_res: number; cells: string[]; arrival: number[]; intensity: number[]; kind: number[]; barrier: number[] }
export interface SimRun { summary: SimSummary; grid?: SimGrid; hex?: HexGrid }
export interface SimResponse {
  scenario: SimRun
  baseline?: SimRun
  deadlines?: { type: string; baseline_arrival_min: number | null }[]
  weather_used: Record<string, number[]>
  ros_adj: number
  elapsed_s: number
  grid: 'hex' | 'square'
}
export interface SimDefaults {
  scenario: ScenarioSpec
  ros_adj: number
  calibration: { ros_adj: number; chosen_on: string; rule: string } | null
  fuel_models: Record<string, string>
  fuel_mapping: { landcover: string; fuel_model: number; fuel_name: string }[]
  assumptions: string[]
}
export interface FirebreakCandidate {
  line: LonLat[]; distance_km: number; offset: number; fire_arrives_min: number | null; feasible: boolean
  burned_ha?: number; population?: number; reduction_pct?: number
}
export interface FirebreakSearch {
  baseline: SimSummary['totals']; objective: string; candidates: FirebreakCandidate[]
  assumptions?: { length_km: number; width_m: number; build_rate_km_h: number; build_time_min: number; note: string }
  note?: string
}
export interface BackburnTiming {
  without_backburn: SimSummary['totals']
  timings: { start_min: number; burned_ha: number; backburn_ha: number; population: number }[]
  best: { start_min: number; burned_ha: number }
}

// ---------- Validation ----------
export interface ReplayStats { n: number; median_area_ratio: number; median_abs_log10_ratio: number; median_iou: number; share_iou_over_0_3: number }
export interface ReplayFire {
  fire_id: string; fire_date: string; year: number; county: string | null; area_ha_obs: number; hours: number
  ignition_est: LonLat; wind_from_deg: number; wind_kmh_mean: number; rh_min: number; tmax: number
  obs_burnable_share: number
  runs: Record<string, { area_ratio: number; iou: number; edge: boolean }>
  matched: { sim: number | null; ellipse: number | null; circle: number | null; t_star_h?: number }
  scenario: ScenarioSpec
}
export interface ValidationSummary {
  calibration: { ros_adj: number; chosen_on: string; rule: string; curve: ({ ros_adj: number } & ReplayStats)[] }
  test: { period: string } & ReplayStats
  train: ReplayStats
  fuel_mapping_alt: { description: string; alt: ReplayStats; default: ReplayStats }
  matched_area: { n: number; median_iou: { sim: number; ellipse: number; circle: number }; sim_beats_ellipse: number; sim_beats_circle: number; could_not_reach_area: number }
  fires: ReplayFire[]
}

// ---------- Fire likelihood per hexagon and month (ml/occurrence.py) ----------
export interface OccScores {
  label: string; roc_auc: number; avg_precision: number; brier: number; log_loss: number
  recall_top10: number; expected_fires: number; observed_fires: number
}
export interface OccSummary {
  task: { unit: string; target: string; n_rows: number; n_cells: number; first_month: string; last_month: string; n_fires: number; base_rate: number; test_from: number }
  features: Record<string, { feature: string; label: string }[]>
  metrics: Record<'temporal' | 'spatial', { n_test: number; base_rate: number; season: OccScores; history: OccScores; cat: OccScores }>
  importance: { feature: string; label: string; group: string; mean_abs_shap: number }[]
  group_importance: Record<string, number>
  calibration_temporal: { bin: number; mean_pred: number; observed: number; n: number }[]
  temporal_by_month: { month: number; observed: number; expected: number }[]
  temporal_by_year: { year: number; observed: number; expected: number }[]
  season_profile: { month: number; observed_rate: number; mean_pred: number }[]
  caveats: string[]
  months: string[]
  dependence_features: string[]
}
export interface OccMap {
  cells: string[]; p: (number | null)[]; p_spatial_oof?: (number | null)[]; observed: string[] | null; year: string; month: number
}
export interface OccCell {
  h3: string; month: number; typical: (number | null)[]
  series: { months: string[]; p: (number | null)[]; observed: number[] }
  expected_log_odds: number
  contributions: { feature: string; label: string; group: string; value: number | null; shap: number }[]
}

/** Theil-Sen slope per decade with its 95% interval and the Mann-Kendall p-value. */
export interface Trend { per_decade: number; lo: number; hi: number; intercept: number; tau: number; p: number; n: number; first: number; last: number }

export interface Trends {
  county: string | null
  periods: { early: [number, number]; late: [number, number] }
  annual: {
    years: number[]; modis: number[]; modis_events: number[]; modis_night_share: (number | null)[]
    modis_frp_median: (number | null)[]; modis_frp_p90: (number | null)[]; viirs: (number | null)[]
    effis_years: number[]; effis_fires: number[]; effis_area: number[]; effis_large: number[]
  }
  calendar: { modis: number[][]; effis_area: number[][]; years: number[]; effis_years: number[] }
  season: { year: number; start: number; peak: number; end: number; n: number }[]
  where: { elevation_median_m: (number | null)[]; cover_share: Record<string, (number | null)[]>; reburn_share: (number | null)[] }
  weekday: { labels: string[]; modis: number[]; modis_events: number[]; effis: number[]; p_effis: number | null; p_modis_events: number | null }
  weather: {
    years: number[]; fwi: number[]; fwi_p90: number[]; fwi30_days: number[]; tmax_anom: number[]; precip_ratio: number[]
    effis_area: (number | null)[]; modis: (number | null)[]; rho_area: number | null; p_area: number | null
  } | null
  change: { h: string; early: number; late: number }[]
  trends: Record<string, Trend | null>
  counts: { modis: number; viirs: number; effis: number }
}

export interface EnsembleValidation {
  n: number; coverage_p10_p90: number; below_p10: number; above_p90: number
  brier_ens_median: number; brier_det_median: number; brier_better_share: number
  iou_p50_median: number; iou_det_median: number; obs_in_any_median: number
  reliability: { p_lo: number; p_hi: number; cells: number; burned_share: number | null }[]
}

/** Burn-probability ensemble: one scenario run n times with its inputs drawn from their uncertainty. */
export interface EnsembleResponse {
  n: number
  members: { 'wind speed': number; 'wind direction': number; humidity: number; 'spread factor': number; 'ignition point': number; burned_ha: number; edge: boolean; spots: number; baseline_ha?: number }[]
  area_ha: { p10: number; p50: number; p90: number; mean: number; min: number; max: number }
  series: { t_min: number[]; p10: number[]; p50: number[]; p90: number[] }
  settlements: { name: string; place: string; p: number; t50_min: number }[]
  sensitivity: { factor: string; rho: number | null }[]
  perturbations: { wind_speed_sigma_log: number; wind_dir_sd_deg: number; rh_sigma_log: number; spread_factor_sigma_log10: number; ignition_radius_m: number }
  hex?: { h3_res: number; cells: string[]; p: number[]; t50: number[]; p0?: number[] }
  grid?: { bounds: [number, number, number, number]; width: number; height: number; prob: string; t50: string; prob0?: string }
  outcomes: {
    stopped_spreading: number; firebreak_breached?: number; backburn_escaped?: number; backburn_escape_ha_p50?: number
    line_km_p50?: number; line_crossed?: number
  }
  baseline?: { area_ha: EnsembleResponse['area_ha']; series: { p10: number[]; p50: number[]; p90: number[] }; stopped_spreading: number }
  comparison?: {
    saved_ha: EnsembleResponse['area_ha']; saved_pct: EnsembleResponse['area_ha']; share_better: number; share_worse: number
    settlements: { name: string; place: string; p_without: number; p_with: number }[]
  }
  validation?: { n_members: number; test?: EnsembleValidation; all?: EnsembleValidation }
  ros_adj: number
  grid_type: 'hex' | 'square'
  elapsed_s: number
}
