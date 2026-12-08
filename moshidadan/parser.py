"""
订单信息解析器 - 从微信聊天文本中提取订单字段
生产版 — 带完整输入校验与异常保护

支持的格式示例:
  张三
  13812345678
  北京市朝阳区xxx路xxx号
  商品A x2
  商品B x1

  收货人：张三
  电话：13812345678
  地址：北京市朝阳区xxx路xxx号
  商品：商品A*2，商品B*1

  张三 13812345678 北京朝阳区xxx 衣服M码红色1件 裤子L码蓝色2件
"""

import re
import logging
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger("moshidadan.parser")


@dataclass
class OrderInfo:
    """订单信息"""
    name: str = ""
    phone: str = ""
    landline: str = ""  # 座机，与手机分开存储
    address: str = ""
    items: list[dict] = field(default_factory=list)  # [{name, spec, qty, price}]
    notes: str = ""
    raw: str = ""  # 原始文本


# ---------- 预编译正则 ----------

# 手机号（中国大陆）
RE_PHONE = re.compile(r'1[3-9]\d{9}')

# 固话
RE_LANDLINE = re.compile(r'(?:\d{3,4}-)?\d{7,8}')

# 带边界的固话（避免从手机号中截取子串）
RE_LANDLINE_BOUNDED = re.compile(r'(?<!\d)(?:(?:\d{3,4}-)?\d{7,8})(?!\d)')

# 姓名模式（中文姓名主体或带常见称谓，前面可能有标签）
NAME_HONORIFIC_SUFFIXES = ("女士", "先生", "小姐", "老师", "师傅", "经理", "主任")
_NAME_HONORIFIC_RE = re.compile(
    r'(?:' + '|'.join(NAME_HONORIFIC_SUFFIXES) + r')$'
)
RE_NAME_TAGGED = re.compile(
    r'(?:收货人|收件人|联系人|客户|姓名|名字|下单人)[：:]\s*([一-龥]{2,8})'
)
RE_NAME_STANDALONE = re.compile(r'^([一-龥]{2,3})$', re.MULTILINE)

# 电话标签
RE_PHONE_TAGGED = re.compile(
    r'(?:电话|手机|联系方式|号码|联系电话|手机号|手机号码|联系)[：:]\s*(\d[\d\-]{6,15})'
)

# 手机标签（语义独立：只填手机字段）
RE_MOBILE_TAGGED = re.compile(
    r'(?:手机|手机号|手机号码)[：:]\s*(\d[\d\-]{6,15})'
)

# 座机标签（语义独立：只填座机字段）
RE_LANDLINE_TAGGED = re.compile(
    r'(?:座机|固话|座机电话)[：:]\s*(\d[\d\-]{6,15})'
)

# 地址标签（贪婪匹配到行尾）
RE_ADDRESS_TAGGED = re.compile(
    r'(?:地址|收货地址|收件地址|邮寄地址|送达地址|详细地址)[：:]\s*(.+)'
)

# 省份开头匹配地址（无标签情况）
PROVINCES = "北京|天津|上海|重庆|河北|山西|辽宁|吉林|黑龙江|江苏|浙江|安徽|福建|江西|山东|河南|湖北|湖南|广东|广西|海南|四川|贵州|云南|西藏|陕西|甘肃|青海|宁夏|新疆|内蒙古"
# 地址允许的中隔与门牌符号，保留原文参与完整地址识别
ADDRESS_BODY_CHARS = r"一-龥\dA-Za-z·•・.．#/－\-"
RE_ADDRESS_PROVINCE = re.compile(
    rf'(?<![一-龥A-Za-z0-9])((?:{PROVINCES})(?:省|市|自治区|特别行政区)?[{ADDRESS_BODY_CHARS}]+(?:市|区|县|镇|乡|村|路|街|道|巷|号|楼|栋|单元|室|层|座|弄|园|苑|小区|大厦|广场|公寓|花园)[{ADDRESS_BODY_CHARS}]*)'
)

# 商品行模式
RE_PRODUCT_LINE = re.compile(
    r'(?:商品|产品|货物|物品|下单|订单|购买|订购)[：:]\s*(.+)'
)

# 单个商品提取: "商品名 x2" / "商品名*2" / "商品名 2件/个/盒/箱"
RE_ITEM_QTY = re.compile(
    r'([一-龥a-zA-Z0-9\s\w]+?)\s*[xX\*×]\s*(\d+)'
)
RE_ITEM_QTY_CN = re.compile(
    r'([一-龥a-zA-Z0-9]+?)\s*(\d+)\s*(?:件|个|盒|箱|套|双|条|瓶|袋|包|斤|公斤|千克|吨|把|只|本|台|部|支|张|块|颗|粒)'
)

# 中文数字（用于识别「两箱」「三斤」这类中文数量）
CN_NUM_CHARS = "零〇一二两三四五六七八九十百千万"

# 量词（件/个/箱/斤/条…，用于区分物品与姓名）
MEASURE_WORDS = "件个盒箱套双条瓶袋包斤公斤千克吨把只本台部支张块颗粒"

# 中文数量 + 量词（如「两箱大桃」→ 大桃 x2）
RE_ITEM_QTY_CN_NUM = re.compile(
    rf'^([{CN_NUM_CHARS}]+)\s*([{MEASURE_WORDS}]+)\s*(.+)$'
)

# 常见姓氏（用于 4 字 token 的姓名/物品判别）
COMMON_SURNAMES = set(
    "王李张刘陈杨赵黄周吴徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖"
    "田董潘袁蔡蒋余于杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦付"
    "方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向"
    "汤成康施文洪"
)

