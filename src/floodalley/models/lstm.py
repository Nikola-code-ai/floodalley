"""PyTorch nowcast model (model ladder rung 3): LSTM encoder + context MLP, multi-horizon
quantile head (P10/P50/P90 at +15/30/60/120/180 min), trained with pinball loss.

Deliberately small (~40k parameters): ~15 gauges x 10 years is not a big-data problem,
it trains on a laptop CPU in minutes, and it exports to a tiny ONNX file.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import numpy as np
import torch
from torch import nn

from floodalley.models import features as F

log = logging.getLogger(__name__)


class NowcastNet(nn.Module):
    def __init__(self, n_ctx: int, n_seq: int, hidden: int = 48) -> None:
        super().__init__()
        self.n_h = len(F.HORIZON_STEPS)
        self.n_q = len(F.QUANTILES)
        self.lstm = nn.LSTM(n_seq, hidden, batch_first=True)
        self.ctx = nn.Sequential(nn.Linear(n_ctx, 64), nn.ReLU())
        self.head = nn.Sequential(
            nn.Linear(hidden + 64, 128), nn.ReLU(), nn.Linear(128, self.n_h * self.n_q)
        )

    def forward(self, seq: torch.Tensor, ctx: torch.Tensor) -> torch.Tensor:
        _, (h, _) = self.lstm(seq)
        z = torch.cat([h[-1], self.ctx(ctx)], dim=1)
        out: torch.Tensor = self.head(z).reshape(-1, self.n_h, self.n_q)
        return out


def pinball(pred: torch.Tensor, y: torch.Tensor, w: torch.Tensor) -> torch.Tensor:
    """pred [B,H,Q], y [B,H] (NaN = no target), w [B]."""
    q = torch.tensor(F.QUANTILES, dtype=pred.dtype).view(1, 1, -1)
    mask = ~torch.isnan(y)
    err = torch.nan_to_num(y).unsqueeze(-1) - pred
    loss = torch.maximum(q * err, (q - 1) * err).mean(-1)  # [B,H]
    loss = loss * mask * w.unsqueeze(-1)
    return loss.sum() / (mask * w.unsqueeze(-1)).sum().clamp(min=1.0)


def train(
    ctx: np.ndarray,
    seq: np.ndarray,
    y: np.ndarray,
    w: np.ndarray,
    val: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray],
    epochs: int = 10,
    batch: int = 1024,
    lr: float = 2e-3,
    threads: int = 2,
    seed: int = 0,
    hidden: int = 48,
    patience_max: int = 5,
) -> tuple[NowcastNet, list[dict[str, float]]]:
    torch.manual_seed(seed)
    torch.set_num_threads(threads)  # leave the laptop usable
    model = NowcastNet(ctx.shape[1], seq.shape[2], hidden=hidden)
    opt = torch.optim.Adam(model.parameters(), lr=lr)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs)
    t_ctx, t_seq = torch.from_numpy(ctx), torch.from_numpy(seq)
    t_y, t_w = torch.from_numpy(y), torch.from_numpy(w)
    v_ctx, v_seq, v_y, v_w = (torch.from_numpy(a) for a in val)
    rng = np.random.default_rng(seed)
    history: list[dict[str, float]] = []
    best, best_state, patience = float("inf"), None, 0
    for epoch in range(epochs):
        t0 = time.time()
        model.train()
        perm = torch.from_numpy(rng.permutation(len(t_y)))
        total, n = 0.0, 0
        for i in range(0, len(perm), batch):
            idx = perm[i : i + batch]
            loss = pinball(model(t_seq[idx], t_ctx[idx]), t_y[idx], t_w[idx])
            opt.zero_grad()
            loss.backward()  # type: ignore[no-untyped-call]
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            total += float(loss) * len(idx)
            n += len(idx)
        sched.step()
        model.eval()
        with torch.no_grad():
            vl = [
                float(
                    pinball(
                        model(v_seq[j : j + 8192], v_ctx[j : j + 8192]),
                        v_y[j : j + 8192],
                        v_w[j : j + 8192],
                    )
                )
                * len(v_y[j : j + 8192])
                for j in range(0, len(v_y), 8192)
            ]
        val_loss = sum(vl) / max(len(v_y), 1)
        history.append({"epoch": epoch, "train_loss": total / n, "val_loss": val_loss})
        log.info(
            "epoch %d train %.4f val %.4f (%.0fs)", epoch, total / n, val_loss, time.time() - t0
        )
        if val_loss < best - 1e-5:
            best, patience = val_loss, 0
            best_state = {k: v.clone() for k, v in model.state_dict().items()}
        else:
            patience += 1
            if patience >= patience_max:
                break
    if best_state is not None:
        model.load_state_dict(best_state)
    return model, history


def export_onnx(model: NowcastNet, n_ctx: int, n_seq: int, path: Path) -> None:
    model.eval()
    seq = torch.zeros(2, F.SEQ_LEN, n_seq)
    ctx = torch.zeros(2, n_ctx)
    batch = torch.export.Dim("batch")
    torch.onnx.export(
        model,
        (seq, ctx),
        str(path),
        input_names=["seq", "ctx"],
        output_names=["q"],
        dynamic_shapes={"seq": {0: batch}, "ctx": {0: batch}},
        dynamo=True,
        external_data=False,
    )
