"""The mistake ledger: what the model got wrong, and the corrections that earns it.

A model that only ever sees more measurements learns from data. A model that also reads its own
residuals can learn from being wrong, which is a different thing and a stronger claim, so it is
kept separate from the fit and it has to earn its place on a measurement like everything else.

Three corrections, each with a visible cost when it misfires:

1. **Signed bias by region.** The residual (measured minus predicted, in decades of cells) is
   kept per region, where a region is the contract, the tile length band and the size. A region
   with two measurements is not trusted on its own: its bias is shrunk towards the whole corpus's
   bias, so a single odd design cannot move a prediction by an order of magnitude.
2. **Spread calibration.** The ensemble's disagreement is compared to the errors it actually
   made, and the ratio becomes a scale factor. A model that says "within two per cent" and is
   wrong by twenty has its spread multiplied by ten until it stops saying that.
3. **Refusal.** With the spread calibrated, a threshold taken from the corpus's own distribution
   of past errors says where the model has historically been wrong by more than it has been
   right. Past that line it declines to rank the design instead of ranking it quietly.

The ledger never touches the fit. It sits on top of predictions and answers "should this number
be believed", which is the only question a ranking model is allowed to answer about itself.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from genesis.schema import ArchSpec


def region(spec: ArchSpec) -> str:
    """The coarsest grouping that still separates the corpus's real families.

    Deliberately coarse: with tens of designs, a finer region would put one measurement in each
    cell and every correction would be noise wearing a label.
    """
    f = spec.fabric
    port = getattr(f, "port", "gen0")
    kle = int(f.klen_build)
    band = "none" if kle <= 0 else ("to16" if kle <= 16 else
                                    "to32" if kle <= 32 else
                                    "to48" if kle <= 48 else "over48")
    return f"{port}/{band}/{max(f.rows, f.cols)}"


class Ledger:
    """Residuals, their corrections, and a refusal threshold that is measured rather than chosen."""

    # A ledger that acts on six residuals is a ledger that acts on noise. These two numbers are
    # the evidence thresholds below which it says nothing: eight measurements before a region
    # speaks for itself, twelve before the corpus calibrates a spread or sets a refusal line.
    MIN_REGION_ROWS = 8
    MIN_ROWS = 12

    def __init__(self, shrink: float = 3.0, quantile: float = 0.9, min_scale: float = 0.5,
                 max_scale: float = 50.0):
        self.shrink = float(shrink)
        self.quantile = float(quantile)
        self.min_scale, self.max_scale = float(min_scale), float(max_scale)
        self.rows: List[Dict[str, object]] = []

    # ------------------------------------------------------------------ recording
    def note(self, spec: ArchSpec, predicted_log_cells: float, measured_log_cells: float,
             spread: Optional[float] = None) -> Dict[str, object]:
        """Record one prediction against the measurement that answered it."""
        r = float(measured_log_cells) - float(predicted_log_cells)
        row = {"digest": spec.digest(), "name": spec.name, "region": region(spec),
               "predicted": float(predicted_log_cells), "measured": float(measured_log_cells),
               "residual": r,
               "spread": None if spread is None else float(spread)}
        self.rows.append(row)
        return row

    # ---------------------------------------------------------------- statistics
    def _bias(self, rows: Sequence[Dict[str, object]]) -> float:
        if not rows:
            return 0.0
        return float(np.median([float(r["residual"]) for r in rows]))

    def summary(self) -> Dict[str, object]:
        if not self.rows:
            return {"n": 0, "scale": 1.0, "threshold": None, "global_bias": 0.0}
        res = np.array([float(r["residual"]) for r in self.rows])
        spreads = np.array([float(r["spread"]) for r in self.rows
                            if r.get("spread") is not None])
        if len(self.rows) < self.MIN_ROWS:
            # not enough mistakes yet to say anything about the spread or the refusal line
            return {"n": len(self.rows), "global_bias": self._bias(self.rows),
                    "median_abs_residual": float(np.median(np.abs(res))),
                    "worst_abs_residual": float(np.max(np.abs(res))),
                    "scale": 1.0, "threshold": None,
                    "spread_median": float(np.median(spreads)) if spreads.size else None,
                    "regions": {}, "silent": True}
        if spreads.size >= 2:
            ratio = np.abs(res[:spreads.size]) / np.maximum(spreads, 1e-9)
            scale = float(np.clip(np.median(ratio), self.min_scale, self.max_scale))
        else:
            scale = 1.0
        threshold = float(np.quantile(np.abs(res), self.quantile))
        regions = {}
        for name in sorted({str(r["region"]) for r in self.rows}):
            sel = [r for r in self.rows if r["region"] == name]
            regions[name] = {"n": len(sel), "bias": self._bias(sel),
                             "worst": float(np.max(np.abs([float(r["residual"])
                                                           for r in sel])))}
        return {"n": len(self.rows), "global_bias": self._bias(self.rows),
                "median_abs_residual": float(np.median(np.abs(res))),
                "worst_abs_residual": float(np.max(np.abs(res))),
                "scale": scale, "threshold": threshold,
                "spread_median": float(np.median(spreads)) if spreads.size else None,
                "regions": regions}

    def bias_for(self, spec: ArchSpec) -> float:
        """The region's bias, shrunk towards the corpus's, so one design cannot own a region."""
        global_bias = self._bias(self.rows)
        if not self.rows:
            return 0.0
        sel = [r for r in self.rows if r["region"] == region(spec)]
        n = len(sel)
        if n < self.MIN_REGION_ROWS:
            # the region has not earned its own correction yet, so it borrows the corpus's
            return float(global_bias) if len(self.rows) >= self.MIN_ROWS else 0.0
        return float((n * self._bias(sel) + self.shrink * global_bias) / (n + self.shrink))

    # ---------------------------------------------------------------- corrections
    def correct(self, specs: Sequence[ArchSpec], predicted_log: np.ndarray,
                spread: np.ndarray, use_bias: bool = True,
                use_scale: bool = True, use_refusal: bool = True
                ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return corrected predictions, calibrated spreads, and where it refuses to answer."""
        s = self.summary()
        pred = np.asarray(predicted_log, dtype=float).copy()
        sd = np.asarray(spread, dtype=float).copy()
        if use_bias and self.rows:
            pred = pred + np.array([self.bias_for(x) for x in specs])
        if use_scale:
            sd = sd * float(s["scale"])
        refuse = np.zeros(len(specs), dtype=bool)
        if use_refusal and s.get("threshold") is not None and len(specs) > 1:
            # a design is refused when its spread beats the corpus's own past error line *and*
            # it is riskier than the rest of its own batch, so a batch is never refused whole
            refuse = (sd > float(s["threshold"])) & (sd > np.median(sd) * 1.2)
        return pred, sd, refuse

    def report(self) -> Dict[str, object]:
        out = self.summary()
        out["note"] = ("residuals are measured minus predicted in decades of cells; the scale "
                       "multiplies the ensemble's spread until it matches the errors it made; "
                       "the threshold is the corpus's own past error quantile and is where the "
                       "ledger refuses to rank")
        return out
