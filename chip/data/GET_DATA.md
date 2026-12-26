# Getting the data

The model itself needs nothing downloaded: `data/optdigits.tra` and `data/optdigits.tes` are
committed, and a 400 digit sample of the held out set is embedded inside `model/npu_model.js`
for the in page evaluation lab.

Those two files are the official UCI optical digits split, 3,823 training digits and 1,797 test
digits, 64 features in 0..16 plus a label, no shared rows:

```bash
curl -O https://archive.ics.uci.edu/ml/machine-learning-databases/optdigits/optdigits.tra
curl -O https://archive.ics.uci.edu/ml/machine-learning-databases/optdigits/optdigits.tes
```

`scikit-learn`'s `load_digits()` is exactly `optdigits.tes`, which is why training on it alone
used to leave the other 3,823 real digits unused.

Two optional datasets are not committed:

**MNIST test set** (the out of distribution check in `model/eval_mnist.py`):

```bash
cd chip/data
curl -O https://ossci-datasets.s3.amazonaws.com/mnist/t10k-images-idx3-ubyte.gz
curl -O https://ossci-datasets.s3.amazonaws.com/mnist/t10k-labels-idx1-ubyte.gz
gunzip -k t10k-images-idx3-ubyte.gz t10k-labels-idx1-ubyte.gz
python3 - <<'PY'
import numpy as np
x = np.frombuffer(open('t10k-images-idx3-ubyte','rb').read(), np.uint8, offset=16).reshape(-1,28,28)
y = np.frombuffer(open('t10k-labels-idx1-ubyte','rb').read(), np.uint8, offset=8)
np.save('mnist_x.npy', x); np.save('mnist_y.npy', y)
PY
```

`eval_mnist.py` expects `data/mnist_x.npy` and `data/mnist_y.npy`.
