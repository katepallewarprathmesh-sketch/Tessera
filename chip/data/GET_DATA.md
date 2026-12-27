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

They are stored gzipped in the workspace (`Session*.csv.gz`, 1.5 MB total instead of
11 MB). `pandas.read_csv` decompresses from the `.gz` extension on its own, so
`model/train_occupancy.py` reads them directly. To work with them by hand:

```
cd chip/data/linaige && gunzip -k *.csv.gz   # leaves the .gz files in place
```

The data is not committed to git; it is third party and re-fetchable with the curl above. `python3 model/train_occupancy.py`
rebuilds every number in `model/OCCUPANCY.md`.
