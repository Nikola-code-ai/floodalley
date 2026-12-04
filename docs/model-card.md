# Model card — floodalley nowcast (`lstm-20261204-acd4f21`, MLflow `floodalley-nowcast` v1)

> ⚠️ Experimental student project, **not an official warning system**. Follow the National
> Weather Service and local emergency management. Turn Around, Don't Drown. This model's
> output must never be read as "safe".

## Intended use
Short-range (15–180 min) river-stage nowcasts for 15 USGS gauges in the San Marcos and
Blanco basins (HUC8 12100203), shown on a map with an uncertainty band and the chance of
reaching each gauge's alarm threshold. For situational awareness, teaching and
portfolio demonstration. **Not** for evacuation, road-closure or any life-safety decision.

## Model
- **Architecture:** LSTM encoder (48 units) over the last 6 h of 15-min steps (stage change
  vs now, basin rain, max cell rain, upstream rise, missing-data mask) + an MLP over 22
  context features; multi-horizon quantile head → P10/P50/P90 at +15/30/60/120/180 min.
  ~40k parameters. Trained with pinball loss, rows where the river moves weighted ×5.
- **Targets:** stage change scaled per gauge by (alarm threshold − median stage), so one
  pooled model serves all gauges. Exceedance probabilities come from a split-normal fit
  through the three quantiles.
- **Serving:** exported to ONNX (opset via torch 2.15 dynamo exporter; parity 3e-8),
  run by ONNX Runtime in the API. The ONNX file is what was evaluated below.
- **Reproduce:** `make train` (config `configs/train.yaml`; CPU, ~1 h, 4.5 GB cap).

## Data
| Input | Source | Notes |
|---|---|---|
| Gauge stage, 15-min | USGS Water Data OGC API (IV), 15 gauges | one reference series per gauge (see "data issues") |
| Basin rainfall | NOAA MRMS hourly QPE (dynamical.org archive, CC BY 4.0) averaged over each gauge's NLDI upstream basin | windows 1 h … 30 d on a dense hourly clock |
| Upstream gauges | river-network order in `configs/aoi.yaml` | max 1 h / 3 h rise of the nearest gauged sites upstream |
| Thresholds | NWS action stage (NWPS) where defined, else 99th-percentile stage (**unofficial**) | |

**Split (time- and event-blocked, never random rows):** test = calendar years **2015**
(Memorial Day + Halloween floods — the replay events) and **2025**; validation = 2021;
training = 2014-11 … 2026 minus those years. 875k training rows after subsampling quiet
periods (5% kept). Scaling statistics use training years only.

## Results on the held-out years (all 15 gauges, event library = threshold crossings)
| Metric | **LSTM (served)** | LightGBM | rate of rise | persistence |
|---|---|---|---|---|
| Event-window MAE, +60 min | 0.14 ft | **0.11** | 0.13 | 0.22 |
| Event-window MAE, +120 min | 0.32 ft | **0.25** | 0.30 | 0.43 |
| Event-window MAE, +180 min | 0.47 ft | **0.40** | 0.51 | 0.63 |
| Median NSE across gauges, +180 min | 0.93 | **0.94** | 0.86 | 0.92 |
| Median lead time, +60 min alarm | **45 min** | 15 | 30 | 0 |
| Median lead time, +180 min alarm | **105 min** | 75 | **105** | 0 |
| POD / FAR, +180 min alarm | 0.78 / 0.16 | 0.76 / **0.09** | 0.96 / 0.37 | — |
| CSI, +180 min alarm | 0.51 | **0.58** | 0.24 | — |

Persistence's POD/CSI (0.95) is a metric artifact: its "alarm" fires the moment the river
itself crosses — zero lead time, which is no warning at all. **Lead time is the honest
headline**, and every model is compared on it.

