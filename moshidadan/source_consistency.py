"""严格原文一致性校验工具。"""
import unicodedata

_FIELDS = ("name", "phone", "landline", "full_address", "company", "unmatched_text")


def normalize_consistency_text(text: str) -> str:
    """移除空白和标点并统一全半角，用于严格包含比较。"""
    value = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return "".join(
        ch for ch in value
        if not ch.isspace() and not unicodedata.category(ch).startswith("P")
    )


def normalize_phone_digits(text: str) -> str:
    """仅保留数字，用于手机号和座机比较。"""
    value = unicodedata.normalize("NFKC", str(text or ""))
    return "".join(ch for ch in value if ch.isdigit())


def is_grounded_value(field_name: str, value: str, source_text: str) -> bool:
    """判断字段值是否来源于对应原文。"""
    candidate = str(value or "").strip()
    if not candidate:
        return True
    if field_name in ("phone", "landline"):
        digits = normalize_phone_digits(candidate)
        return bool(digits) and digits in normalize_phone_digits(source_text)
    return normalize_consistency_text(candidate) in normalize_consistency_text(source_text)


def validate_extracted_fields(fields: dict, source_text: str) -> list[str]:
    """返回所有与来源原文不一致的字段错误。"""
    errors = []
    for name in _FIELDS:
        value = str((fields or {}).get(name) or "").strip()
        if value and not is_grounded_value(name, value, source_text):
            errors.append(name + " 与原文不一致")
    return errors