# 可配置百家姓（来自 app_config.surname_list，由 configure_surnames 注入）
_configured_single_surnames: set[str] = set()
_configured_compound_surnames: set[str] = set()


def configure_surnames(config: dict) -> None:
    """从应用配置加载百家姓列表，按单姓/复姓分类。

    配置值示例: "赵,钱,孙,李,欧阳,司马,..."
    未配置或配置为空时清空自定义姓氏，回退到内置 COMMON_SURNAMES。
    """
    global _configured_single_surnames, _configured_compound_surnames
    _configured_single_surnames = set()
    _configured_compound_surnames = set()
    raw = str((config or {}).get("surname_list", "") or "").strip()
    if not raw:
        return
    for item in raw.split(","):
        surname = item.strip()
        if len(surname) == 1:
            _configured_single_surnames.add(surname)
        elif len(surname) >= 2:
            _configured_compound_surnames.add(surname)

_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _cn_num_to_int(s: str) -> Optional[int]:
    """中文数字转整数（一到九千九百九十九）。无法解析返回 None。"""
    if not s:
        return None
    total = 0
    section = 0
    number = 0
    for ch in s:
        if ch in _CN_DIGIT:
            number = _CN_DIGIT[ch]
        elif ch in _CN_UNIT:
            unit = _CN_UNIT[ch]
            if number == 0:
                number = 1  # 处理「十」「十五」等
            section += number * unit
            number = 0
            if unit == 10000:
                total += section * 10000
                section = 0
        else:
            return None
    total += section + number
    return total if total > 0 else None


def _is_surname_name(name: str) -> bool:
    """判断姓名是否命中姓氏列表（复姓匹配前两字，单姓匹配首字）。"""
    if len(name) >= 2 and name[:2] in _configured_compound_surnames:
        return True
    if name and name[0] in _configured_single_surnames:
        return True
    return bool(name) and name[0] in COMMON_SURNAMES


def _match_name_candidate(tok: str) -> Optional[str]:
    """判断 token 是否像姓名，保留称谓并返回完整姓名。"""
    parts = _extract_name_parts(tok)
    if not parts:
        return None
    full_name, name_core, _has_honorific = parts
    if re.search(rf'^[{CN_NUM_CHARS}]+[{MEASURE_WORDS}]', name_core):
        return None
    if len(name_core) >= 2 and name_core[:2] in _configured_compound_surnames:
        return full_name
    if name_core and name_core[0] in _configured_single_surnames:
        return full_name
    if name_core and name_core[0] in COMMON_SURNAMES:
        return full_name
    if len(name_core) <= 3:
        return full_name
    return None

# 备注标签
RE_NOTES = re.compile(
    r'(?:备注|留言|说明|要求|注意|标注|备忘)[：:]\s*(.+)'
)

# ---------- 置信度评分 ----------

# 姓名黑名单：这些词不应被当作人名（用于降低误识别置信度）
NAME_BLACKLIST = {
    "总部", "号楼", "收件", "收货", "收件人", "收货人", "联系人", "地址",
    "电话", "手机", "微信", "下单", "商品", "备注", "快递", "发货",
    "订单", "购买", "客户", "联系方式", "经理", "仓库", "门店", "中心",
    "基地", "园区", "开发区", "有限公司", "公司", "厂区", "物流",
}

# 总体置信度低于该阈值时，UI 高亮提示人工核对
LOW_CONFIDENCE_THRESHOLD = 0.6

# 手机号/固话的精确全匹配
RE_PHONE_FULLMATCH = re.compile(r'1[3-9]\d{9}')
RE_LANDLINE_FULLMATCH = re.compile(r'(?:\d{3,4}-)?\d{7,8}')

# 地址中出现的结构关键词（用于判断地址完整度）
RE_ADDR_KEYWORD = re.compile(
    r'(市|区|县|镇|乡|村|路|街|道|巷|号|楼|栋|单元|室|层|座|弄|园|苑|小区|大厦|广场|公寓|花园)'
)


def _classify_phone(value: str) -> str:
    """区分手机号与座机：返回 'mobile' / 'landline' / ''。"""
    v = str(value or "").strip()
    if RE_PHONE_FULLMATCH.fullmatch(v):
        return "mobile"
    if RE_LANDLINE_FULLMATCH.fullmatch(v):
        return "landline"
    return ""


