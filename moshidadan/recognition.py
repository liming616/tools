"""文本识别壳层：规范化 + 按行识别 + 未识别归位到备注。"""

import re

from address_parser import parse_address_safe
from parser import _cn_num_to_int, parse_order_safe

_WHITESPACE_RE = re.compile(r"\s+")
_MEASURE_WORDS = "件个盒箱套双条瓶袋包斤公斤千克吨把只本台部支张块颗粒"
_CN_NUM_CHARS = "零〇一二两三四五六七八九十百千万"
_EXPLICIT_TOTAL_RE = re.compile(
    r"(?:总件数|总共|共计|合计|总计|共)\s*[：:]?\s*"
    r"(\d+|[" + _CN_NUM_CHARS + r"]+)\s*"
    r"[" + _MEASURE_WORDS + r"]?"
)
_ITEM_QTY_RE = re.compile(
    r"(?:[xX*×]\s*(\d+)|(\d+)\s*[" + _MEASURE_WORDS + r"]|"
    r"([" + _CN_NUM_CHARS + r"]+)\s*[" + _MEASURE_WORDS + r"])"
)
_NUMBER_TOKEN = r"(?:\d+|[" + _CN_NUM_CHARS + r"]+)"
_RANGE_SEPARATOR = r"(?:-|~|～|至|到)"
_PACKAGING_RANGE_RE = re.compile(
    r"(?:每\s*[" + _MEASURE_WORDS + r"]\s*)?"
    + _NUMBER_TOKEN
    + r"\s*"
    + _RANGE_SEPARATOR
    + r"\s*"
    + _NUMBER_TOKEN
    + r"\s*["
    + _MEASURE_WORDS
    + r"](?:\s*装|/["
    + _MEASURE_WORDS
    + r"])?"
)
_PACKAGING_UNIT_SPEC_RE = re.compile(
    r"(?:(?:规格|净含量|单果)\s*[：:]?\s*)?"
    + _NUMBER_TOKEN
    + r"\s*["
    + _MEASURE_WORDS
    + r"]\s*装"
)


def normalize_text(text: str) -> str:
    """将所有换行与连续空白替换为单空格，并去除首尾空白。"""
    if not text:
        return ""
    return _WHITESPACE_RE.sub(" ", text).strip()


def recognize_line(line: str) -> dict:
    """识别单行文本，返回收件人字段、结构化地址和统一备注。"""
    parsed = parse_order_safe(line)
    addr = parse_address_safe(parsed.address or line)
    raw_item_texts = [
        str(item.get("raw") or item.get("name") or "").strip()
        for item in (getattr(parsed, "items", []) or [])
        if str(item.get("raw") or item.get("name") or "").strip()
    ]
    packaging_spec_texts = _uncovered_packaging_specs(
        raw_item_texts,
        [value for _, _, value in find_packaging_specs(line)],
    )
    fields = {
        "name": (parsed.name or "").strip(),
        "phone": (parsed.phone or "").strip(),
        "landline": (parsed.landline or "").strip(),
        "full_address": addr.full_address or (parsed.address or "").strip(),
        "province": addr.province or "",
        "city": addr.city or "",
        "district": addr.district or "",
        "items": [],
        "items_text": "",
        "delivery_product": "",
        "temperature_layer": "",
        "payment_method": "",
        "item_count": extract_item_count(line),
        "notes": merge_note_fragments(
            parsed.notes,
            *raw_item_texts,
            *packaging_spec_texts,
        ),
    }
    return fields


def find_packaging_specs(text: str) -> list:
    """返回商品包装规格区间 [(start, end, value)]。"""
    value = str(text or "")
    spans = []
    for pattern in (_PACKAGING_RANGE_RE, _PACKAGING_UNIT_SPEC_RE):
        for match in pattern.finditer(value):
            spans.append((match.start(), match.end(), match.group(0).strip()))
    spans.sort(key=lambda item: (item[0], item[1]))
    merged = []
    for start, end, raw in spans:
        if merged and start < merged[-1][1]:
            old_start, old_end, old_text = merged[-1]
            merged[-1] = (old_start, max(old_end, end), old_text)
        else:
            merged.append((start, end, raw))
    return merged


def _uncovered_packaging_specs(item_fragments, spec_fragments):
    """过滤已经包含在完整商品原文中的规格片段。"""
    items = [str(item or "").strip() for item in item_fragments]
    uncovered = []
    for spec in spec_fragments:
        value = str(spec or "").strip()
        if value and not any(value in item for item in items):
            uncovered.append(value)
    return uncovered


def merge_product_text_into_notes(notes: str, source_text: str) -> str:
    """将商品原文和包装规格补入备注，自动去重。"""
    source = str(source_text or "")
    parsed = parse_order_safe(source)
    item_fragments = [
        str(item.get("raw") or item.get("name") or "").strip()
        for item in (getattr(parsed, "items", []) or [])
        if str(item.get("raw") or item.get("name") or "").strip()
    ]
    spec_fragments = _uncovered_packaging_specs(
        item_fragments,
        [value for _, _, value in find_packaging_specs(source)],
    )
    return merge_note_fragments(notes, *item_fragments, *spec_fragments)


def extract_item_count(text: str) -> str:
    """提取总件数：明确总数优先，否则累加显式商品数量。"""
    value = str(text or "")
    explicit_values = []
    for match in _EXPLICIT_TOTAL_RE.finditer(value):
        count = _parse_count_value(match.group(1))
        if count is not None and count > 0:
            explicit_values.append(count)
    if explicit_values:
        unique_values = set(explicit_values)
        return str(explicit_values[0]) if len(unique_values) == 1 else ""

    packaging_specs = find_packaging_specs(value)
    total = 0
    for match in _ITEM_QTY_RE.finditer(value):
        if any(
            match.start() < spec_end and match.end() > spec_start
            for spec_start, spec_end, _ in packaging_specs
        ):
            continue
        raw_count = match.group(1) or match.group(2) or match.group(3) or ""
        count = _parse_count_value(raw_count)
        if count is not None and count > 0:
            total += count
    return str(total) if total > 0 else ""


def _parse_count_value(raw_count: str):
    """把阿拉伯数字或中文数字转为正整数。"""
    value = str(raw_count or "").strip()
    if not value:
        return None
    if value.isdigit():
        return int(value)
    return _cn_num_to_int(value)


def recognize_batch(text: str) -> list:
    """按非空行分段，逐行识别，返回 fields dict 列表。"""
    result = []
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            result.append(recognize_line(line))
    return result


def merge_note_fragments(*fragments) -> str:
    """拆分、去标签并去重备注片段。"""
    result = []
    seen = set()
    for fragment in fragments:
        text = str(fragment or "")
        parts = re.split(
            r"[;\n]+|\s+(?=(?:备注|留言|说明|要求|注意|标注|备忘)[：:])",
            text,
        )
        for part in parts:
            part = re.sub(
                r"^(?:备注|留言|说明|要求|注意|标注|备忘)[：:]\s*",
                "",
                part.strip(),
            )
            part = re.sub(r"\s+", " ", part).strip()
            if not part:
                continue
            key = part.casefold()
            if key in seen:
                continue
            seen.add(key)
            result.append(part)
    return "; ".join(result)


def normalize_multiline_text(text: str) -> str:
    """逐行规范化文本并保留非空行边界，用于多个收件人输入。"""
    lines = []
    for line in str(text or "").splitlines():
        normalized = normalize_text(line)
        if normalized:
            lines.append(normalized)
    return "\n".join(lines)
