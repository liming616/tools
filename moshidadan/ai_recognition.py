"""DeepSeek Prompt、响应结构校验和识别协调。"""
import json
import re
import time
from dataclasses import dataclass, field

from address_parser import parse_address_safe
from deepseek_client import DeepSeekResponseError
from parser import parse_order_safe
from recognition import extract_item_count, merge_product_text_into_notes
from source_consistency import is_grounded_value, normalize_consistency_text

SYSTEM_PROMPT = """
你是物流订单字段抽取器。只抽取原文中已经存在的字段，不补造、不推断、不改写。
sender_text 只能产生寄件人字段，receiver_text 只能产生收件人字段。
手机号、座机、姓名、完整地址必须逐字来自对应原文。
不要输出省、市、区县，只输出 full_address。
无法确定的字段输出空字符串。
商品名称、包装规格、规格范围和数量描述不能作为核心字段时，必须完整放入 unmatched_text。
receiver_text 的每个非空行都是一条独立收件人订单。
receivers 的数量和顺序必须与 receiver_lines 完全一致，每个接收人只能对应一个 source_indexes。
第 i 个接收人的 source_indexes 必须是 [i]。
严格输出 json。JSON 示例：
{
  "sender": {"name": "王五", "phone": "13700137000", "landline": "", "full_address": "北京市朝阳区", "company": "", "confidence": 0.9},
  "receivers": [{"source_indexes": [0], "name": "李四", "phone": "13900139000", "landline": "", "full_address": "上海市浦东新区", "unmatched_text": "", "confidence": 0.9}]
}
""".strip()

SPLIT_SYSTEM_PROMPT = """
你是物流收件人文本切分器。只负责切分，不提取字段、不改写、不补造。
输入可能包含一个或多个收件人信息。请按姓名、电话、地址之间的自然边界切分。
每个切分片段必须保留原文内容，只能去除片段首尾空白。
如果没有把握切分，只返回一个片段，不能丢弃原文。
严格输出 json。JSON 示例：
{"receivers":["张三 13800138000 北京市朝阳区","李四 13900139000 上海市浦东新区"]}
""".strip()