def parse_order(text: str) -> OrderInfo:
    """
    从一段文本中解析出订单信息。

    解析策略（按优先级）：
    1. 标签匹配（收货人：xxx、电话：xxx、地址：xxx）
    2. 模式匹配（手机号正则、地址正则）
    3. 位置推断（第一行可能是姓名）
    """
    if not text or not text.strip():
        return OrderInfo(raw=text)

    text = text.strip()
    order = OrderInfo(raw=text)
    consumed_ranges: list[tuple[int, int]] = []
    address_span = None

    def mark_consumed(m: re.Match) -> None:
        consumed_ranges.append((m.start(), m.end()))

    # --- 1. 标签提取 ---

    # 姓名（标签）
    m = RE_NAME_TAGGED.search(text)
    if m:
        order.name = _normalize_name_token(m.group(1)) or m.group(1)
        mark_consumed(m)

    # 电话（标签）：手机/座机语义分开，互不赋值
    m = RE_MOBILE_TAGGED.search(text)
    if m:
        order.phone = m.group(1)
        mark_consumed(m)

    m = RE_LANDLINE_TAGGED.search(text)
    if m:
        order.landline = m.group(1)
        mark_consumed(m)

    m = RE_PHONE_TAGGED.search(text)
    if m and not _is_in_consumed(m, consumed_ranges):
        phone_value = m.group(1)
        if _classify_phone(phone_value) == "landline":
            order.landline = order.landline or phone_value
        else:
            order.phone = order.phone or phone_value
        mark_consumed(m)

    # 地址（标签）
    m = RE_ADDRESS_TAGGED.search(text)
    if m:
        order.address = _extract_address_tag(text)
        address_span = _address_span_from_value(text, order.address)
        mark_consumed(m)

    # 商品（标签）
    m = RE_PRODUCT_LINE.search(text)
    if m:
        order.items = parse_items(m.group(1))
        mark_consumed(m)

    # 备注（标签）
    m = RE_NOTES.search(text)
    if m:
        order.notes = m.group(1).strip()
        mark_consumed(m)

    # --- 2. 无标签时用正则兜底 ---

    # 手机号（全局扫描）
    if not order.phone:
        for m in RE_PHONE.finditer(text):
            if not _is_in_consumed(m, consumed_ranges):
                order.phone = m.group()
                break

    # 座机（全局扫描，带边界避免截取手机号子串）
    if not order.landline:
        for m in RE_LANDLINE_BOUNDED.finditer(text):
            if not _is_in_consumed(m, consumed_ranges):
                order.landline = m.group()
                break

    # 地址（标签外的完整候选）
    if not order.address:
        address_span = extract_address_span(text)
        if address_span:
            order.address = address_span.value
        else:
            order.address = _detect_address_without_province(text)
            address_span = _address_span_from_value(text, order.address)

    # --- 2b. 「地址 电话 姓名 物品」同行格式 ---
    # 例："北京市大兴区亦庄经济开发区京东总部2号楼 15811111111 李明 两箱大桃"
    # 地址提取成功后，从地址之后的文本拆出电话、姓名和物品。
    # 不依赖 order.phone 是否为空，避免手机号识别失败导致姓名也解析不到。
    if order.address:
        addr_pos = text.find(order.address)
        if addr_pos >= 0:
            addr_end = addr_pos + len(order.address)
            # 只取地址所在「同一行」的剩余部分，避免跨行把后续商品行误当作姓名
            line_end = text.find('\n', addr_end)
            if line_end < 0:
                line_end = len(text)
            tail = text[addr_end:line_end].strip()
            if tail:
                tokens = [t for t in re.split(r'[\s，,、;；]+', tail) if t]
                # 电话：末尾的数字串（支持 7-15 位，含区号连字符），手机/座机分别写入
                if not order.phone or not order.landline:
                    for tok in reversed(tokens):
                        if not re.fullmatch(r'(?:\d{3,4}-)?\d{7,15}', tok):
                            continue
                        kind = _classify_phone(tok)
                        if kind == "landline" and not order.landline:
                            order.landline = tok
                        elif kind == "mobile" and not order.phone:
                            order.phone = tok
                        elif not order.phone and not order.landline:
                            order.phone = tok  # 无法分类时兼容旧行为
                        if order.phone and order.landline:
                            break
                # 姓名：优先取电话之前的 2-4 字中文（排除地址尾段），
                # 取不到再从地址后的 token 中找（排除物品描述，如「两箱大桃」）
                if not order.name:
                    name = None
                    phone_text = order.phone or order.landline
                    if phone_text:
                        phone_pos = text.find(phone_text)
                        if phone_pos > 0:
                            line_start = text.rfind('\n', 0, phone_pos) + 1
                            before = text[line_start:phone_pos].strip()
                            m = re.search(r'([一-龥]{2,4})\d*\s*$', before)
                            if m and not re.search(
                                r'[市区县镇乡村路街道巷号楼栋单元室座弄园苑小区大厦广场公寓花园]',
                                m.group(1),
                            ):
                                name = m.group(1)
                    if not name:
                        # 优先选择命中姓氏列表的 token，避免「月饼」等物品词抢先
                        for tok in tokens:
                            if tok in (order.phone, order.landline):
                                continue
                            candidate = _match_name_candidate(tok)
                            if candidate and _is_surname_name(candidate) and _score_name_candidate(tok) >= 0.6:
                                name = candidate
                                break
                    if not name:
                        for tok in tokens:
                            if tok in (order.phone, order.landline):
                                continue
                            candidate = _match_name_candidate(tok)
                            if candidate and _score_name_candidate(tok) >= 0.6:
                                name = candidate
                                break
                    if name:
                        order.name = name
                # 物品：电话/姓名之外的剩余 token
                if not order.items:
                    for tok in tokens:
                        if tok in (order.phone, order.landline):
                            continue
                        if order.name and re.fullmatch(re.escape(order.name) + r'\d*', tok):
                            continue
                        # 跳过地址尾段残留（路/街/巷/号/楼/栋/区/苑/园等，且无量词）
                        if re.search(r'[路街巷号栋楼座单元室区苑园]', tok) and not re.search(rf'[{MEASURE_WORDS}]', tok):
                            continue
                        # 仅当 token 带数量/量词特征时才归为商品，否则留作备注残段
                        if not _looks_like_product(tok):
                            continue
                        for it in parse_items(tok):
                            order.items.append(it)

    # 兜底：姓名仍为空但已识别到电话时，从「电话之前、地址之后」取中文姓名
    # （适用于地址与姓名之间无空格的情况，如 "北京市...1号楼李明 15811171111"）
    if not order.name and (order.phone or order.landline):
        phone_text = order.phone or order.landline
        phone_pos = text.find(phone_text)
        if phone_pos > 0:
            before_phone = text[:phone_pos].rstrip()
            if order.address:
                addr_pos = text.find(order.address)
                if addr_pos >= 0:
                    between = text[addr_pos + len(order.address):phone_pos].strip()
                    # 允许姓名带尾随数字（如 "李明1"）
                    m = re.match(r'^([一-龥]{2,4})\d*$', between)
                    if m:
                        order.name = m.group(1)
            if not order.name:
                # 兜底：提取电话前末尾的中文2-4字作为姓名（允许尾随数字）
                m = re.search(r'(?<![一-龥])([一-龥]{2,4})\d*\s*$', before_phone)
                if m:
                    order.name = m.group(1)

    if not order.name:
        order.name = extract_name_after_phone(
            text,
            order.phone or order.landline,
            address_span,
        )

    # --- 3. 行级解析：把单行姓名和单行商品找出来 ---

    lines = text.split('\n')
    remaining_lines = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        remaining_lines.append(stripped)

    # 无标签姓名：第一行中文 2-3 字且无冒号
    if not order.name and remaining_lines:
        first = remaining_lines[0]
        standalone_name = _normalize_name_token(first)
        if standalone_name:
            order.name = standalone_name
            remaining_lines = remaining_lines[1:]
        else:
            # 同行格式：「姓名 电话 地址 商品...」
            # 尝试提取电话号码前的中文作为姓名
            phone_match = RE_PHONE.search(first)
            if not phone_match:
                phone_match = RE_LANDLINE_BOUNDED.search(first)
            if phone_match:
                prefix = first[:phone_match.start()].strip()
                normalized = _normalize_name_token(prefix)
                if normalized:
                    order.name = normalized

    # 无标签商品：逐行尝试提取商品，且用空格分割单行
    if not order.items:
        for line in remaining_lines:
            # 跳过姓名行（避免把姓名当商品，兼容「李四1」这类带尾随数字）
            if order.name and re.fullmatch(re.escape(order.name) + r'\d*', line.strip()):
                continue
            # 跳过看起来像电话号码或地址的行
            if _is_phone_or_addr_line(line):
                continue

            # 如果行中无逗号/顿号但有空格，按空格分段
            if not re.search(r'[，,、;；。]', line) and ' ' in line:
                # 单行空格分割格式：取地址后面的部分作为商品
                # 已知电话和地址后，剩余部分多半是商品
                segments = _split_after_address(
                    line, order.address, order.phone, order.landline
                )
                for seg in segments:
                    # 跳过地址残留片段
                    if order.address and seg.strip() in order.address:
                        continue
                    items = parse_items(seg)
                    if items:
                        items = [it for it in items if not _is_name_token(it.get("name", ""))]
                        if items:
                            order.items.extend(items)
            else:
                items = parse_items(line)
                if items:
                    items = [it for it in items if not _is_name_token(it.get("name", ""))]
                    if items:
                        order.items.extend(items)

    if address_span:
        order.items = [
            item
            for item in order.items
            if not is_item_inside_address_span(item, address_span)
        ]

    # 未识别出的内容归入面单备注，避免整体落入自定义信息
    unrecognized = _unrecognized_text(text, order, consumed_ranges)
    if unrecognized:
        order.notes = ((order.notes + "\n") if order.notes else "") + unrecognized

    return order


