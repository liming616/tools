"""DeepSeek Prompt、响应结构校验和识别协调。"""
import json
import re

SYSTEM_PROMPT = """
你是物流订单字段抽取器。只抽取原文中已经存在的字段，不补造、不推断、不改写。
sender_text 只能产生寄件人字段，receiver_text 只能产生收件人字段。
手机号、座机、姓名、完整地址必须逐字来自对应原文。
不要输出省、市、区县，只输出 full_address。
无法确定的字段输出空字符串。
所有接收人必须返回 source_indexes，表示该订单来自 receiver_text 的哪些非空行。
严格输出 json。JSON 示例：
{
  "sender": {"name": "王五", "phone": "13700137000", "landline": "", "full_address": "北京市朝阳区", "company": "", "confidence": 0.9},
  "receivers": [{"source_indexes": [0], "name": "李四", "phone": "13900139000", "landline": "", "full_address": "上海市浦东新区", "unmatched_text": "", "confidence": 0.9}]
}
""".strip()

_PHONE_RE = re.compile(r"1[3-9]\d{9}")
_ADDRESS_RE = re.compile(r"(省|市|区|县|镇|村|路|街|道|巷|号|楼|栋|室)")
_LABEL_RE = re.compile(r"(收件人|收货人|寄件人|联系人|电话|地址)[：:]?")


def build_user_content(sender_text: str, receiver_text: str) -> str:
    """构建发送给 DeepSeek 的用户 JSON。"""
    return json.dumps(
        {
            "sender_text": str(sender_text or ""),
            "receiver_text": str(receiver_text or ""),
        },
        ensure_ascii=False,
    )


def is_order_like(text: str) -> bool:
    """判断文本是否具备订单手机号、地址或标签特征。"""
    value = str(text or "")
    return bool(
        _PHONE_RE.search(value)
        or _ADDRESS_RE.search(value)
        or _LABEL_RE.search(value)
    )


def validate_ai_payload(payload: dict, receiver_line_count: int) -> dict:
    """校验 DeepSeek 响应的必要结构，不判断字段内容真实性。"""
    if not isinstance(payload, dict):
        raise ValueError("DeepSeek 顶层必须是对象")
    sender = payload.get("sender")
    receivers = payload.get("receivers")
    if not isinstance(sender, dict):
        raise ValueError("sender 必须是对象")
    if not isinstance(receivers, list):
        raise ValueError("receivers 必须是数组")
    for row in receivers:
        if not isinstance(row, dict):
            raise ValueError("receivers 元素必须是对象")
        indexes = row.get("source_indexes")
        if not isinstance(indexes, list) or not indexes:
            raise ValueError("source_indexes 必须是非空数组")
        for index in indexes:
            if not isinstance(index, int) or index < 0 or index >= receiver_line_count:
                raise ValueError("source_indexes 越界")
        for key in ("name", "phone", "landline", "full_address", "unmatched_text"):
            value = row.get(key, "")
            if value is not None and not isinstance(value, str):
                raise ValueError(key + " 必须是字符串")
        confidence = row.get("confidence")
        if confidence is not None and not isinstance(confidence, (int, float)):
            raise ValueError("confidence 必须是数字")
    for key in ("name", "phone", "landline", "full_address", "company"):
        value = sender.get(key, "")
        if value is not None and not isinstance(value, str):
            raise ValueError("sender." + key + " 必须是字符串")
    return payload
