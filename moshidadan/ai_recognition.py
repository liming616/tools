"""DeepSeek Prompt、响应结构校验和识别协调。"""
import json
import re
import time
from dataclasses import dataclass, field

from address_parser import parse_address_safe
from source_consistency import is_grounded_value

SYSTEM_PROMPT = """
你是物流订单字段抽取器。只抽取原文中已经存在的字段，不补造、不推断、不改写。
sender_text 只能产生寄件人字段，receiver_text 只能产生收件人字段。
手机号、座机、姓名、完整地址必须逐字来自对应原文。
不要输出省、市、区县，只输出 full_address。
无法确定的字段输出空字符串。
receiver_text 的每个非空行都是一条独立收件人订单。
receivers 的数量和顺序必须与 receiver_lines 完全一致，每个接收人只能对应一个 source_indexes。
第 i 个接收人的 source_indexes 必须是 [i]。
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
    receiver_text = str(receiver_text or "")
    receiver_lines = [
        line.strip() for line in receiver_text.splitlines() if line.strip()
    ]
    return json.dumps(
        {
            "sender_text": str(sender_text or ""),
            "receiver_text": receiver_text,
            "receiver_lines": receiver_lines,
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
    if len(receivers) != receiver_line_count:
        raise ValueError("receivers 数量必须与收件人非空行数一致")
    for expected_index, row in enumerate(receivers):
        if not isinstance(row, dict):
            raise ValueError("receivers 元素必须是对象")
        indexes = row.get("source_indexes")
        if indexes != [expected_index]:
            raise ValueError("每个接收人必须对应一条独立的源文本行")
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


@dataclass
class RecognitionOutcome:
    """一次识别操作的统一结果。"""

    sender_fields: dict
    receiver_rows: list[dict]
    source: str
    warnings: list[str] = field(default_factory=list)


class RecognitionCoordinator:
    """执行 DeepSeek 优先识别并在失败时回退本地结果。"""

    def __init__(
        self,
        config,
        secret_manager,
        client_factory,
        local_sender_parser,
        local_receiver_parser,
    ):
        self._config = config or {}
        self._secret_manager = secret_manager
        self._client_factory = client_factory
        self._local_sender_parser = local_sender_parser
        self._local_receiver_parser = local_receiver_parser
        self._cooldown_until = 0.0

    def recognize_pair(self, sender_text: str, receiver_text: str) -> RecognitionOutcome:
        """识别寄件人和收件人文本，DeepSeek 失败时使用本地结果。"""
        local_sender = self._local_sender_parser(sender_text) or {}
        local_receivers = self._local_receiver_parser(receiver_text) or []
        deepseek_config = self._config.get("deepseek", {}) or {}
        if not deepseek_config.get("enabled", True):
            return RecognitionOutcome(local_sender, local_receivers, "local")
        max_chars = int(deepseek_config.get("max_input_chars", 6000))
        if len(str(sender_text or "")) + len(str(receiver_text or "")) > max_chars:
            return RecognitionOutcome(
                local_sender,
                local_receivers,
                "local",
                ["输入超过 DeepSeek 上限，已使用本地识别"],
            )
        if time.time() < self._cooldown_until:
            return RecognitionOutcome(
                local_sender,
                local_receivers,
                "local",
                ["DeepSeek 冷却中，已使用本地识别"],
            )
        resolution = self._secret_manager.resolve()
        if not resolution.value:
            return RecognitionOutcome(
                local_sender,
                local_receivers,
                "local",
                [resolution.error or "API Key 未配置"],
            )
        try:
            client = self._client_factory(resolution.value)
            payload = client.chat_json(
                SYSTEM_PROMPT,
                build_user_content(sender_text, receiver_text),
            )
            lines = [
                line for line in str(receiver_text or "").splitlines() if line.strip()
            ]
            payload = validate_ai_payload(payload, len(lines))
            return self._merge_outcome(
                payload, local_sender, local_receivers, sender_text, lines
            )
        except Exception as exc:
            cooldown = int(deepseek_config.get("cooldown_seconds", 60))
            self._cooldown_until = time.time() + max(0, cooldown)
            return RecognitionOutcome(
                local_sender,
                local_receivers,
                "local",
                ["DeepSeek 不可用，已使用本地识别: " + type(exc).__name__],
            )

    def recognize_receiver(self, receiver_text: str) -> RecognitionOutcome:
        """只识别收件人文本。"""
        return self.recognize_pair("", receiver_text)

    def _merge_outcome(
        self,
        payload,
        local_sender,
        local_receivers,
        sender_text,
        lines,
    ):
        """把 DeepSeek 结果与本地兜底结果逐字段合并。"""
        merged_sender, warnings = self._merge_sender(
            payload.get("sender", {}) or {}, local_sender or {}, sender_text
        )
        merged_receivers = []
        covered_indexes = set()
        ai_receivers = payload.get("receivers", []) or []
        for ai_row in ai_receivers:
            source_indexes = ai_row["source_indexes"]
            covered_indexes.update(source_indexes)
            local_index = source_indexes[0]
            local_row = (
                local_receivers[local_index]
                if local_index < len(local_receivers)
                else {}
            )
            source_text = "\n".join(lines[i] for i in source_indexes)
            row, row_warnings = self._merge_receiver(ai_row, local_row, source_text)
            merged_receivers.append(row)
            warnings.extend(row_warnings)
        for index, local_row in enumerate(local_receivers):
            if index in covered_indexes:
                continue
            merged_receivers.append(local_row)
            warnings.append("第 " + str(index + 1) + " 行使用本地识别")
        source = "deepseek" if not warnings else "mixed"
        return RecognitionOutcome(merged_sender, merged_receivers, source, warnings)

    @staticmethod
    def _pick_grounded(
        ai_value,
        local_value,
        field_name,
        source_text,
        warnings,
        label,
    ):
        """选择通过原文校验的 AI 值，否则回退本地有效值。"""
        value = str(ai_value or "").strip()
        fallback = str(local_value or "").strip()
        if value and not is_grounded_value(field_name, value, source_text):
            warnings.append(label + " 与原文不一致，已使用本地字段")
            value = ""
        if not value and fallback and not is_grounded_value(
            field_name, fallback, source_text
        ):
            warnings.append(label + " 本地字段也无法确认，已留空")
            return ""
        return value or fallback

    def _merge_sender(self, ai_sender, local_sender, sender_text):
        """合并寄件人字段。"""
        warnings = []
        fields = {
            "sender_name": self._pick_grounded(
                ai_sender.get("name"), local_sender.get("sender_name"),
                "name", sender_text, warnings, "寄件人姓名"
            ),
            "sender_phone": self._pick_grounded(
                ai_sender.get("phone"), local_sender.get("sender_phone"),
                "phone", sender_text, warnings, "寄件人手机"
            ),
            "sender_landline": self._pick_grounded(
                ai_sender.get("landline"), local_sender.get("sender_landline"),
                "landline", sender_text, warnings, "寄件人座机"
            ),
            "sender_address": self._pick_grounded(
                ai_sender.get("full_address"), local_sender.get("sender_address"),
                "full_address", sender_text, warnings, "寄件人地址"
            ),
            "sender_company": self._pick_grounded(
                ai_sender.get("company"), local_sender.get("sender_company"),
                "company", sender_text, warnings, "寄件人公司"
            ),
            "sender_warehouse_code": str(
                local_sender.get("sender_warehouse_code") or ""
            ),
        }
        return fields, warnings

    def _merge_receiver(self, ai_row, local_row, source_text):
        """合并单个收件人字段并重算地址组成。"""
        warnings = []
        row = {
            "name": self._pick_grounded(
                ai_row.get("name"), local_row.get("name"),
                "name", source_text, warnings, "收件人姓名"
            ),
            "phone": self._pick_grounded(
                ai_row.get("phone"), local_row.get("phone"),
                "phone", source_text, warnings, "收件人手机"
            ),
            "landline": self._pick_grounded(
                ai_row.get("landline"), local_row.get("landline"),
                "landline", source_text, warnings, "收件人座机"
            ),
            "full_address": "",
            "province": "",
            "city": "",
            "district": "",
            "items": [],
            "items_text": "",
            "notes": self._pick_grounded(
                ai_row.get("unmatched_text"), local_row.get("notes"),
                "unmatched_text", source_text, warnings, "备注"
            ),
        }
        row["full_address"] = self._pick_grounded(
            ai_row.get("full_address"), local_row.get("full_address"),
            "full_address", source_text, warnings, "收件人地址"
        )
        parsed = parse_address_safe(row["full_address"])
        row["province"] = parsed.province or ""
        row["city"] = parsed.city or ""
        row["district"] = parsed.district or ""
        return row, warnings