def is_blacklisted_name(name: str) -> bool:
    """判断姓名是否疑似误识别（含黑名单词）。"""
    if not name:
        return False
    return any(tok in name for tok in NAME_BLACKLIST)


def score_fields(fields: dict) -> tuple[float, list[str], dict]:
    """
    对解析出的订单字段做置信度评分，用于低置信度高亮与人工纠错。

    评分维度: 姓名 / 手机号 / 地址，各返回 0.0~1.0。
    总体置信度为三者加权平均（姓名 0.3 + 手机号 0.3 + 地址 0.4）。

    Args:
        fields: 统一字段 dict（含 name / phone / full_address 等键）

    Returns:
        (overall, warnings, scores)
        overall  : 0.0 ~ 1.0
        warnings : 人类可读的中文警告列表（可能为空）
        scores   : {"name": float, "phone": float, "address": float}
    """
    name = (fields.get("name") or "").strip()
    phone = (fields.get("phone") or "").strip()
    landline = (fields.get("landline") or "").strip()
    address = (fields.get("full_address") or "").strip()

    warnings: list[str] = []
    scores = {"name": 0.0, "phone": 0.0, "address": 0.0}

    # --- 姓名 ---
    if not name:
        scores["name"] = 0.0
        warnings.append("姓名缺失")
    elif is_blacklisted_name(name):
        scores["name"] = 0.1
        warnings.append(f"姓名疑似误识别（{name}）")
    elif re.fullmatch(r'[一-龥]{2,3}', name):
        scores["name"] = 0.9
    elif re.fullmatch(r'[一-龥]{4}', name):
        scores["name"] = 0.7
    elif re.fullmatch(r'[一-龥]{2,4}\d{1,2}', name) or re.search(r'\d', name):
        scores["name"] = 0.4
    else:
        scores["name"] = 0.5

    # --- 手机号/座机（任一有效即可，手机优先）---
    if not phone and not landline:
        scores["phone"] = 0.0
        warnings.append("手机号缺失")
    elif phone and RE_PHONE_FULLMATCH.fullmatch(phone):
        scores["phone"] = 0.95
    elif phone and RE_LANDLINE_FULLMATCH.fullmatch(phone):
        scores["phone"] = 0.6
        warnings.append(f"疑似固话（{phone}）")
    elif landline and RE_LANDLINE_FULLMATCH.fullmatch(landline):
        scores["phone"] = 0.6
        warnings.append(f"仅固话（{landline}）")
    elif phone and re.fullmatch(r'\d{6,15}', phone):
        scores["phone"] = 0.5
        warnings.append(f"手机号长度异常（{phone}）")
    elif landline and re.fullmatch(r'\d{6,15}', landline):
        scores["phone"] = 0.5
        warnings.append(f"座机号长度异常（{landline}）")
    elif phone:
        scores["phone"] = 0.3
        warnings.append(f"手机号格式异常（{phone}）")
    else:
        scores["phone"] = 0.3
        warnings.append(f"座机号格式异常（{landline}）")

    # --- 地址 ---
    if not address:
        scores["address"] = 0.0
        warnings.append("地址缺失")
    else:
        has_province = RE_ADDRESS_PROVINCE.search(address) is not None
        has_keyword = RE_ADDR_KEYWORD.search(address) is not None
        if has_province and has_keyword:
            scores["address"] = 0.95
        elif has_province:
            scores["address"] = 0.6
            warnings.append("地址不完整（仅识别到省市）")
        elif len(address) >= 8 and has_keyword:
            scores["address"] = 0.8
        elif len(address) >= 4:
            scores["address"] = 0.4
            warnings.append("地址可能不完整")
        else:
            scores["address"] = 0.3
            warnings.append("地址过短，可能不完整")

    overall = round(
        scores["name"] * 0.3 + scores["phone"] * 0.3 + scores["address"] * 0.4,
        3,
    )
    return overall, warnings, scores


