# Future risk model training

The deployed forecast model consumes five features in this order:

1. Active hazard reports on the road segment
2. Road elevation in meters
3. Sine of the forecast hour
4. Cosine of the forecast hour
5. Expected rainfall in millimeters

Training labels must describe an observed outcome for the forecast horizon:
`1` means the segment became hazardous or impassable; `0` means it was observed
clear. Use verified reports or later road-clear observations. Do not train a
production model on the synthetic demo generator.

Prepare a CSV with these columns (include `observed_at` whenever available):

```text
cluster_freq,elevation,hour,rainfall_mm,label,observed_at
```

`hour` is the hour at which the forecast would have been made (0–23). The
trainer converts it to sine/cosine features to match API inference. Use data
from multiple dates and locations. When `observed_at` is present, the trainer
reserves the latest rows for a chronological holdout; without it, it uses a
random stratified holdout and prints a warning.

Train from the repository root with:

```text
python ml/forecast/forecast_train.py --data-path path/to/observed_samples.csv --out-path ml_models/forecast_model.joblib
```

The running backend reads that artifact from `/app/ml_models`; after training,
the mounted model is picked up automatically on the next forecast request.
`--synthetic` is available only for a demo and prints a warning.