### Did the sequence model beat LightGBM? No — documented why
The M5 bar was "beat LightGBM at 60–180 min leads, or document why not". On accuracy it
did not: LightGBM has lower event-window error at every lead and a better CSI. What the
LSTM adds is **earlier warnings** (45 vs 15 min median at +60 min; 105 vs 75 at +180)
at the price of more false alarms (FAR 0.16 vs 0.09). Likely reasons:
1. **Little to learn from the sequence beyond the lags.** The context features already
   contain six stage lags and rain windows; the 6-hour sequence adds shape, which helps
   timing (lead) but not magnitude.
2. **Overfitting to a few big events.** Validation loss bottomed out at epoch 2 of 30; the
   training years hold only a handful of large floods per gauge.
3. **Rare extremes.** Both test years contain floods larger than anything in training.

The LSTM is served anyway because the product's job is *warning time*, and its
probabilities feed the "chance of reaching action stage" UI — but the trade-off is
stated here, not hidden. Next experiments: dropout + weight decay, a longer (24 h)
sequence at hourly resolution, LightGBM-as-feature stacking, and the river-network GNN
(stretch) so upstream crests propagate explicitly.

### Calibration (exceedance of the alarm threshold, test years)
| Forecast probability | 10–20% | 20–30% | 30–40% | 40–50% | 50–60% | 70–80% | 80–90% |
|---|---|---|---|---|---|---|---|
| Observed, +60 min | 5% | 14% | 17% | 30% | 50% | 71% | 81% |
| Observed, +180 min | 5% | 13% | 19% | 32% | 55% | 82% | 89% |

Reliable above ~50%; **over-warns between 10% and 50%** (a "15%" verified about 5% of the
time). For a life-safety-adjacent display, erring this direction is deliberate-ish, but a
post-hoc isotonic calibration is the obvious next step.

## The replay: Memorial Day 2015 at Wimberley (held-out)
| Time (CDT, May 23) | Stage | Model: chance of action stage within 3 h | Model P50 / P90 in 3 h | Actual in 3 h |
|---|---|---|---|---|
| 6:00 PM | 5.0 ft | 20% (map: **Watch**) | 6.5 / 11.9 ft | 5.2 ft |
| 8:00 PM | 5.0 ft | 30% | 7.3 / 13.7 ft | 17.1 ft |
| 9:00 PM | 5.2 ft | 47% | 9.6 / 17.2 ft | 32.4 ft |
| 10:00 PM | 5.8 ft | 59% | 10.6 / 16.3 ft | **40.2 ft (record crest)** |

The model raised a Watch ~4 h before the river crossed action stage (≈10:15 PM) while
the gauge was still flat — the rain and upstream signals carried it. But it
**under-forecast the magnitude badly** (10.6 ft median vs 40.2 ft): the record crest is
far outside the training distribution. Across all test-year events, +180 min crest errors
for the largest floods were −8 to −14 ft, with one over-forecast (Blanco at San Marcos,
Halloween 2015: 66 ft predicted vs 42.5 ft).

## Known failure modes
- **Record floods are under-forecast.** Treat any Watch during heavy rain as a reason to
  check NWS, not as a magnitude estimate.
- **Missing or stale data.** No forecast is shown when the gauge feed is >2 h old; rain
  windows report their actual radar coverage (`rain_hours_covered`).
- **Unofficial thresholds** (99th percentile) at gauges without NWS categories are
  statistical, not impact-based.
- **Dual-datum sensors.** USGS published two stage series on different datums at some
  gauges (Fischer from Dec 2023: +18.3 ft offset, interleaved). Ingestion follows the
  earliest-started instantaneous series; a new series appearing at another gauge would
  need the same check (`floodalley freshness` won't catch it — the flip detector in
  docs/learning-notes.md will).
- **No NWPS benchmark yet.** Official NWS forecasts exist for few of these flashy gauges;
  comparing against them is open work.

## Ethical and safety notes
Public data only (USGS, NOAA/NWS, WBD); no personal data. NOAA/NWS data is not
NOAA-endorsed and modified data is not presented as original NOAA data. Every UI surface
and assistant answer carries the disclaimer; the assistant is guardrailed never to call
anything "safe" (CI-tested).