def is_low_confidence(overall: float, scores: dict) -> bool:
    """判断一行是否应被标记为低置信度（供 UI 高亮）。

    任一核心字段缺失 / 姓名误识别 / 总体过低，均视为低置信度，
    避免把错误数据静默写入。
    """
    if overall < LOW_CONFIDENCE_THRESHOLD:
        return True
    if scores.get("name", 1.0) < 0.2:      # 姓名缺失或黑名单误识别
        return True
    if scores.get("phone", 1.0) == 0.0:    # 手机号缺失
        return True
    if scores.get("address", 1.0) == 0.0:  # 地址缺失
        return True
    return False


def parse_items(text: str, skip_phone_addr: bool = True) -> list[dict]:
    """
    从商品描述文本中提取商品列表。

    示例输入:
      "衣服M码红色 2件，裤子L码蓝色 1件"
      "商品A x2, 商品B*3"
      "苹果 5斤，香蕉 3把"
    输出:
      [{"name": "衣服M码红色", "qty": 2}, ...]
    """
    items = []
    if not text:
        return items

    # 按中英文逗号、顿号分割（如果没有逗号但有空格，则按空格分割）
    if re.search(r'[，,、;；。]', text):
        segments = re.split(r'[，,、;；。\n]', text)
    elif ' ' in text:
        segments = text.split(' ')
    else:
        segments = [text]

    for seg in segments:
        seg = seg.strip()
        if not seg:
            continue

        # 跳过看起来像电话号码的段
        if skip_phone_addr and (RE_PHONE.match(seg) or RE_LANDLINE.fullmatch(seg)):
            continue
        # 跳过看起来像地址的段（含省份关键词）
        if skip_phone_addr and RE_ADDRESS_PROVINCE.match(seg):
            continue

        qty = 1
        name = seg

        # 尝试 "中文数字+量词" 格式（如「两箱大桃」→ 大桃 x2）
        m = RE_ITEM_QTY_CN_NUM.match(seg)
        if m:
            num = _cn_num_to_int(m.group(1))
            rest = m.group(3).strip()
            if num is not None and rest:
                name = rest
                qty = num
        else:
            # 尝试 "商品名 x2" 格式
            m = RE_ITEM_QTY.search(seg)
            if m:
                name = m.group(1).strip()
                qty = int(m.group(2))
            else:
                # 尝试 "商品名 2件" 格式
                m = RE_ITEM_QTY_CN.search(seg)
                if m:
                    name = m.group(1).strip()
                    qty = int(m.group(2))

        # 去掉名称两端的无意义字符
        name = _clean_item_name(name)

        if name:
            items.append({
                "name": name, "spec": "", "qty": qty, "price": 0.0,
                "raw": seg,
            })

    return items


def _is_phone_or_addr_line(line: str) -> bool:
    """判断一行是否看起来像电话号码或地址（不应作为商品解析）。"""
    stripped = line.strip()
    # 纯数字（含连字符）可能是电话
    if re.match(r'^[\d\-]+$', stripped):
        return True
    # 手机号 / 座机
    if RE_PHONE.fullmatch(stripped) or RE_LANDLINE.fullmatch(stripped):
        return True
    # 省份开头的地址
    if RE_ADDRESS_PROVINCE.match(stripped):
        return True
    return False


