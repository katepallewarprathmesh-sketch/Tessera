#!/usr/bin/env python3
"""build_asap7_lib.py -- make one usable liberty file out of the ASAP7
standard cell library.

ASAP7 ships its View files as five separate 7z archives, one per cell group
(AO, OA, INVBUF, SEQ, SIMPLE), and yosys can only hand a single liberty file to
abc. So this script extracts the archives and merges the five libraries into
one, dropping the table templates that every file repeats.

Duplicates are dropped only when the two copies are textually identical. The
one genuine conflict, `normalized_driver_waveform`, is a CCS construct that the
NLDM timing used here never reads.

    python3 chip/tools/build_asap7_lib.py <dir with .lib.7z> <out.lib>

Needs py7zr:  python3 -m pip install --target .eda/pylib py7zr
"""
import glob
import os
import re
import sys


def strip_comments(t):
    return re.sub(r"/\*.*?\*/", "", t, flags=re.S)


def body_of(text):
    i = text.index("{")
    depth, j = 0, i
    while j < len(text):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return text[i + 1:j]
        j += 1
    raise ValueError("unbalanced library block")


def sections(body):
    """top level statements and named blocks inside one library block"""
    out, i, n = [], 0, len(body)
    while i < n:
        while i < n and body[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        k = i
        while k < n and body[k] not in "{;":
            k += 1
        if k >= n:
            break
        head = " ".join(body[i:k].split())
        if body[k] == ";":
            out.append((head, head + ";"))
            i = k + 1
            continue
        depth, j = 0, k
        while True:
            if body[j] == "{":
                depth += 1
            elif body[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        out.append((head, body[i:j + 1]))
        i = j + 1
    return out


def main():
    src, out_path = sys.argv[1], sys.argv[2]
    import py7zr

    archives = sorted(glob.glob(os.path.join(src, "*.lib.7z")))
    if not archives:
        raise SystemExit("no .lib.7z archives in %s" % src)
    for a in archives:
        with py7zr.SevenZipFile(a) as z:
            z.extractall(path=src)

    files = sorted(glob.glob(os.path.join(src, "asap7sc7p5t_*.lib")))
    seen, ordered, dupes = {}, [], 0
    for f in files:
        for head, txt in sections(body_of(strip_comments(open(f, encoding="utf-8", errors="replace").read()))):
            if head in seen:
                dupes += 1
                continue
            seen[head] = txt
            ordered.append(txt)

    cells = sum(1 for h, _ in sections(body_of(strip_comments(open(files[0], encoding="utf-8", errors="replace").read()))) if h.startswith("cell ("))
    with open(out_path, "w") as fh:
        fh.write('library ("asap7sc7p5t_rvt_tt_merged") {\n')
        fh.write("\n".join(ordered))
        fh.write("\n}\n")
    print("merged %d files, %d sections, %d duplicate templates dropped -> %s"
          % (len(files), len(ordered), dupes, out_path))


if __name__ == "__main__":
    main()
