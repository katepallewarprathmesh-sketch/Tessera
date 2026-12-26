#!/usr/bin/env python3
"""Inline the generated model into the page template -> /home/user/npu-1.html"""
import pathlib
here = pathlib.Path(__file__).parent
tpl = (here / 'npu-1.template.html').read_text()
model = (here / 'npu_model.js').read_text()
out = tpl.replace('//__NPU_MODEL__', model)
assert '//__NPU_MODEL__' not in out
dest = here.parent.parent / 'npu-1.html'
dest.write_text(out)
print(f"wrote {dest}  ({len(out)/1024:.1f} KB)")