def _split_after_address(text: str, address: str, phone: str,
                         landline: str = "") -> list[str]:
    """在单行文本中，提取地址后面的商品部分。"""
    # 尝试在电话号码后分割（优先级更高，因为电话更精确）
    if phone and phone in text:
        idx = text.find(phone) + len(phone)
        remaining = text[idx:].strip()
        # 剩余部分可能仍有地址尾段，尝试用空格进一步切分
        if remaining:
            return [remaining]
        return [text]

    if landline and landline in text:
        idx = text.find(landline) + len(landline)
        remaining = text[idx:].strip()
        if remaining:
            return [remaining]
        return [text]

    if address and address in text:
        idx = text.find(address) + len(address)
        remaining = text[idx:].strip()
        # 地址后面的内容：按空格切分后过滤掉明显是地址尾段的（如 "xx路xx号"）
        if ' ' in remaining:
            parts = remaining.split(' ')
            # 过滤掉含"路"、"号"、"街"、"巷"且无商品数量标记的部分
            result = []
            for p in parts:
                p = p.strip()
                if not p:
                    continue
                if re.search(r'[路街巷号栋楼座]', p) and not re.search(r'[xX\*×\d]', p):
                    continue  # 地址尾段，跳过
                result.append(p)
            if result:
                return [' '.join(result)]
        if remaining and not re.match(r'^[路街巷号栋楼座\d]+$', remaining):
            return [remaining]

    return [text]


def _is_in_consumed(m: re.Match, ranges: list[tuple[int, int]]) -> bool:
    """检查匹配是否在已消费范围内。"""
    s, e = m.start(), m.end()
    return any(cs <= s and e <= ce for cs, ce in ranges)


def _unrecognized_text(text: str, order: OrderInfo,
                       consumed_ranges: list[tuple[int, int]]) -> str:
    """从原始文本中扣除已识别字段，返回未识别内容（用于面单备注）。"""
    remaining = text
    # 先移除已消费的标签整段（姓名/电话/座机/地址/商品/备注等）
    for s, e in sorted(consumed_ranges, reverse=True):
        remaining = remaining[:s] + " " + remaining[e:]
    # 再移除无标签识别出的字段值
    tokens = [
        t for t in (order.name, order.phone, order.landline, order.address) if t
    ]
    tokens += [it.get("raw", "") for it in order.items if it.get("raw")]
    for tok in sorted(tokens, key=len, reverse=True):
        remaining = remaining.replace(tok, " ", 1)
    # 清理空白与分隔符，避免整行残渣进入备注
    remaining = re.sub(r'[\s，,、;；:：\-]+', ' ', remaining).strip(" ，,、;；:：-")
    # 剥离电话残段与地址特征 token，避免商品/地址噪点漏进备注
    remaining = RE_PHONE.sub(" ", remaining)
    remaining = RE_LANDLINE_BOUNDED.sub(" ", remaining)
    remaining = _ADDR_NAME_TOKEN_RE.sub(" ", remaining)
    remaining = re.sub(r'\s+', ' ', remaining).strip(" ，,、;；:：-")
    return remaining


# ---------- 格式化输出 ----------

def format_for_order_software(order: OrderInfo) -> str:
    """格式化为打单软件可用的文本（适合粘贴到 Excel/ERP）。"""
    parts = []
    if order.name:
        parts.append(f"收货人：{order.name}")
    if order.phone:
        parts.append(f"电话：{order.phone}")
    if order.landline:
        parts.append(f"座机：{order.landline}")
    if order.address:
        parts.append(f"地址：{order.address}")
    if order.items:
        item_lines = "\n".join(
            f"  {i+1}. {it['name']}  ×{it['qty']}"
            + (f"  ¥{it['price']:.2f}" if it['price'] else "")
            for i, it in enumerate(order.items)
        )
        parts.append(f"商品：\n{item_lines}")
    if order.notes:
        parts.append(f"备注：{order.notes}")

    return "\n".join(parts)


def format_tsv(order: OrderInfo) -> str:
    """格式化为 TSV（Tab 分隔，可粘贴到 Excel）。"""
    name = order.name
    phone = order.phone or order.landline
    addr = order.address
    notes = order.notes
    items_str = "; ".join(f"{it['name']}×{it['qty']}" for it in order.items)

    return f"{name}\t{phone}\t{addr}\t{items_str}\t{notes}"


# ---------- 测试 ----------

if __name__ == "__main__":
    samples = [
        # 格式1：标签格式
        """收货人：张三
电话：13812345678
地址：北京市朝阳区望京街道xxx小区3号楼2单元501
商品：衣服M码红色 2件，裤子L码蓝色 1件
备注：周末配送""",

        # 格式2：简短格式
        """李四
13987654321
广东省深圳市南山区科技园xx路xx号
苹果 5斤，香蕉 3把""",

        # 格式3：同行格式
        "王五 13611112222 上海市浦东新区陆家嘴xx路xx号 键盘x2 鼠标x1",
    ]

    for i, s in enumerate(samples, 1):
        print(f"\n{'='*50}")
        print(f"样本 {i}:")
        print(s)
        print(f"\n解析结果:")
        order = parse_order(s)
        print(f"  姓名: {order.name}")
        print(f"  电话: {order.phone}")
        print(f"  座机: {order.landline}")
        print(f"  地址: {order.address}")
        print(f"  商品: {order.items}")
        print(f"  备注: {order.notes}")
        print(f"\n格式化输出:")
        print(format_for_order_software(order))


# ======================== 安全解析包装 ========================


def parse_order_safe(text: str) -> OrderInfo:
    """
    安全解析订单信息 — 带异常保护和日志。

    此函数保证永远不会抛出异常，适合在生产环境调用。
    解析失败时返回空的 OrderInfo（raw 保留原始文本）。

    Args:
        text: 待解析的文本

    Returns:
        OrderInfo 实例（保证不为 None）
    """
    if not text or not isinstance(text, str):
        logger.debug("parse_order_safe: 输入为空或非字符串类型")
        return OrderInfo(raw=str(text) if text else "")

    # 长度限制（防止恶意超长文本）
    if len(text) > 100000:
        logger.warning("parse_order_safe: 输入文本过长(%d字符)，截断处理", len(text))
        text = text[:100000]

    try:
        return parse_order(text)
    except re.error as e:
        logger.error("parse_order_safe: 正则错误 — %s", e)
        return OrderInfo(raw=text[:1000])
    except Exception as e:
        logger.exception("parse_order_safe: 解析异常 — %s", e)
        return OrderInfo(raw=text[:1000])


