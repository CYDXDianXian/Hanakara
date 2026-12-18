"""在线注音：结构化提取 + 本地精确回填。

大模型只负责返回“需要注音的 surface → ruby”映射，原文由 Python 逐字保留并
回填。这样模型不可能吞掉标点、空格或把 Dumb 改成 Words；任何不满足逐字规则
的映射都会被行级校验拦截并重试，最终失败行回退本地词表并标记人工核对。
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from . import reading
from .reading import KANJI_RE, strip_ruby

SYSTEM_PROMPT = (
    "你是日文歌词的“结构化注音器”，只输出 JSON，绝对不要重写原文。\n"
    "输入 JSON：{\"lines\":[{\"line\":1,\"text\":\"原文\"}],\"reference\":\"可选参考歌词\"}。\n"
    "输出 JSON：{\"lines\":[{\"line\":1,\"items\":[{\"surface\":\"貴\",\"ruby\":\"あ\"}]}]}。\n"
    "规则：\n"
    "1. items 只列出需要注音的片段，按原文出现顺序排列；未列出的假名、空格、"
    "标点（如 -、・、...、！、？）、送假名和助词全部由本地程序原样保留。"
    "禁止输出整句、解释或 Markdown。\n"
    "2. 汉字必须逐字拆分：每个 surface 必须恰好是一个汉字，一个汉字一个 item。"
    "熟字训/整体读音词必须把读音按字数合理分摊，例如："
    "貴方→{貴|あ}{方|なた}，可哀想→{可|か}{哀|わい}{想|そう}，"
    "如何→{如|いか}{何|が}，此処→{此|こ}{処|こ}。"
    "严禁把多个汉字合并成一个 surface，也严禁把全部读音塞给第一个字。\n"
    "3. 每个 ruby 只能包含该汉字本身的读音；严禁把后面的送假名或助词放进 "
    "surface 或 ruby：貴方って 只能是 貴|あ、方|なた，って 不在 items 中。\n"
    "4. 英文/外来语按单词整体注音，surface 必须与原文大小写完全一致："
    "Dumb→{Dumb|ダム}，Words→{Words|ワーズ}，DA→{DA|ダ}。"
    "英文单词不能拆成半个单词。\n"
    "5. surface 必须逐字出现在输入 text 中，不能改词、换词或调换顺序；"
    "surface 不能包含空格、标点、假名或时间戳。\n"
    "6. 数字优先按参考歌词读法；否则用假名/片假名注音，例如 {1|いち}、"
    "{2024|にせんにじゅうよん}。\n"
    "7. ruby 只能由假名、英文字母、数字或声调符号组成；"
    "禁止出现任何空格、标点、括号、斜杠、连字符。\n"
    "8. 每个有汉字/英文/数字的输入行都必须返回对应 line；没有需要注音内容的"
    "行返回空 items。line 编号必须与输入一致。只输出一个 JSON 对象，不要输出其他文字。"
)

_TS_RE = re.compile(r"^\[\d{1,3}:\d{2}(?:[.:]\d{2,3})?\]")
_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$", re.M)
_RUBY_OK_RE = re.compile(
    r"^[\u3041-\u3096\u30A1-\u30FA\u30FC-\u30FF\u3099\u309A"
    r"\uFF66-\uFF9DA-Za-z0-9]+$")
_WORD_SURFACE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9'’]*$")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_DIGITS_RE = re.compile(r"\d+")


def _clean(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = _FENCE_RE.sub("", text).strip()
    return text


def _timestamp_len(line: str) -> int:
    match = _TS_RE.match(line)
    return match.end() if match else 0


def _line_needs_annotation(line: str) -> bool:
    body = line[_timestamp_len(line):]
    return bool(KANJI_RE.search(body) or _LATIN_WORD_RE.search(body)
                or _DIGITS_RE.search(body))


def _is_ascii_word_char(ch: str) -> bool:
    return bool(ch) and ((ch.isascii() and ch.isalnum()) or ch in "'’")


def _validate_item(item: object) -> tuple[str, str, str]:
    """校验一条映射，返回 surface、ruby 与 error；error 为空表示通过。"""
    if not isinstance(item, dict):
        return "", "", "item 不是 JSON 对象"
    surface = item.get("surface", item.get("text", item.get("word", "")))
    ruby = item.get("ruby", item.get("reading", item.get("kana", "")))
    surface = str(surface or "")
    ruby = str(ruby or "")
    if not surface:
        return surface, ruby, "surface 为空"
    if not ruby:
        return surface, ruby, "ruby 为空"
    if surface != surface.strip() or any(ch.isspace() for ch in surface):
        return surface, ruby, "surface 不能包含空格"
    if any(ch in surface for ch in "{}|"):
        return surface, ruby, "surface 不能包含大括号或竖线"
    if "\\" in surface or "/" in surface:
        return surface, ruby, "surface 不能包含斜杠"
    if KANJI_RE.search(surface):
        if len(surface) != 1:
            return surface, ruby, (
                f"汉字必须逐字拆分；surface“{surface}”包含多个字符")
    else:
        if not _WORD_SURFACE_RE.fullmatch(surface):
            return surface, ruby, (
                f"surface“{surface}”必须是单个汉字或完整英文/数字单词")
    if not _RUBY_OK_RE.fullmatch(ruby):
        return surface, ruby, (
            f"ruby“{ruby}”只能包含假名、字母、数字或声调符号，且不能含标点/空格")
    return surface, ruby, ""


def _apply_line(original: str, items: list) -> tuple[str, list[str]]:
    """按顺序把 mappings 回填到原文；任何错误都返回原行，不尝试部分改写。"""
    errors: list[str] = []
    if not items:
        return original, errors
    prefix_len = _timestamp_len(original)
    cursor = prefix_len
    out: list[str] = [original[:prefix_len]]
    covered: list[tuple[int, int]] = []
    for raw in items:
        surface, ruby, error = _validate_item(raw)
        if error:
            errors.append(error)
            return original, errors
        pos = original.find(surface, cursor)
        if pos < 0:
            if original.find(surface) >= 0:
                errors.append(
                    f"surface“{surface}”的顺序不对，必须按原文出现顺序返回")
            else:
                errors.append(
                    f"surface“{surface}”不在本行原文中；不允许改词或漏字")
            return original, errors
        if not KANJI_RE.search(surface):
            before = original[pos - 1] if pos > cursor else ""
            after = original[pos + len(surface)] if pos + len(surface) < len(original) else ""
            if _is_ascii_word_char(before) or _is_ascii_word_char(after):
                errors.append(
                    f"surface“{surface}”必须覆盖完整英文/数字单词，不能拆开")
                return original, errors
        after = original[pos + len(surface):]
        kana_after = re.match(r"[\u3040-\u30FF]+", after)
        if (kana_after and len(kana_after.group(0)) >= 2
                and ruby.endswith(kana_after.group(0))):
            errors.append(
                f"ruby“{ruby}”把紧跟 surface 的送假名/助词吞进去了；"
                "只保留该词本身的读音")
            return original, errors
        out.append(original[cursor:pos])
        out.append(f"{{{surface}|{ruby}}}")
        cursor = pos + len(surface)
        covered.append((pos, cursor))
    out.append(original[cursor:])
    result = "".join(out)
    for pos in range(prefix_len, len(original)):
        if KANJI_RE.match(original[pos]) and not any(
                start <= pos < end for start, end in covered):
            errors.append(
                f"汉字“{original[pos]}”没有逐字注音，不允许漏注音或吞字")
            return original, errors
    if strip_ruby(result) != original:
        errors.append("回填后原文自动校验失败")
        return original, errors
    return result, errors


def _extract_json(text: str):
    cleaned = _clean(text)
    if not cleaned:
        raise ValueError("空响应")
    try:
        return json.loads(cleaned)
    except ValueError:
        pass
    starts = [i for i in (cleaned.find("{"), cleaned.find("[")) if i >= 0]
    for start in sorted(starts):
        try:
            value, _end = json.JSONDecoder().raw_decode(cleaned[start:])
            return value
        except ValueError:
            continue
    raise ValueError("没有找到合法 JSON")


def _entry_line_no(entry: dict) -> int | None:
    for key in ("line", "line_no", "lineNumber", "index", "n"):
        value = entry.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
    return None


def _entry_items(entry: dict) -> list:
    items = entry.get("items", entry.get("rubies", entry.get("mappings")))
    if items is None:
        items = [entry] if ("surface" in entry or "ruby" in entry) else []
    if isinstance(items, dict):
        items = [items]
    return items if isinstance(items, list) else []


def _parse_mappings(content: str, line_count: int) -> tuple[dict[int, list], list[str]]:
    """解析模型 JSON，兼容几种常见返回形状。"""
    errors: list[str] = []
    try:
        data = _extract_json(content)
    except (ValueError, TypeError) as exc:
        return {}, [f"JSON 解析失败：{exc}"]

    entries: list[tuple[int | None, list]] = []
    if isinstance(data, dict):
        raw = data.get("lines", data.get("result"))
        if raw is None and ("items" in data or "surface" in data):
            entries.append((_entry_line_no(data) or 1, _entry_items(data)))
        elif isinstance(raw, list):
            for index, entry in enumerate(raw):
                if isinstance(entry, list):
                    entries.append((index + 1, entry))
                elif isinstance(entry, dict):
                    line_no = _entry_line_no(entry)
                    if line_no is None and len(raw) == line_count:
                        line_no = index + 1
                    entries.append((line_no, _entry_items(entry)))
                else:
                    errors.append(f"lines[{index}] 不是对象或数组")
        elif any(str(k).strip().isdigit() for k in data):
            for key, value in data.items():
                if str(key).strip().isdigit():
                    entries.append((int(str(key).strip()),
                                    value if isinstance(value, list) else []))
        else:
            errors.append("缺少 lines 数组")
    elif isinstance(data, list):
        if all(isinstance(x, dict) and ("surface" in x or "ruby" in x)
               for x in data):
            entries.append((1, data))
        else:
            for index, entry in enumerate(data):
                if isinstance(entry, list):
                    entries.append((index + 1, entry))
                elif isinstance(entry, dict):
                    line_no = _entry_line_no(entry)
                    if line_no is None and len(data) == line_count:
                        line_no = index + 1
                    entries.append((line_no, _entry_items(entry)))
                else:
                    errors.append(f"第 {index + 1} 项不是对象或数组")
    else:
        errors.append("响应既不是 JSON 对象也不是数组")

    mappings: dict[int, list] = {}
    for line_no, items in entries:
        if line_no is None:
            errors.append("有 items 缺少 line 编号")
            continue
        if not (1 <= line_no <= line_count):
            errors.append(f"line {line_no} 超出范围，共 {line_count} 行")
            continue
        if line_no in mappings:
            errors.append(f"line {line_no} 重复返回")
            continue
        mappings[line_no] = items
    return mappings, errors


def _build_user_prompt(lines: list[tuple[int, str]], reference: str,
                       feedback: str = "") -> str:
    payload = {"lines": [{"line": no, "text": text} for no, text in lines]}
    if reference.strip():
        payload["reference"] = reference.strip()
    if feedback.strip():
        payload["feedback"] = feedback.strip()
    return json.dumps(payload, ensure_ascii=False)


def _chat(user: str, base_url: str, model: str, api_key: str,
          timeout: int) -> str:
    clean_base = str(base_url or "").strip()
    low = clean_base.lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        raise RuntimeError(f"无效的接口地址（仅支持 http/https）：{clean_base}")
    url = clean_base.rstrip("/") + "/chat/completions"
    payload = {
        "model": model.strip(),
        "temperature": 0.1,
        "stream": False,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ],
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key.strip()}",
                 "User-Agent": "karaoke-workbench/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"HTTP {exc.code}：{detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"网络错误：{exc.reason}") from exc
    try:
        data = json.loads(body)
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"接口返回格式不对：{body[:300]}") from exc
    return _clean(str(content or ""))


def _feedback(failures: dict[int, dict], lines: list[str]) -> str:
    parts = [
        "上一次结构化注音没有通过本地校验。请只重新返回下列失败行，"
        "严格保持原句，不要改字、吞字或吞标点："
    ]
    for index in sorted(failures):
        item = failures[index]
        parts.append(f"第 {index + 1} 行原文：{lines[index]}")
        parts.append("问题：" + str(item.get("reason") or "校验失败"))
        previous = item.get("items")
        if previous is not None:
            parts.append("上次返回的 items：" +
                         json.dumps(previous, ensure_ascii=False)[:1200])
    parts.append("只输出 JSON，不要解释。")
    return "\n".join(parts)


def _local_fallback(line: str) -> str:
    try:
        dictionary = reading.active_dictionary()[0]
        result = reading.annotate_line_strict(line, dictionary)
    except Exception:  # noqa: BLE001
        return line
    if strip_ruby(result) != line:
        return line
    return result


def annotate_online(text: str, reference: str, base_url: str, model: str,
                    api_key: str, timeout: int = 240) -> dict:
    """返回 {"text", "warnings", "retries", "fallback_lines"}。

    - 模型只返回 surface/ruby 映射；
    - 本地 Python 逐字回填，原始标点/空格/假名不经过模型；
    - 失败行最多精准重试 2 次；
    - 仍失败则本地词表严格逐字回退并标黄。
    """
    if not api_key.strip():
        raise RuntimeError("没有填写 API Key")
    if not base_url.strip() or not model.strip():
        raise RuntimeError("Base URL 或模型为空")

    lines = text.split("\n")
    needed = {i for i, line in enumerate(lines) if _line_needs_annotation(line)}
    results: list[str | None] = [None] * len(lines)
    failures: dict[int, dict] = {}

    if not needed:
        return {"text": text, "warnings": [], "retries": 0,
                "fallback_lines": []}

    content = _chat(
        _build_user_prompt([(i + 1, line) for i, line in enumerate(lines)],
                           reference),
        base_url, model, api_key, timeout)
    mappings, parse_errors = _parse_mappings(content, len(lines))

    def assess(index: int, items: list | None) -> None:
        if items is None or not items:
            if index in needed:
                reason = "该行有汉字/英文/数字，但没有返回 items"
                if parse_errors:
                    reason += "；" + "；".join(parse_errors[:2])
                failures[index] = {"reason": reason,
                                   "items": items if items is not None else None}
            else:
                results[index] = lines[index]
            return
        result, errors = _apply_line(lines[index], items)
        if errors:
            failures[index] = {"reason": "；".join(errors), "items": items}
            results[index] = None
        else:
            results[index] = result
            failures.pop(index, None)

    for index in range(len(lines)):
        assess(index, mappings.get(index + 1))

    retries = 0
    while failures and retries < 2:
        retries += 1
        request_lines = [(i + 1, lines[i]) for i in sorted(failures)]
        try:
            retry_content = _chat(
                _build_user_prompt(request_lines, reference,
                                   _feedback(failures, lines)),
                base_url, model, api_key, timeout)
        except RuntimeError as exc:
            for i in sorted(failures):
                failures[i]["reason"] = (
                    str(failures[i].get("reason") or "") +
                    f"；重试请求失败：{exc}")
            break
        retry_map, retry_errors = _parse_mappings(retry_content, len(lines))
        parse_errors = retry_errors
        for i in sorted(failures):
            if i + 1 not in retry_map:
                failures[i]["reason"] = (
                    "重试仍未返回该行 items" +
                    ("；" + "；".join(retry_errors[:2]) if retry_errors else ""))
                continue
            assess(i, retry_map[i + 1])

    warnings: list[dict] = []
    for i in sorted(failures):
        fallback = _local_fallback(lines[i])
        results[i] = fallback
        reason = str(failures[i].get("reason") or "校验失败")
        warnings.append({"line": i + 1, "reason": reason,
                         "fallback": True})

    for i, line in enumerate(lines):
        if results[i] is None:
            results[i] = line
    final_text = "\n".join(str(x) for x in results)

    # 最后一道强校验：即使回填代码有意外，也绝不能输出与原文不一致的行
    final_lines = final_text.split("\n")
    for i, original in enumerate(lines):
        if i >= len(final_lines):
            break
        if strip_ruby(final_lines[i]) != original:
            final_lines[i] = original
            if not any(w["line"] == i + 1 for w in warnings):
                warnings.append({"line": i + 1,
                                 "reason": "最终原文校验失败，已回退原文",
                                 "fallback": True})
    final_text = "\n".join(final_lines)
    return {"text": final_text, "warnings": warnings, "retries": retries,
            "fallback_lines": [w["line"] for w in warnings]}


def validate_output(source: str, output: str) -> dict:
    """强校验：去掉注音后的每一行必须与原句逐字、逐标点、逐空格一致。"""
    src_lines = source.split("\n")
    out_lines = output.split("\n")
    issues: list[dict] = []
    if len(src_lines) != len(out_lines):
        issues.append({"level": "error", "line": 0,
                       "msg": f"行数不一致：输入 {len(src_lines)} 行，输出 {len(out_lines)} 行"})
    for i, (src, out) in enumerate(zip(src_lines, out_lines), 1):
        got = strip_ruby(out)
        if got != src:
            at = next((j for j, (a, b) in enumerate(zip(src, got)) if a != b),
                      min(len(src), len(got)))
            excerpt = src[max(0, at - 6):at + 8]
            issues.append({"level": "error", "line": i,
                           "msg": f"去注音后与原文不一致，第 {at + 1} 字附近：{excerpt!r}"})
        if len(issues) >= 30:
            break
    return {"ok": not issues, "issues": issues}
