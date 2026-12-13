# 11 Trends over time

The **Trends** tab reads the platform's fire records as time series and asks what is changing: how
much burns, when in the year, at what time of day, where, and on which days of the week. Each
finding is stated with its trend and how sure it is. Code: `backend/app/trends_api.py` (served at
`/api/trends`, optionally `?county=`), `frontend/src/components/TrendsView.tsx`.

## Sources

| Source | Years | Used for | Label |
|---|---|---|---|
| NASA FIRMS MODIS active-fire detections (Terra and Aqua, 1 km) | 2001–2025 | Every multi-decade trend | observed |
| NASA FIRMS VIIRS detections (375 m) | 2012–2025 | Shown for context, never in a trend | observed |
| EFFIS mapped fires | 2016–2026 | Burned area, large fires, the weekly rhythm | observed |
| ERA5 monthly fire weather, 22 points on a 0.5° grid (chapter 10) | 2017–2026 | Summer FWI, days with FWI ≥ 30, temperature anomaly | estimated |
| Hexagon landscape table (`hex_static.csv`, H3 resolution 7, about 5 km²) | static | Elevation and land cover of each detection | derived |

Detections are kept only inside Albania (a point-in-polygon join with the county boundaries), which
also assigns each one to a county for the county filter. 19,846 MODIS and 42,376 VIIRS detections
remain.

**Why MODIS alone for trends.** VIIRS sees far smaller fires than MODIS and started in 2012. Adding
it to a 2001–2025 series would create an upward step in 2012 that is about the sensor, not the fire.
MODIS has flown, with the same 1 km footprint, through the whole period.

**Fire days, not pixels.** One large fire can trigger hundreds of MODIS pixels over several days.
The headline activity series therefore counts *fire days*: distinct pairs of H3 resolution-7
hexagon and date with at least one detection. Pixel counts are kept for the calendar.

## Trend method

Every trend is a Theil-Sen slope (the median of all pairwise slopes; Sen 1968) with its 95%
interval, reported per decade, and a Mann-Kendall test for a monotonic trend (Kendall's tau against
the year). The pair is standard for short, skewed environmental series because one extreme year
cannot drag the line. The app labels a finding **clear trend** when p < 0.05, **weak evidence** when
p < 0.1 and **no clear trend** otherwise. With 10 to 25 years, "no clear trend" often means "not
enough years yet", not "no change". The Mann-Kendall test assumes independent years; fire years
are close to independent, but serial correlation would make the p-values optimistic.

## The measures

| Panel | Measure | Notes |
|---|---|---|
| Change map | MODIS detections per year in each H3 resolution-6 cell (36 km²), 2013–2025 against 2001–2012, as log₂ of the rate ratio with half a detection a year added to both | Cells with 3 or more detections in total. Blue fewer, ember more, capped at ÷4 and ×4 |
| Satellite fire activity | MODIS fire days per year, with the Theil-Sen line; VIIRS detections ÷ 10 for context | |
| Mapped burned area | EFFIS area per year (log scale) and fires of 500 ha or more | Trend on log₁₀ area, reported as a factor per decade |
| Fire calendar | MODIS detections or EFFIS area by year and month | Log colour scale |
| Season timing | Days of the year by which 10%, 50% and 90% of each year's May–November MODIS detections had happened | May–November leaves out winter and spring field burning. Years with fewer than 30 detections are dropped |
| Night burning | Share of MODIS detections from night passes; median fire radiative power | Fires still burning at night point to drier nights and harder control |
| Land cover | Share of detections by the dominant cover of their 5 km² cell (forest; shrub and grass; cropland) | Cropland detections are mostly field and stubble burning |
| Repeat burning | Share of each year's detections in a 5 km² cell that already had one in the previous five years; median elevation of burning cells | From 2006, the first year with five years behind it |
| Weekly rhythm | EFFIS fires and MODIS fire days by weekday against an even spread, with a chi-square test | Weather has no weekly cycle, so a weekly pattern is a human signature |
| Fire weather and the season | Mean June–September FWI against the year's EFFIS burned area (Spearman rank correlation); days a month with FWI ≥ 30 and maximum-temperature anomaly per summer | Anomalies are against each point's own 2017–2025 average for that month, not a 30-year climate normal |

## What the national series show (build of 2026-12-12)

| Finding | Value | Strength |
|---|---|---|
| Summer fire weather and burned area | Spearman ρ = 0.79 over 10 seasons | clear (p = 0.006) |
| Mapped fires by weekday | Sundays +15% against an average day; Fridays and Saturdays −13% | clear (χ², p = 0.002) |
| MODIS fire days, 2001–2025 | +91 a decade on a mean of 480 a year (about +19%) | no clear trend (p = 0.20) |
| EFFIS burned area, 2016–2026 | about ×5.5 a decade | no clear trend (p = 0.12, 11 seasons) |
| Summer season start (10% of detections) | 4 days later a decade | no clear trend (p = 0.13) |
| Summer season end (90%) | 2 days earlier a decade | no clear trend (p = 0.66) |
| Night share of detections | +4.4 percentage points a decade | no clear trend (p = 0.22) |
| Repeat burning within five years | about 52% of detections; −12 points a decade | weak evidence (p = 0.10) |
| Median elevation of burning cells | +79 m a decade | no clear trend (p = 0.26) |

The strongest, best-supported results are about *what sets a bad year* and *who lights fires*, not
about a long-term trend. Burned area tracks summer fire weather closely, so a hotter, drier future
would be expected to burn more; the record is not yet long enough to show that trend by itself.
The Sunday peak in mapped fires, in data where the weather cannot have a weekly rhythm, is
consistent with most ignitions being human. For MODIS fire days the weekday test is also highly
significant, but its p-value is optimistic: the days of one long fire are not independent.

## Limits

- MODIS misses small and short fires, cloud-covered days and fires between overpasses (about four
  passes a day). Changes in detection, such as Terra's drifting orbit after 2020, can look like
  changes in fire.
- FIRMS includes agricultural and other non-forest burning; the land-cover split separates some of
  it, not all.
- The weather series are national averages of 22 ERA5 points and start in 2017; county views reuse
  the national weather.
- Every result is an association over time, not a cause.

## Reference

- Sen, P.K. (1968). Estimates of the regression coefficient based on Kendall's tau. *Journal of the
  American Statistical Association* 63, 1379–1389.