def parse_items_safe(text: str) -> list[dict]:
    """
    安全解析商品列表 — 带异常保护。

    Returns:
        list[dict]: 保证不为 None，解析失败返回空列表
    """
    try:
        return parse_items(text)
    except Exception as e:
        logger.warning("parse_items_safe: 商品解析异常 — %s", e)
        return []


# ---------- 地址标签切块（不再贪婪吞行尾）----------

# 下一个标签（2-8 个汉字 + 冒号）或换行，作为地址标签值的截断边界
_TAG_BOUNDARY_RE = re.compile(r"(?:[\u4e00-\u9fa5]{2,8}[：:])|[\n\r]+")


def _extract_tagged_value(text: str, start: int) -> str:
    """从标签后的值起点提取值，切到下一个标签或换行为止。"""
    remaining = text[start:]
    m = _TAG_BOUNDARY_RE.search(remaining)
    if m:
        value = remaining[:m.start()]
        return value.strip()
    return remaining.strip()


def _extract_address_tag(text: str) -> str:
    """提取地址标签值，只切到下一个标签或换行，不吃掉同行商品/备注。"""
    m = RE_ADDRESS_TAGGED.search(text)
    if not m:
        return ""
    return _extract_tagged_value(text, m.start(1))


# ---------- 无省市区前缀地址兜底 ----------

# 命中：起点合法的 1-10 个汉字 + 地址特征词，再接最多 30 个地址字符
_ADDR_FEATURE_RE = re.compile(
    r"(?<![一-龥A-Za-z0-9])"
    r"[\u4e00-\u9fa5]{1,10}(?:路|街|道|巷|苑|园|小区|大厦|广场)"
    rf"[{ADDRESS_BODY_CHARS}]{{0,30}}"
)


def _detect_address_without_province(text: str) -> str:
    """检测无省市区前缀但含地址特征词的一段，返回首个疑似地址。"""
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        if RE_PRODUCT_LINE.match(line) or RE_NOTES.match(line):
            continue
        m = _ADDR_FEATURE_RE.search(line)
        if m:
            return m.group(0)
    return ""


# ---------- 商品名精准提取（剥数量 / 剔地址 / 剔电话）----------

_ITEM_ADDR_TOKEN_RE = re.compile(
    r"[\u4e00-\u9fa50-9A-Za-z]{1,15}(?:路|街|巷|号|楼|栋|苑|园|小区|大厦|室)"
)


def _clean_item_name(raw: str) -> str:
    """清洗单个商品名：去数量、去地址特征、去电话、去空白。"""
    name = raw.strip(" \t，,。.、;；*×xX")
    parts = re.split(r"[\s,，、;；]+", name)
    clean_parts = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if _ITEM_ADDR_TOKEN_RE.fullmatch(p) or RE_PHONE.fullmatch(p) or RE_LANDLINE.fullmatch(p):
            continue
        clean_parts.append(p)
    name = " ".join(clean_parts)
    if not name:
        return ""
    m = re.match(r"^(.*?).?[xX\*×]\s*(\d+)$", name)
    if m:
        name = m.group(1).strip()
    m = re.match(
        r"^(.*?)\s*(\d+)\s*(?:件|个|盒|箱|套|双|条|瓶|袋|包|斤|公斤|千克|吨|把|只|本|台|部|支|张|块|颗|粒)$",
        name,
    )
    if m:
        name = m.group(1).strip()
    return name.strip(" \t，,。.、;；*×xX")


# ---------- 姓名候选打分 ----------

# 商品特征（量词/数量/类目后缀），作为姓名强否决项
_PRODUCT_FEATURE_RE = re.compile(
    r"(?:[xX*×]\d*|\d+\s*(?:件|个|盒|箱|套|双|条|瓶|袋|包|斤|公斤|千克|吨|把|只|本|台|部|支|张|块|颗|粒))"
    r"|[\u4e00-\u9fa5]*(?:服|衣|裤|果|奶|茶|箱|袋|书|菜|米|面|油)[\u4e00-\u9fa5]*$"
)

# 常见名用字
_COMMON_GIVEN = set("伟芳明丽强静磊敏军杰霞涛勇刚毅晨鑫浩鹏宇峰洋楠雪琳珊梅兰菊月红梅")

# 地址特征 token（用于姓名扣分，同时供备注兜底识别地址残段）
_ADDR_NAME_TOKEN_RE = re.compile(
    r"[\u4e00-\u9fa5]{1,12}(?:路|街|巷|号|楼|栋|苑|园|小区|大厦|广场|室|单元)"
)


