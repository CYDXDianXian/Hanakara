"""从 JMdict_e.gz 生成内置轻量词表与运行期完整词表。

用法:
    python tools/build_light_dict.py JMdict_e.gz resources/dict_light.json.gz

JMdict 数据版权：CC BY-SA 4.0，EDRDG（见 resources/JMDICT_NOTICE.txt）。
"""
from __future__ import annotations

import gzip
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

KANJI_RE = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")
LIGHT_PRI = {"news1", "news2", "ichi1", "ichi2", "spec1", "spec2", "gai1", "gai2"}
PRI_RE = re.compile(r"^nf\d{2}$")


def iter_entries(path: Path):
    with gzip.open(path, "rb") as fh:
        for event, elem in ET.iterparse(fh, events=("end",)):
            if elem.tag != "entry":
                continue
            yield elem
            elem.clear()


def first_reading(entry) -> str:
    for r_ele in entry.findall("r_ele"):
        reb = r_ele.findtext("reb")
        if reb:
            return reb.strip()
    return ""


def kanji_forms(entry):
    for k_ele in entry.findall("k_ele"):
        keb = k_ele.findtext("keb")
        if not keb:
            continue
        pri = {p.text.strip() for p in k_ele.findall("ke_pri") if p.text}
        yield keb.strip(), pri


def build(path: Path) -> tuple[dict, dict]:
    light: dict[str, str] = {}
    full: dict[str, str] = {}
    for entry in iter_entries(path):
        reading = first_reading(entry)
        if not reading or not KANJI_RE.search(reading) is None:
            pass
        if not reading:
            continue
        for keb, pri in kanji_forms(entry):
            if not keb or not KANJI_RE.search(keb):
                continue
            full.setdefault(keb, reading)
            common = pri & LIGHT_PRI or any(PRI_RE.match(p) for p in pri)
            if common and len(keb) <= 8:
                light.setdefault(keb, reading)
    return light, full


def main(argv: list[str]) -> int:
    src = Path(argv[1]) if len(argv) > 1 else Path("JMdict_e.gz")
    out = Path(argv[2]) if len(argv) > 2 else Path("resources/dict_light.json.gz")
    light, full = build(src)
    out.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out, "wt", encoding="utf-8", compresslevel=9) as fh:
        json.dump({"v": 1, "source": "JMdict_e", "entries": light}, fh,
                  ensure_ascii=False, separators=(",", ":"))
    print(f"light: {len(light)} entries -> {out} ({out.stat().st_size/1024:.0f} KB)")
    print(f"full : {len(full)} entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
