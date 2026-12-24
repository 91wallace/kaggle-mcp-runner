# Experiment Report: tabular-cv-baseline-003

- Status: completed
- Kernel: `<owner>/<slug>`
- Input dataset: `<owner>/<dataset-slug>`
- Hardware: CPU (`enable_internet: false`)
- Runtime: 142.6 s

## Key Metrics (5-Fold CV)

| Metric | Current Run | Previous Baseline | Delta |
|---|---:|---:|---:|
| RMSE | 0.4182 | 0.4296 | -0.0114 |
| MAE | 0.3019 | 0.3110 | -0.0091 |
| R2 | 0.8745 | 0.8663 | +0.0082 |

## Findings

1. Feature scaling and missing-value indicators reduced fold variance across all 5 splits.
2. No fold diverged; worst fold RMSE was 0.4251.
3. Full out-of-fold predictions were saved to `oof_predictions.parquet` (3.84 MB) for optional disk download.

## Next Steps

1. Run a feature-ablation pass on CPU using the same dataset version to confirm which group drives the RMSE drop.
2. Keep `oof_predictions.parquet` on disk only if error analysis requires row-level inspection.
