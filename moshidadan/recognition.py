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
        "notes": merge_note_fragments(parsed.notes, *raw_item_texts),
    }
    return fields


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

    total = 0
    for match in _ITEM_QTY_RE.finditer(value):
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