SMART_SYSTEM_PROMPT = """
你是物流订单字段抽取器。输入可能是包含多个收件人的连续文本。
先按姓名、电话、地址之间的自然边界切分成多个独立收件人，再逐条抽取字段。
只抽取原文中存在的字段，不补造、不推断、不改写。
每个收件人必须返回对应 source_text，source_text 必须逐字来自输入原文。
手机号、座机、姓名、完整地址必须来自对应 source_text。
商品名称、包装规格、规格范围和数量描述不能作为核心字段时，必须完整放入 unmatched_text。
无法确定的字段输出空字符串。
严格输出 json。JSON 示例：
{
  "sender": {"name": "王五", "phone": "13700137000", "landline": "", "full_address": "北京市朝阳区", "company": "", "confidence": 0.9},
  "receivers": [
    {"source_text": "张三 13800138000 北京市朝阳区", "name": "张三", "phone": "13800138000", "landline": "", "full_address": "北京市朝阳区", "unmatched_text": "", "confidence": 0.9},
    {"source_text": "李四 13900139000 上海市浦东新区", "name": "李四", "phone": "13900139000", "landline": "", "full_address": "上海市浦东新区", "unmatched_text": "", "confidence": 0.9}
  ]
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


def validate_split_payload(payload: dict, source_text: str) -> dict:
    """校验智能切分结构，确保每个片段来自原文。"""
    if not isinstance(payload, dict):
        raise ValueError("切分结果顶层必须是对象")
    receivers = payload.get("receivers")
    if not isinstance(receivers, list) or not receivers:
        raise ValueError("切分结果 receivers 必须是非空数组")
    if len(receivers) > 50:
        raise ValueError("切分结果数量超过上限")
    normalized_source = normalize_consistency_text(source_text)
    returned_counts = {}
    for value in receivers:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("切分片段必须是非空字符串")
        normalized = normalize_consistency_text(value)
        if not normalized or normalized not in normalized_source:
            raise ValueError("切分片段与原文不一致")
        returned_counts[normalized] = returned_counts.get(normalized, 0) + 1
        if returned_counts[normalized] > normalized_source.count(normalized):
            raise ValueError("切分片段返回次数超过原文")
    return payload


def validate_smart_ai_payload(payload: dict, source_text: str) -> dict:
    """校验连续文本智能识别结果和 source_text 来源。"""
    if not isinstance(payload, dict):
        raise ValueError("DeepSeek 顶层必须是对象")
    sender = payload.get("sender")
    receivers = payload.get("receivers")
    if not isinstance(sender, dict):
        raise ValueError("sender 必须是对象")
    if not isinstance(receivers, list) or not receivers:
        raise ValueError("receivers 必须是非空数组")
    if len(receivers) > 50:
        raise ValueError("receivers 数量超过上限")
    normalized_source = normalize_consistency_text(source_text)
    returned_counts = {}
    for row in receivers:
        if not isinstance(row, dict):
            raise ValueError("receivers 元素必须是对象")
        source_value = str(row.get("source_text") or "").strip()
        normalized = normalize_consistency_text(source_value)
        if not normalized or normalized not in normalized_source:
            raise ValueError("source_text 与原文不一致")
        returned_counts[normalized] = returned_counts.get(normalized, 0) + 1
        if returned_counts[normalized] > normalized_source.count(normalized):
            raise ValueError("source_text 返回次数超过原文")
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
class SplitOutcome:
    """DeepSeek 智能切分结果。"""

    lines: list[str]
    source: str
    warnings: list[str] = field(default_factory=list)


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
        self._cached_client = None
        self._cached_api_key = ""

    def recognize_pair(self, sender_text: str, receiver_text: str) -> RecognitionOutcome:
        """DeepSeek 启用时独占识别；未启用时才调用本地识别。"""
        deepseek_config = self._config.get("deepseek", {}) or {}
        if not deepseek_config.get("enabled", True):
            local_sender = self._local_sender_parser(sender_text) or {}
            local_receivers = self._local_receiver_parser(receiver_text) or []
            return RecognitionOutcome(local_sender, local_receivers, "local")
        max_chars = int(deepseek_config.get("max_input_chars", 6000))
        if len(str(sender_text or "")) + len(str(receiver_text or "")) > max_chars:
            return RecognitionOutcome(
                {},
                [],
                "error",
                ["输入超过 DeepSeek 上限，未使用本地兜底"],
            )
        if time.time() < self._cooldown_until:
            return RecognitionOutcome(
                {},
                [],
                "error",
                ["DeepSeek 冷却中，未使用本地兜底"],
            )
        resolution = self._secret_manager.resolve()
        if not resolution.value:
            return RecognitionOutcome(
                {},
                [],
                "error",
                [resolution.error or "API Key 未配置，未使用本地兜底"],
            )
        lines = [
            line for line in str(receiver_text or "").splitlines() if line.strip()
        ]
        try:
            client = self._get_client(resolution.value)
            payload = client.chat_json(
                SYSTEM_PROMPT,
                build_user_content(sender_text, receiver_text),
            )
            payload = validate_ai_payload(payload, len(lines))
            return self._merge_outcome(payload, {}, [], sender_text, lines)
        except (ValueError, DeepSeekResponseError) as exc:
            return self._fallback_receiver_to_notes(
                lines, "DeepSeek 返回结构不可信: " + type(exc).__name__
            )
        except Exception as exc:
            cooldown = int(deepseek_config.get("cooldown_seconds", 60))
            self._cooldown_until = time.time() + max(0, cooldown)
            return RecognitionOutcome(
                {},
                [],
                "error",
                ["DeepSeek 识别失败，未使用本地兜底: " + type(exc).__name__],
            )

    def split_receivers(self, receiver_text: str) -> SplitOutcome:
        """使用 DeepSeek 将一段剪贴板文本切分为多条收件人文本。"""
        source = str(receiver_text or "").strip()
        deepseek_config = self._config.get("deepseek", {}) or {}
        if not source:
            return SplitOutcome([], "error", ["收件人原文为空"])
        if not deepseek_config.get("enabled", True):
            lines = [line.strip() for line in source.splitlines() if line.strip()]
            return SplitOutcome(lines, "local", [])
        max_chars = int(deepseek_config.get("max_input_chars", 6000))
        if len(source) > max_chars:
            return SplitOutcome([], "error", ["输入超过 DeepSeek 上限"])
        if time.time() < self._cooldown_until:
            return SplitOutcome([], "error", ["DeepSeek 冷却中"])
        resolution = self._secret_manager.resolve()
        if not resolution.value:
            return SplitOutcome(
                [],
                "error",
                [resolution.error or "API Key 未配置"],
            )
        try:
            client = self._get_client(resolution.value)
            payload = client.chat_json(
                SPLIT_SYSTEM_PROMPT,
                json.dumps({"receiver_text": source}, ensure_ascii=False),
            )
            payload = validate_split_payload(payload, source)
            lines = [value.strip() for value in payload["receivers"]]
            return SplitOutcome(lines, "deepseek", [])
        except (ValueError, DeepSeekResponseError) as exc:
            return SplitOutcome(
                [],
                "error",
                ["DeepSeek 切分结构不可信: " + str(exc)],
            )
        except Exception as exc:
            cooldown = int(deepseek_config.get("cooldown_seconds", 60))
            self._cooldown_until = time.time() + max(0, cooldown)
            return SplitOutcome(
                [],
                "error",
                ["DeepSeek 切分失败: " + type(exc).__name__],
            )

    def recognize_smart(self, sender_text: str, receiver_text: str) -> RecognitionOutcome:
        """一次完成连续文本切分和字段抽取。"""
        deepseek_config = self._config.get("deepseek", {}) or {}
        if not deepseek_config.get("enabled", True):
            local_sender = self._local_sender_parser(sender_text) or {}
            local_receivers = self._local_receiver_parser(receiver_text) or []
            return RecognitionOutcome(local_sender, local_receivers, "local")
        source = str(receiver_text or "").strip()
        max_chars = int(deepseek_config.get("max_input_chars", 6000))
        if len(str(sender_text or "")) + len(source) > max_chars:
            return RecognitionOutcome(
                {}, [], "error", ["输入超过 DeepSeek 上限，未使用本地兜底"]
            )
        if time.time() < self._cooldown_until:
            return RecognitionOutcome(
                {}, [], "error", ["DeepSeek 冷却中，未使用本地兜底"]
            )
        resolution = self._secret_manager.resolve()
        if not resolution.value:
            return RecognitionOutcome(
                {},
                [],
                "error",
                [resolution.error or "API Key 未配置，未使用本地兜底"],
            )
        try:
            client = self._get_client(resolution.value)
            payload = client.chat_json(
                SMART_SYSTEM_PROMPT,
                json.dumps(
                    {
                        "sender_text": str(sender_text or ""),
                        "receiver_text": source,
                    },
                    ensure_ascii=False,
                ),
            )
            payload = validate_smart_ai_payload(payload, source)
            return self._merge_smart_outcome(payload, sender_text)
        except (ValueError, DeepSeekResponseError) as exc:
            return RecognitionOutcome(
                {},
                [],
                "error",
                ["DeepSeek 智能识别结构不可信: " + str(exc)],
            )
        except Exception as exc:
            cooldown = int(deepseek_config.get("cooldown_seconds", 60))
            self._cooldown_until = time.time() + max(0, cooldown)
            return RecognitionOutcome(
                {},
                [],
                "error",
                ["DeepSeek 智能识别失败，未使用本地兜底: " + type(exc).__name__],
            )

    def _merge_smart_outcome(self, payload, sender_text):
        """合并连续文本智能识别结果。"""
        merged_sender, warnings = self._merge_sender(
            payload.get("sender", {}) or {}, {}, sender_text
        )
        rows = []
        for ai_row in payload.get("receivers", []) or []:
            source_text = str(ai_row.get("source_text") or "").strip()
            row, row_warnings = self._merge_receiver(ai_row, {}, source_text)
            rows.append(row)
            warnings.extend(row_warnings)
        source = "deepseek" if not warnings else "mixed"
        return RecognitionOutcome(merged_sender, rows, source, warnings)

    @staticmethod
    def _fallback_receiver_to_notes(lines, warning):
        """AI 响应不可信时清空收件人字段，并把每行原文放入备注。"""
        rows = []
        for line in lines:
            rows.append(
                {
                    "name": "",
                    "phone": "",
                    "landline": "",
                    "full_address": "",
                    "province": "",
                    "city": "",
                    "district": "",
                    "items": [],
                    "items_text": "",
                    "item_count": extract_item_count(line),
                    "notes": line,
                }
            )
        return RecognitionOutcome({}, rows, "mixed", [warning])

    def recognize_receiver(self, receiver_text: str) -> RecognitionOutcome:
        """只识别收件人文本。"""
        return self.recognize_pair("", receiver_text)

    def prewarm(self) -> None:
        """后台预热 DeepSeek TLS 连接，失败不影响正式识别。"""
        deepseek_config = self._config.get("deepseek", {}) or {}
        if not deepseek_config.get("enabled", True):
            return
        resolution = self._secret_manager.resolve()
        if not resolution.value:
            return
        try:
            client = self._get_client(resolution.value)
            prewarm = getattr(client, "prewarm", None)
            if callable(prewarm):
                prewarm()
        except Exception:
            pass

    def close(self) -> None:
        """释放缓存客户端及其持久连接。"""
        client = self._cached_client
        self._cached_client = None
        self._cached_api_key = ""
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    def _get_client(self, api_key):
        """按 API Key 复用客户端，Key 变化时重建。"""
        if self._cached_client is None or self._cached_api_key != api_key:
            self.close()
            self._cached_client = self._client_factory(api_key)
            self._cached_api_key = api_key
        return self._cached_client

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

    def _merge_sender(self, ai_sender, local_sender, sender_text):
        """DeepSeek 启用时只使用 AI 寄件人字段。"""
        warnings = []
        fields = {
            "sender_name": self._pick_ai_value(
                ai_sender.get("name"), sender_text, warnings, "寄件人姓名", "name"
            ),
            "sender_phone": self._pick_ai_value(
                ai_sender.get("phone"), sender_text, warnings, "寄件人手机", "phone"
            ),
            "sender_landline": self._pick_ai_value(
                ai_sender.get("landline"), sender_text, warnings, "寄件人座机", "landline"
            ),
            "sender_address": self._pick_ai_value(
                ai_sender.get("full_address"),
                sender_text,
                warnings,
                "寄件人地址",
                "full_address",
            ),
            "sender_company": self._pick_ai_value(
                ai_sender.get("company"),
                sender_text,
                warnings,
                "寄件人公司",
                "company",
            ),
            "sender_warehouse_code": "",
        }
        return fields, warnings

    @staticmethod
    def _pick_ai_value(ai_value, source_text, warnings, label, field_name):
        """只接受来源于原文的 AI 字段，失败时留空而不是回填本地值。"""
        value = str(ai_value or "").strip()
        if not value:
            return ""
        grounded = is_grounded_value(field_name, value, source_text)
        address_like = field_name != "full_address" or bool(_ADDRESS_RE.search(value))
        if not grounded or not address_like:
            warnings.append(label + " 不可信，已留空")
            return ""
        return value

    def _merge_receiver(self, ai_row, local_row, source_text):
        """只使用可信的 AI 收件人字段；AI 失败信息放入备注。"""
        warnings = []
        name = self._pick_ai_value(
            ai_row.get("name"), source_text, warnings, "收件人姓名", "name"
        )
        phone = self._pick_ai_value(
            ai_row.get("phone"), source_text, warnings, "收件人手机", "phone"
        )
        landline = self._pick_ai_value(
            ai_row.get("landline"), source_text, warnings, "收件人座机", "landline"
        )
        full_address = self._pick_ai_value(
            ai_row.get("full_address"),
            source_text,
            warnings,
            "收件人地址",
            "full_address",
        )
        ai_core_present = bool(name or phone or landline or full_address)
        local_order = parse_order_safe(source_text) if ai_core_present else None
        if local_order:
            if not name:
                name = str(local_order.name or "").strip()
            full_address = self._prefer_complete_address(
                full_address,
                local_order.address,
                source_text,
            )
        if not ai_core_present:
            warnings.append("DeepSeek 未返回有效收件人信息，原文已放入备注")
        notes = str(ai_row.get("unmatched_text") or "").strip()
        if not ai_core_present:
            notes = source_text
        elif not is_grounded_value("unmatched_text", notes, source_text):
            notes = str(local_row.get("notes") or "").strip()
        notes = merge_product_text_into_notes(notes, source_text)
        parsed = parse_address_safe(full_address)
        row = {
            "name": name,
            "phone": phone,
            "landline": landline,
            "full_address": full_address,
            "province": parsed.province or "",
            "city": parsed.city or "",
            "district": parsed.district or "",
            "items": [],
            "items_text": "",
            "item_count": extract_item_count(source_text),
            "notes": notes,
        }
        return row, warnings

    @staticmethod
    def _prefer_complete_address(ai_address, local_address, source_text):
        """AI 地址截断或缺失时，使用同源且更完整的本地候选。"""
        ai_value = str(ai_address or "").strip()
        local_value = str(local_address or "").strip()
        if not local_value or not is_grounded_value(
            "full_address",
            local_value,
            source_text,
        ):
            return ai_value
        if not ai_value:
            return local_value

        ai_normalized = normalize_consistency_text(ai_value)
        local_normalized = normalize_consistency_text(local_value)
        if (
            ai_normalized
            and local_normalized
            and ai_normalized in local_normalized
            and len(ai_normalized) < len(local_normalized)
        ):
            return local_value
        return ai_value
