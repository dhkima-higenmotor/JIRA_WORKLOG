# -*- coding: utf-8 -*-
import sys, io, json, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

html_src = open(r"C:/Users/dhkima/AppData/Local/hermes/cache/scratch/wr_roster_clean.html", encoding="utf-8").read()
for sno in ("212142", "212105", "212244"):
    i = html_src.find(sno)
    print(f"=== context around {sno} ===")
    print(html_src[i:i+900].replace("\n", " ")[:900])
    print()
