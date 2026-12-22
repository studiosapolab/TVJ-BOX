#!/usr/bin/env python3
import os
src = '/d/projects/MX9 4K (RK3229)/multitool.img'
dst = '/dev/sdc'
bufsize = 4 * 1024 * 1024
with open(src, 'rb') as fsrc, open(dst, 'wb') as fdst:
    total = os.path.getsize(src)
    written = 0
    while True:
        buf = fsrc.read(bufsize)
        if not buf: break
        fdst.write(buf)
        written += len(buf)
        pct = written * 100 / total
        if written % (64 * 1024 * 1024) < bufsize:
            print(f'\r{pct:.1f}% ({written}/{total})', end='', flush=True)
    fdst.flush()
    os.fsync(fdst.fileno())
print(f'\nDone: {written} bytes')