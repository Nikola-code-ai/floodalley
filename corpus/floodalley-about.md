---
id: floodalley-about
title: "About floodalley: what the map and forecasts mean"
publisher: floodalley project (methodology)
url: https://github.com/Nikola-code-ai/floodalley/blob/main/docs/model-card.md
retrieved: 2026-12-03
---

## Not an official warning system
floodalley is an experimental student project, not an official warning system. Always follow
the National Weather Service, local emergency management, and Turn Around, Don't Drown. It
never declares a river, road or crossing safe — a forecast below a threshold only means this
model does not currently expect the threshold to be crossed, and conditions change quickly.

## What is forecast
For each USGS stream gauge, a neural network (an LSTM trained on 2014–2025 gauge and radar
records) forecasts river stage 15, 30, 60, 120 and 180 minutes ahead. It gives three numbers
per lead time: a low case (10th percentile), a middle estimate (median), and a high case (90th
percentile). The shaded band on the chart spans the low and high cases.

## Inputs
The model sees the last 6 hours of the gauge's own readings, rainfall over the gauge's
upstream drainage basin estimated by NOAA MRMS radar (last hour through last 30 days), and
how fast the nearest upstream gauges are rising. Forecast quality is worst for storms unlike
anything in the training record and when radar or gauge data is missing.

## Thresholds
Where the NWS defines an action stage for a gauge, floodalley uses it. Where it does not, the
project uses the gauge's 99th-percentile stage as an unofficial high-water mark, always
labelled "unofficial".
