# ADR-0002: Model serving runtime — ONNX Runtime inside FastAPI

Date: 2026-11-27 · Status: Accepted 2026-11-27

## Context
The nowcast model (LSTM/TFT-style, multi-horizon quantile head) must serve ~17 gauges ×
5 lead times. Traffic is tiny (a map refresh, not an ad exchange); predictions can even be
precomputed each ingest cycle. Candidates: ONNX Runtime embedded in our FastAPI service,
TorchServe, NVIDIA Triton.

## Decision
**Export to ONNX, run with `onnxruntime` (CPU) inside the FastAPI service.** One process
serves API + model; a registered-model → ONNX export step with a numerical parity test
(PyTorch vs ONNX outputs within tolerance) gates every promotion. LightGBM baselines serve
through the same interface (predict function behind a protocol), so the API doesn't care
which rung of the model ladder is live.

## Consequences
- One container, one HPA target, trivial local dev; no GPU, no model-server config
  language — right-sized for our load and budget.
- We still get the production-ML story: registry → export → parity test → versioned
  endpoint (model version in every response).
- If we later need dynamic batching or multi-model GPU serving, Triton is the upgrade
  path; the ONNX artifact is already Triton-compatible, so nothing is wasted.
- Rejected: TorchServe (heavier, slower cold start, another service to learn for no
  benefit at this scale), Triton (overkill; GPU nodes would wreck the budget).
