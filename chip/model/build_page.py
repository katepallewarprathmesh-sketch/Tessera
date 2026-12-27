#!/usr/bin/env python3
"""Inline the generated model into the page template -> index.html (and npu-1.html).

index.html is the page Vercel deploys and the page the repository tracks, so it is written
here rather than copied by hand. npu-1.html is kept as the same content under the name the
older tooling in chip/tools expects; it is gitignored.
"""
import pathlib

here = pathlib.Path(__file__).parent
tpl = (here / 'npu-1.template.html').read_text()
model = (here / 'npu_model.js').read_text()
out = tpl.replace('//__NPU_MODEL__', model)
assert '//__NPU_MODEL__' not in out, 'the model placeholder survived'
assert 'silicon.html' in out, 'the cross page nav is missing from the template'

root = here.parent.parent
for name in ('index.html', 'npu-1.html'):
    dest = root / name
    dest.write_text(out)
print(f"wrote {root/'index.html'}  ({len(out)/1024:.1f} KB)")
