"""Из переменного Onest (OFL-1.1) сделать два статичных шрифта для установщика: 400 и 600, только латиница, кириллица и знаки.
uv run --with fonttools python make_fonts.py"""
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from fontTools import subset

for w in (400, 600):
    f = instantiateVariableFont(TTFont("Onest-var.ttf"), {"wght": w}, inplace=False)
    o = subset.Options(); o.layout_features = ["kern", "liga", "calt"]; o.hinting = False; o.notdef_outline = True
    s = subset.Subsetter(o)
    s.populate(unicodes=list(range(0x20, 0x7F)) + list(range(0xA0, 0x100)) + list(range(0x400, 0x460)) + [0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2022, 0x2026, 0x2116, 0x2190, 0x2192, 0x2212, 0x00A0, 0x202F])
    s.subset(f)
    f.save(f"Onest-{w}.ttf")