def _score_name_candidate(tok: str) -> float:
    """姓名候选打分：称谓仅用于辅助判断，姓名主体负责评分。"""
    parts = _extract_name_parts(tok)
    if not parts:
        return 0.0
    _full_name, name, has_honorific = parts

    if _PRODUCT_FEATURE_RE.search(name):
        return 0.05
    if _ADDR_NAME_TOKEN_RE.fullmatch(name) or any(t in name for t in NAME_BLACKLIST):
        return 0.1
    if re.search(rf"^[{CN_NUM_CHARS}]+[{MEASURE_WORDS}]", name):
        return 0.05

    score = 0.0
    if _is_surname_name(name):
        score += 0.45
    if any(ch in _COMMON_GIVEN for ch in name[1:]):
        score += 0.3
    if 2 <= len(name) <= 3:
        score += 0.15
    elif len(name) == 4:
        score += 0.08
    if name[:2] in _configured_compound_surnames:
        score += 0.1
    if has_honorific:
        score += 0.2
    return min(score, 1.0)


def _looks_like_product(tok: str) -> bool:
    """同行格式中判断 token 是否像商品（含数量/量词特征），否则视为备注残段。"""
    if not tok:
        return False
    if RE_ITEM_QTY.search(tok) or RE_ITEM_QTY_CN.search(tok) or RE_ITEM_QTY_CN_NUM.match(tok):
        return True
    return bool(re.search(rf"[{MEASURE_WORDS}]", tok))


def _is_name_token(tok: str) -> bool:
    """判断 token 是否更像姓名而非商品（命中姓氏主体且评分达标）。"""
    parts = _extract_name_parts(tok)
    if not parts:
        return False
    _full_name, name_core, _has_honorific = parts
    return _is_surname_name(name_core) and _score_name_candidate(tok) >= 0.6


def _extract_name_parts(tok: str) -> Optional[tuple[str, str, bool]]:
    """提取完整姓名、评分主体和称谓标记。"""
    value = re.sub(r'\d+$', '', str(tok or '').strip())
    if not value or not re.fullmatch(r'[一-龥]+', value):
        return None
    match = _NAME_HONORIFIC_RE.search(value)
    has_honorific = bool(match)
    name_core = value[:match.start()] if match else value
    if not (1 <= len(name_core) <= 4):
        return None
    if not has_honorific and len(name_core) < 2:
        return None
    return value, name_core, has_honorific


def _normalize_name_token(tok: str) -> Optional[str]:
    """校验姓名 token，返回保留称谓的完整姓名。"""
    parts = _extract_name_parts(tok)
    return parts[0] if parts else None


@dataclass(frozen=True)
class AddressSpan:
    """地址原文及其在输入文本中的位置。"""

    value: str
    start: int
    end: int


def _address_span_from_value(text: str, value: str) -> Optional[AddressSpan]:
    """根据地址原文定位并构造地址区间。"""
    source = str(text or "")
    address = str(value or "").strip()
    if not address:
        return None
    start = source.find(address)
    if start < 0:
        return None
    return AddressSpan(address, start, start + len(address))


def _trim_address_candidate(
    text: str,
    start: int,
    end: int,
) -> Optional[AddressSpan]:
    """裁剪地址候选中的电话尾段与首尾空白。"""
    value = str(text or "")[start:end]
    phone_match = RE_PHONE.search(value)
    if phone_match and phone_match.start() > 0:
        value = value[:phone_match.start()]
    value = value.strip(" \t，,、;；:：")
    if len(value) < 6:
        return None
    value_start = str(text or "").find(value, start, end)
    if value_start < 0:
        return None
    return AddressSpan(value, value_start, value_start + len(value))


def extract_address_span(text: str) -> Optional[AddressSpan]:
    """提取起点合法且覆盖最完整的地址候选。"""
    source = str(text or "")
    if not source.strip():
        return None

    candidates = []
    for match in RE_ADDRESS_PROVINCE.finditer(source):
        candidate = _trim_address_candidate(
            source,
            match.start(1),
            match.end(1),
        )
        if candidate:
            candidates.append(candidate)

    for match in _ADDR_FEATURE_RE.finditer(source):
        candidate = _trim_address_candidate(
            source,
            match.start(),
            match.end(),
        )
        if candidate:
            candidates.append(candidate)

    if not candidates:
        return None
    candidates.sort(key=lambda item: (-len(item.value), item.start))
    return candidates[0]


def extract_name_after_phone(
    text: str,
    phone: str,
    address_span: Optional[AddressSpan] = None,
) -> str:
    """提取手机号后直接拼接的 2-4 字姓名。"""
    source = str(text or "")
    phone_text = str(phone or "").strip()
    if not phone_text or phone_text not in source:
        return ""

    phone_start = source.find(phone_text)
    if address_span and phone_start < address_span.end:
        return ""

    suffix = source[phone_start + len(phone_text):]
    line_end = suffix.find("\n")
    if line_end >= 0:
        suffix = suffix[:line_end]

    match = re.match(
        r"^\s*[，,]?\s*([一-龥]{2,4})(?=\s*(?:$|[，,、;；。]))",
        suffix,
    )
    if not match:
        return ""

    candidate = match.group(1)
    if (
        _looks_like_product(candidate)
        or _ADDR_NAME_TOKEN_RE.fullmatch(candidate)
        or any(token in candidate for token in NAME_BLACKLIST)
    ):
        return ""
    return _normalize_name_token(candidate) or ""


def is_item_inside_address_span(
    item: dict,
    address_span: Optional[AddressSpan],
) -> bool:
    """判断商品候选原文是否属于完整地址区间。"""
    if not isinstance(item, dict) or not address_span:
        return False
    raw = str(item.get("raw") or item.get("name") or "").strip()
    if not raw:
        return False
    normalized_raw = re.sub(r"\s+", "", raw)
    normalized_address = re.sub(r"\s+", "", address_span.value)
    return bool(
        normalized_raw
        and normalized_address
        and normalized_raw in normalized_address
    )
