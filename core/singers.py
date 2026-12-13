"""演唱者配色库：本地 data/singers.json + 新建工程自动匹配。"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata
from pathlib import Path

from . import storage

SINGERS_PATH = storage.DATA / "singers.json"

DEFAULT_SINGERS = [
    {
        "name": "天音かなた",
        "aliases": ["天音彼方", "天音", "かなた", "Kanata"],
        "primary": "&H00E57C36&",
        "secondary": "&H000000FF&",
        "outline": "&H00000000&",
        "shadow": "&H80000000&",
    },
    {
        "name": "星街すいせい",
        "aliases": ["星街彗星", "すいせい", "Suisei"],
        "primary": "&H00ECAC7B&",
        "secondary": "&H000000FF&",
        "outline": "&H00000000&",
        "shadow": "&H80000000&",
    },
    {
        "name": "AZKi",
        "aliases": ["アズキ"],
        "primary": "&H008936FA&",
        "secondary": "&H000000FF&",
        "outline": "&H00000000&",
        "shadow": "&H80000000&",
    },
    {
        "name": "ときのそら",
        "aliases": ["时乃空", "そら", "Sora"],
        "primary": "&H00FB692A&",
        "secondary": "&H000000FF&",
        "outline": "&H00000000&",
        "shadow": "&H80000000&",
    },
]

_PUNCT_RE = re.compile(r"[\s\-_·・/\\().,，。!！?？:：;；\[\]【】『』「」]+")
_COLOR_TABLE_CALL_RE = re.compile(r'remember\("color_table"\s*,\s*\{')
_COLOR_KV_RE = re.compile(
    r'(?:\[\s*"([^"]+)"\s*\]|([^,={}"\s]+))\s*=\s*"([^"]+)"'
)
_ASS_HEX_RE = re.compile(r"H([0-9A-Fa-f]{6,8})", re.IGNORECASE)

KNOWN_SINGER_ALIASES: dict[str, list[str]] = {
    "时乃空": ["ときのそら", "Tokino Sora", "Sora"],
    "萝卜子": ["ロボ子さん", "ロボ子", "Robocosan", "Roboco"],
    "AZKi": ["アズキ"],
    "樱巫女": ["さくらみこ", "Sakura Miko", "Miko"],
    "星街彗星": ["星街すいせい", "すいせい", "Hoshimachi Suisei", "Suisei"],
    "夜空梅露": ["夜空メル", "Yozora Mel"],
    "亚绮罗森塔尔": ["アキ・ローゼンタール", "アキロゼ", "Aki Rosenthal", "Akirose"],
    "赤井心": ["赤井はあと", "はあちゃま", "Akai Haato", "Haachama"],
    "白上吹雪": ["白上フブキ", "フブキ", "Shirakami Fubuki", "Fubuki"],
    "夏色祭": ["夏色まつり", "まつり", "Natsuiro Matsuri", "Matsuri"],
    "湊阿库娅": ["湊あくあ", "あくあ", "Minato Aqua", "Aqua"],
    "紫咲诗音": ["紫咲シオン", "シオン", "Murasaki Shion", "Shion"],
    "百鬼绫目": ["百鬼あやめ", "あやめ", "Nakiri Ayame", "Ayame"],
    "癒月巧可": ["癒月ちょこ", "ちょこ", "Yuzuki Choco", "Choco"],
    "大空昴": ["大空スバル", "スバル", "Oozora Subaru", "Subaru"],
    "大神澪": ["大神ミオ", "Ookami Mio"],
    "猫又小粥": ["猫又おかゆ", "おかゆ", "Nekomata Okayu", "Okayu"],
    "戌神沁音": ["戌神ころね", "ころね", "Inugami Korone", "Korone"],
    "兔田佩克拉": ["兎田ぺこら", "ぺこら", "Usada Pekora", "Pekora"],
    "潤羽露西娅": ["潤羽るしあ", "るしあ", "Uruha Rushia", "Rushia"],
    "不知火芙蕾": ["不知火フレア", "不知火芙蕾雅", "フレア", "Shiranui Flare", "Flare"],
    "白银诺艾尔": ["白銀ノエル", "ノエル", "Shirogane Noel", "Noel"],
    "宝钟玛琳": ["宝鐘マリン", "マリン", "Houshou Marine", "Marine"],
    "天音彼方": ["天音かなた", "かなた", "Amane Kanata", "Kanata"],
    "桐生可可": ["桐生ココ", "Kiryu Coco", "Coco"],
    "角卷绵芽": ["角巻わため", "わため", "Tsunomaki Watame", "Watame"],
    "常暗永远": ["常闇トワ", "Tokoyami Towa", "Towa"],
    "姬森璐娜": ["姫森ルーナ", "ルーナ", "Himemori Luna", "Luna"],
    "雪花菈米": ["雪花ラミィ", "ラミィ", "Yukihana Lamy", "Lamy"],
    "桃铃音音": ["桃鈴ねね", "Momosuzu Nene", "Nene"],
    "狮白牡丹": ["獅白ぼたん", "ぼたん", "Shishiro Botan", "Botan"],
    "尾丸波尔卡": ["尾丸ポルカ", "ポルカ", "Omaru Polka", "Polka"],
    "魔乃阿萝耶": ["魔乃アロエ", "アロエ", "Mano Aloe", "Aloe"],
    "拉普拉斯暗黑": ["ラプラス・ダークネス", "ラプラス", "La+ Darknesss", "Laplus"],
    "鹰岭琉依": ["鷹嶺ルイ", "Takane Lui"],
    "博衣小夜璃": ["博衣こより", "こより", "Hakui Koyori", "Koyori"],
    "沙花叉克萝伊": ["沙花叉クロヱ", "クロヱ", "Sakamata Chloe", "Chloe"],
    "风真伊吕波": ["風真いろは", "いろは", "Kazama Iroha", "Iroha"],
    "火威青": ["青くん", "Hiodoshi Ao"],
    "音乃濑奏": ["音乃瀬奏", "Otonose Kanade", "Kanade"],
    "一条莉莉华": ["一条莉々華", "Ichijou Ririka", "Ririka"],
    "儒乌风亭螺钿": ["儒烏風亭らでん", "らでん", "Juufuutei Raden", "Raden"],
    "轰一": ["轟はじめ", "はじめ", "Todoroki Hajime", "Hajime"],
    "响咲莉欧娜": ["響咲リオナ", "リオナ", "Isaki Riona", "Riona"],
    "虎金妃笑虎": ["Koganei Niko", "Niko"],
    "水宫枢": ["水宮枢", "Mizumiya Su"],
    "轮堂千速": ["輪堂千速", "ちはや", "Rindo Chihaya", "Chihaya"],
    "绮绮罗罗薇薇": ["綺々羅々ヴィヴィ", "ヴィヴィ", "Kikirara Vivi", "Vivi"],
    "阿芸达栗丝": ["アユンダ・リス", "Ayunda Risu", "Risu"],
    "暮娜惑星诺瓦": ["ムーナ・ホシノヴァ", "Moona Hoshinova", "Moona"],
    "艾拉妮伊欧菲芙婷": ["アイラニ・イオフィフティーン", "Airani Iofifteen", "Iofi"],
    "克蕾西奥莉": ["クレイジー・オリー", "Kureiji Ollie", "Ollie"],
    "阿妮娅梅尔菲莎": ["アーニャ・メルフィッサ", "Anya Melfissa", "Anya"],
    "帕沃莉亚蕾内": ["パヴォリア・レイネ", "Pavolia Reine", "Reine"],
    "维斯提亚泽塔": ["ベスティア・ゼータ", "Vestia Zeta", "Zeta"],
    "卡埃拉科瓦尔斯基亚": ["カエラ・コヴァルスキア", "Kaela Kovalskia", "Kaela"],
    "可波卡娜埃露": ["こぼ・かなえる", "Kobo Kanaeru", "Kobo"],
    "森美声": ["森カリオペ", "Mori Calliope", "Calliope"],
    "小鸟游琪亚拉": ["小鳥遊キアラ", "Takanashi Kiara", "Kiara"],
    "一伊那尔栖": ["一伊那尓栖", "Ninomae Ina'nis"],
    "噶呜古拉": ["がうる・ぐら", "Gawr Gura", "Gura"],
    "华生艾米莉亚": ["ワトソン・アメリア", "Watson Amelia", "Amelia"],
    "IRyS": ["アイリス"],
    "奥罗克洛尼": ["オーロ・クロニー", "Ouro Kronii", "Kronii"],
    "七诗无铭": ["七詩ムメイ", "Nanashi Mumei", "Mumei"],
    "哈珂斯贝尔丝": ["ハコス・ベールズ", "Hakos Baelz", "Baelz"],
    "塞莱希法娜": ["セレス・ファウナ", "Ceres Fauna", "Fauna"],
    "九十九佐命": ["Tsukumo Sana", "Sana"],
    "诗织诺薇拉": ["シオリ・ノヴェラ", "Shiori Novella", "Shiori"],
    "古石碧珠": ["古石ビジュー", "Koseki Bijou", "Bijou", "Biboo"],
    "纳瑞莎雷文克罗夫特": ["ネリッサ・レイヴンクロフト", "Nerissa Ravencroft", "Nerissa"],
    "软软阿比斯加德": ["フワワ・アビスガード", "Fuwawa Abyssgard", "Fuwawa"],
    "茸茸阿比斯加德": ["モココ・アビスガード", "Mococo Abyssgard", "Mococo"],
    "伊丽莎白露丝布拉德弗雷姆": ["エリザベス・ローズ・ブラッドフレイム", "Elizabeth Rose Bloodflame"],
    "琪琪沐林": ["ジジ・ムリン", "Gigi Murin", "Gigi"],
    "塞西莉亚伊默格林": ["セシリア・イマーグリーン", "Cecilia Immergreen", "Cecilia"],
    "拉欧拉潘特拉": ["ラオーラ・パンテーラ", "Raora Panthera", "Raora"],
    "春先和香": ["春先のどか", "Harusaki Nodoka", "Nodoka"],
    "友人a": ["友人A", "えーちゃん", "A-chan"],
    "omegaalpha": ["Omegaα"],
    "谷乡元昭": ["谷郷元昭", "YAGOO"],
    "结成昨奈": ["結城さくな", "结城昨奈", "さくな", "Yuuki Sakuna", "Sakuna"],
    "神楽めあ": ["神乐mea", "Kagura Mea"],
    "田中姬": ["田中ヒメ", "Tanaka Hime", "Hime"],
    "铃木雏": ["鈴木ヒナ", "Suzuki Hina", "Hina"],
    "时雨羽衣": ["しぐれうい", "Shigure Ui"],
    "花园Serena": ["花園セレナ", "花园セレナ", "Hanazono Serena", "Serena"],
    "星川莎拉": ["星川サラ", "Hoshikawa Sara", "Sara"],
    "壹百满天原莎乐美": ["壱百満天原サロメ", "サロメ", "Hyakumantenbara Salome", "Salome"],
}


def _normalize_ass_color(value: str) -> str:
    """将 ASS color_table 里的颜色规范为 &HAABBGGRR&（兼容多余 &、小写与 6 位 hex）。"""
    match = _ASS_HEX_RE.search(str(value or ""))
    if not match:
        return "&H00FFFFFF&"
    digits = match.group(1).upper()
    if len(digits) == 6:
        return f"&H00{digits}&"
    return f"&H{digits}&"


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text or "")).lower()
    return _PUNCT_RE.sub("", text)


def _record(raw: dict) -> dict:
    aliases = raw.get("aliases") or []
    if isinstance(aliases, str):
        aliases = re.split(r"[,，、;；\s]+", aliases)
    aliases = [str(a).strip() for a in aliases if str(a).strip()]
    return {
        "name": str(raw.get("name") or "").strip(),
        "aliases": aliases,
        "primary": str(raw.get("primary") or "&H00FFFFFF&"),
        "secondary": str(raw.get("secondary") or "&H000000FF&"),
        "outline": str(raw.get("outline") or "&H00000000&"),
        "shadow": str(raw.get("shadow") or "&H80000000&"),
    }


def _load_raw() -> list[dict]:
    try:
        data = json.loads(SINGERS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("singers") or []
        if isinstance(data, list):
            out = [_record(x) for x in data if isinstance(x, dict)]
            if out:
                return out
    except (OSError, ValueError):
        pass
    defaults = [_record(x) for x in DEFAULT_SINGERS]
    builtin = Path(__file__).resolve().parent.parent / "resources" / "template_k1k2.ass"
    if not builtin.is_file():
        builtin = storage.program_dir() / "resources" / "template_k1k2.ass"
    if builtin.is_file():
        merged, _ = merge_from_ass(builtin, defaults, update_existing=False)
        return merged
    return defaults


def load() -> list[dict]:
    return _load_raw()


def save(records: list[dict]) -> None:
    SINGERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {"singers": [_record(x) for x in records]}
    SINGERS_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def palette(record: dict) -> dict:
    return {
        "singer": record.get("name") or "",
        "primary": record.get("primary") or "&H00FFFFFF&",
        "secondary": record.get("secondary") or "&H000000FF&",
        "outline": record.get("outline") or "&H00000000&",
        "shadow": record.get("shadow") or "&H80000000&",
    }


def find(name: str) -> dict | None:
    text = _normalize(name)
    if not text:
        return None
    for record in load():
        if _normalize(record.get("name")) == text:
            return record
    return None


def record_from_theme(theme: dict) -> dict:
    name = str(theme.get("singer") or "未命名")
    existing = find(name)
    if existing:
        out = dict(existing)
        for key in ("primary", "secondary", "outline", "shadow"):
            if theme.get(key):
                out[key] = str(theme[key])
        return out
    return {
        "name": name,
        "aliases": [],
        "primary": str(theme.get("primary") or "&H00FFFFFF&"),
        "secondary": str(theme.get("secondary") or "&H000000FF&"),
        "outline": str(theme.get("outline") or "&H00000000&"),
        "shadow": str(theme.get("shadow") or "&H80000000&"),
    }


def project_singers(project: dict | None) -> list[dict]:
    if not project:
        return []
    raw = project.get("singers")
    if isinstance(raw, list):
        records = [_record(x) for x in raw if isinstance(x, dict)]
        if records:
            return records
    theme = project.get("theme") or {}
    if theme.get("singer"):
        return [record_from_theme(theme)]
    return []


def save_project_singers(project: dict, records: list[dict]) -> None:
    project["singers"] = [_record(x) for x in records]


def default_actor(project: dict | None) -> str:
    """工程只有一个演唱者时，整曲默认都用这个人。"""
    records = project_singers(project)
    if len(records) == 1:
        return str(records[0].get("name") or "").strip()
    return ""


def _actor_set(value: str) -> set[str]:
    return {part.strip() for part in str(value or "").split(";")
            if part.strip()}


def normalize_line_actors(line: dict, default: str = "") -> None:
    """单人行 → 行级 actor；多人行 → 行级留空，逐音写 actor。"""
    units = line.get("units") or []
    if not units:
        return
    line_actor = str(line.get("actor") or line.get("singer") or "").strip()
    effective: list[str] = []
    for unit in units:
        actor = str(unit.get("actor") or line_actor or default or "").strip()
        effective.append(actor)
    all_names: set[str] = set()
    for actor in effective:
        all_names |= _actor_set(actor)
    if not all_names:
        return
    if len(all_names) == 1:
        name = next(iter(all_names))
        line["actor"] = name
        line.pop("singer", None)
        for unit in units:
            unit.pop("actor", None)
        return
    # 多演唱者行：行级 actor 必须留空，所有人写进逐音数据。
    line.pop("actor", None)
    line.pop("singer", None)
    for unit, actor in zip(units, effective):
        if actor:
            unit["actor"] = actor
        else:
            unit.pop("actor", None)


def normalize_pages(pages: list[dict], default: str = "") -> None:
    for page in pages or []:
        for line in page.get("lines") or []:
            normalize_line_actors(line, default)


def ensure_project_actors(project: dict) -> bool:
    """打开工程时落实单人行/多人行的 actor 规则；返回是否有改动。"""
    import copy

    default = default_actor(project)
    changed = False
    for key in ("align", "autoalign"):
        artifact = (project.get("artifacts") or {}).get(key) or {}
        pages = artifact.get("pages") or []
        if not pages:
            continue
        before = copy.deepcopy(pages)
        normalize_pages(pages, default)
        if pages != before:
            changed = True
    return changed


def match(texts: list[str]) -> dict | None:
    """在标题/歌手/文件名里模糊匹配名称或别名；返回最佳记录。"""
    blob = _normalize(" ".join(str(x or "") for x in texts))
    if not blob:
        return None
    best = None
    best_score = 0.0
    for record in load():
        terms = [record.get("name") or ""] + list(record.get("aliases") or [])
        for term in terms:
            norm = _normalize(term)
            if len(norm) < 2:
                continue
            if norm in blob:
                score = 1000.0 + len(norm) * 10
            else:
                ratio = difflib.SequenceMatcher(None, norm, blob).ratio()
                if ratio < 0.58:
                    continue
                score = ratio * 100 + len(norm)
            if score > best_score:
                best_score = score
                best = record
    return best


def _extract_color_table_body(text: str) -> str:
    match = _COLOR_TABLE_CALL_RE.search(text)
    if not match:
        return ""
    start = match.end()
    depth, i = 1, start
    while i < len(text):
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i]
        i += 1
    return ""


def _dedupe_aliases(name: str, aliases: list[str]) -> list[str]:
    seen = {_normalize(name)}
    out: list[str] = []
    for alias in aliases:
        clean = str(alias or "").strip()
        norm = _normalize(clean)
        if not clean or not norm or norm in seen:
            continue
        seen.add(norm)
        out.append(clean)
    return out


def parse_color_table_from_ass(path: str | Path) -> list[dict]:
    """解析 ASS 模板（code once color_table）里的全部演唱者与代表色。"""
    p = Path(path)
    if not p.is_file():
        return []
    try:
        text = p.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    body = _extract_color_table_body(text)
    if not body:
        return []
    entries: list[dict] = []
    seen_names: set[str] = set()
    for match in _COLOR_KV_RE.finditer(body):
        raw_name = (match.group(1) or match.group(2) or "").strip()
        raw_color = match.group(3) or ""
        norm = _normalize(raw_name)
        if not raw_name or not norm or norm in seen_names:
            continue
        seen_names.add(norm)
        aliases = _dedupe_aliases(
            raw_name, list(KNOWN_SINGER_ALIASES.get(raw_name, ())),
        )
        entries.append(_record({
            "name": raw_name,
            "aliases": aliases,
            "primary": _normalize_ass_color(raw_color),
        }))
    return entries


def merge_from_ass(
    path: str | Path,
    existing: list[dict] | None = None,
    *,
    update_existing: bool = False,
) -> tuple[list[dict], dict]:
    """将 ASS 模板 color_table 合并到给定演唱者列表（不修改原列表），返回 (合并结果, 统计)。"""
    base = [_record(x) for x in (existing if existing is not None else load())]
    entries = parse_color_table_from_ass(path)
    if not entries:
        return base, {"total": 0, "added": 0, "updated": 0, "skipped": 0}

    lookup: dict[str, int] = {}

    def _register(rec: dict, idx: int) -> None:
        for term in [rec.get("name") or "", *(rec.get("aliases") or [])]:
            norm = _normalize(term)
            if norm and norm not in lookup:
                lookup[norm] = idx

    for idx, rec in enumerate(base):
        _register(rec, idx)

    added = updated = skipped = 0
    for entry in entries:
        terms = [entry["name"], *entry.get("aliases", [])]
        hit_idx = next(
            (lookup[_normalize(t)] for t in terms if _normalize(t) in lookup),
            None,
        )
        if hit_idx is not None:
            rec = base[hit_idx]
            candidate_aliases = [entry["name"], *entry.get("aliases", [])]
            rec["aliases"] = _dedupe_aliases(
                rec["name"], [*(rec.get("aliases") or []), *candidate_aliases],
            )
            _register(rec, hit_idx)
            if update_existing:
                rec["primary"] = entry["primary"]
                updated += 1
            else:
                skipped += 1
            continue
        new_idx = len(base)
        rec = _record(entry)
        base.append(rec)
        _register(rec, new_idx)
        added += 1

    return base, {
        "total": len(entries),
        "added": added,
        "updated": updated,
        "skipped": skipped,
    }


def import_from_ass(
    path: str | Path,
    *,
    update_existing: bool = False,
) -> tuple[list[dict], dict]:
    """解析 ASS 模板并合并保存到 data/singers.json。"""
    merged, stats = merge_from_ass(path, load(), update_existing=update_existing)
    if stats["total"] > 0:
        save(merged)
    return merged, stats
