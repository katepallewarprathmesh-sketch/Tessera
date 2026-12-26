# Getting the LINAIGE data

Real thermal array recordings, 31,035 frames, 5 sessions, 3 rooms, 10 fps, labelled 0 to 3 people.
Paper: https://arxiv.org/abs/2304.06059  Dataset: https://www.kaggle.com/datasets/francescodaghero/linaige

No account is needed:

```
cd chip/data
curl -sL -o linaige.zip "https://www.kaggle.com/api/v1/datasets/download/francescodaghero/linaige"
unzip -o linaige.zip -d linaige && rm linaige.zip
```

Five CSVs land in `chip/data/linaige/`. Columns: `timestamp, thermistor, pixel0..pixel63,
people_number, confidence`. Pixel and thermistor values are degrees C in quarter degree steps,
`confidence` is `e` or `h` (keep `e` only), `people_number` is the label.

The CSVs are not committed; they are 11 MB of third party data. `python3 model/train_occupancy.py`
rebuilds every number in `model/OCCUPANCY.md`.
