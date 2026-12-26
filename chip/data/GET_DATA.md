# Getting the data

The 1,500 training digits and 297 held out digits are embedded inside
`model/npu_model.js`, so the demo and the regression harness need no download.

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
