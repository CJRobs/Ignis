# 04 Fire Weather Index

The six codes of the Canadian Forest Fire Weather Index System (FFMC, DMC, DC, ISI, BUI, FWI) are
computed in this project from daily ERA5 reanalysis, using the standard Van Wagner (1987) equations.
The equations are standard; the inputs are not: daily extremes stand in for noon observations, rain
is summed over the calendar day, and the codes start from fixed values on the first day of each
series. The codes describe regional fire weather around each fire and are labelled estimated.

Code: `pipeline/fwi.py` (equations), `pipeline/weather.py` (inputs and series), tested in
`tests/test_phases_2_7.py::test_fwi_reference_day`.

## What the codes mean

| Code | Tracks | Inputs | Typical response time |
|---|---|---|---|
| FFMC | Moisture of litter and fine dead fuel | temperature, humidity, wind, rain, yesterday's FFMC | about a day |
| DMC | Moisture of loosely compacted organic layers | temperature, humidity, rain, month (day length), yesterday's DMC | about two weeks |
| DC | Moisture of deep compact organic layers; seasonal drought | temperature, rain, month (day length), yesterday's DC | weeks to months |
| ISI | Expected rate of spread | FFMC, wind | same day |
| BUI | Total fuel available | DMC, DC | same day |
| FWI | Fire intensity | ISI, BUI | same day |

FFMC, DMC and DC carry over from day to day, so each needs a run of earlier days. ISI, BUI and FWI
are computed fresh each day from the others.

## Inputs used here

The standard system expects weather observed at local noon and rain over the 24 hours to noon. This
project uses ERA5 daily values from the Open-Meteo archive API, for the fire's ERA5 cell, in local
time (Europe/Tirane):

| Standard input | Used here | Effect |
|---|---|---|
| Noon temperature | Daily maximum 2 m temperature (`temperature_2m_max`) | Warmer than noon on most days |
| Noon relative humidity | Daily minimum relative humidity (`relative_humidity_2m_min`), clamped to 0-100 | Drier than noon |
| Noon 10 m wind speed | Daily maximum 10 m wind speed (`wind_speed_10m_max`) | Windier than noon |
| 24 h rain to noon | Daily precipitation sum over the calendar day (`precipitation_sum`), missing treated as 0 | Rain timing shifted by up to half a day |

docs/DATA.md calls this "a noon proxy". Because daily extremes are hotter, drier and windier than
noon values, the codes here are likely to run somewhat higher than codes computed from true noon
observations at the same place. That matters if they are compared with published FWI values (for
example from EFFIS or Copernicus), but not for the model, which only uses them relative to each
other.

## Series and start-up

Fires are grouped by ERA5 cell and year (`pipeline/weather.py`). Each group gets one continuous daily
series that starts on **1 March** of the fire year or **90 days before the group's first fire**,
whichever is earlier, and ends at the group's last fire. The codes are run over that series from the
standard spring start-up values:

| Code | Start value |
|---|---|
| FFMC | 85 |
| DMC | 6 |
| DC | 15 |

So every fire has at least 90 days of spin-up; across the 2,488 fires the spin-up length runs from
90 to 401 days, median 183 (`fwi_spinup_days` in `fire_weather.csv`).

Simplifications against the standard Canadian practice:

- **No start-up rule.** The standard starts the codes after snowmelt or after several warm days in
  spring. Here they start on a fixed date (1 March or earlier) whatever the weather.
- **No overwintering of the Drought Code.** When a series starts in autumn or winter (fires early in
  the year), the codes simply run through the winter. With at least 90 days of spin-up the FFMC and
  DMC have long forgotten their start values; the DC, which responds over months, is the code most
  affected by the start date.
- **Day-length factors for about 46°N.** DMC and DC use the standard monthly day-length tables
  (`DMC_DAYLENGTH`, `DC_DAYLENGTH`), which are the usual choice in Europe. Albania lies at about
  39.6° to 42.7°N; no latitude adjustment is made.
- **Missing days.** If any input for a day is missing, the day is skipped: no codes are written for
  it and the previous codes carry forward to the next complete day.

## The equations

`pipeline/fwi.py` follows Van Wagner (1987). In outline:

- **FFMC** (`ffmc_step`): convert yesterday's FFMC to moisture content; if rain > 0.5 mm, add rain
  wetting (with the extra term above 150% moisture), capped at 250%; compute the drying and wetting
  equilibrium moistures from temperature and humidity; move moisture towards the relevant
  equilibrium at a rate set by humidity, wind and temperature; convert back, bounded 0 to 101.
- **DMC** (`dmc_step`): if rain > 1.5 mm, apply the rain reduction (three regimes of yesterday's DMC:
  ≤ 33, 33-65, > 65); add drying `1.894 (T + 1.1)(100 − H) Le × 10⁻⁴` with T floored at −1.1 °C and
  Le the month's day length.
- **DC** (`dc_step`): if rain > 2.8 mm, apply the rain reduction; add half the potential
  evapotranspiration `0.36 (T + 2.8) + Lf`, floored at 0, with T floored at −2.8 °C.
- **ISI** (`isi_calc`): `0.208 × exp(0.05039 W) × f(FFMC)`.
- **BUI** (`bui_calc`): the standard two-branch formula combining DMC and DC.
- **FWI** (`fwi_calc`): from ISI and BUI through the duff function and the final
  `exp(2.72 (0.434 ln B)^0.647)` transform when B > 1.

## Check against a published example

`test_fwi_reference_day` runs one day from the start-up values with the first day of the Van Wagner
and Pickett (1985) worked example (17 °C, 42% humidity, 25 km/h wind, no rain, April) and checks the
results to within 0.2: FFMC 87.7, DMC 8.5, DC 19.0, ISI 10.9, FWI 10.1. This checks the equations, not
the choice of inputs described above.

## Where the codes are used

- As six of the 15 weather inputs to the large-fire model (02-features.md, 03-ml-model.md).
- As the fire-weather logistic and linear baselines (FWI with maximum wind and minimum humidity).
- In the risk layer's reference day (median FWI of July-August fires: 38.4).
- Merged into each fire's record by the backend (`backend/app/data.py`), so they are served with the
  fire (`GET /api/fires/{fire_id}`) for display in the History tab.

The simulator does **not** use the FWI codes. It estimates dead fuel moisture separately from hourly
temperature and humidity (05-spread-simulator.md).
