"""产地快打 v2.0.1 主应用组装。

职责：剪贴板轮询、全局连击钩子、文本识别入列表、流向产品匹配、
Excel 导出、未导出数据持久化。
"""

import ctypes
import os
import sys
import time
import tkinter as tk
from tkinter import messagebox, filedialog

from paths import app_dir, data_dir, migrate_legacy_data_files, resource_path
from logger import get_logger, log_exception, text_fingerprint
from crash_handler import install_crash_handler, show_error_dialog
from single_instance import acquire_single_instance
from config_manager import (
    load_config, save_config, load_app_config,
    get_flow_strategies, get_default_temperature,
    validate_flow_strategy_selection,
    validate_sender_default_fields,
)
from template_manager import (
    get_list_headers, get_export_categories,
    flatten_export_fields, empty_fields_dict,
)
from recognition import (
    normalize_text,
    recognize_batch,
    recognize_line,
)
from flow_product import resolve_product
from sender_manager import SenderManager
from parser import configure_surnames
from data_store import (
    save_collected_by_template, load_collected_by_template,
    clear_collected_by_template,
)
from clipboard_worker import ClipboardWorker
from clipboard_safe import send_ctrl_c
from hook_engine import MouseHook
from excel_exporter import write_export_excel
from app_frame import AppFrame
from dialogs import SenderConfigDialog
from deepseek_dialog import DeepSeekConfigDialog
from ai_recognition import (
    RecognitionCoordinator,
    RecognitionOutcome,
    SplitOutcome,
    is_order_like,
)
from ai_worker import AiRecognitionWorker
from deepseek_client import DeepSeekClient
from secret_manager import SecretManager, load_master_key

logger = get_logger("moshidadan.main")


class App:
    """产地快打主应用组装核心。

    通过回调注入 AppFrame，业务逻辑在此层完成。
    """

    def __init__(self, config, app_config):
        self._config = config
        self._config.setdefault("deepseek", {})["enabled"] = True
        self._app_config = app_config
        self._template_key = config.get("selected_template", "JD_MONTHLY")
        self._save_dir = str(config.get("save_dir", "") or "").strip()
        self._list_headers = list(get_list_headers(self._template_key, app_config))
        self._row_data = []
        self._auto_recognize = bool(config.get("auto_recognize", True))
        self._combo_copy = bool(config.get("combo_copy", True))
        self._sender_mgr = SenderManager(config)

        self._frame = AppFrame(config, app_config)
        self._frame._list_headers = self._list_headers

        # 注入回调
        self._frame.on_template_changed = self._on_template_changed
        self._frame.on_auto_toggle = self._on_auto_toggle
        self._frame.on_combo_toggle = self._on_combo_toggle
        self._frame.on_recognize = self._on_recognize
        self._frame.on_save = self._export_excel
        self._frame.on_config_clicked = self._on_config_clicked
        self._frame.on_deepseek_config_clicked = self._on_deepseek_config_clicked
        self._frame.on_save_dir_clicked = self._on_save_dir_clicked
        self._frame.on_help_clicked = self._on_help_clicked
        self._frame.on_cell_edited = self._on_cell_edited
        self._frame.on_row_checked = self._on_row_checked
        self._frame.on_select_all = self._on_select_all
        self._frame.on_delete_selected = self._delete_selected_rows
        self._init_ai_recognition()

        # 剪贴板与连击
        self._clipboard_worker = ClipboardWorker()
        self._clipboard_worker.start()
        self._mouse_hook = None
        self._hook_active = False
        self._hook_drain_id = None
        self._dc_click_count = 0
        self._dc_last_click = 0.0
        self._dc_last_x = 0
        self._dc_last_y = 0
        self._dc_fire_id = None
        self._dc_cooldown_until = 0.0
        self._last_clipboard_seq = None
        self._last_handled_clipboard_hash = ""
        self._last_handled_clipboard_at = 0.0
        self._last_clipboard_source = ""
        self._manual_recognition_signature = ""
        self._manual_recognition_lock_until = 0.0

        self._restore_saved_data()
        self._refresh_sender_config_status(len(self._row_data))
        self._frame.protocol("WM_DELETE_WINDOW", self._on_close)

        # 启动监听
        self._frame.after(300, self._poll_clipboard)
        if self._combo_copy:
            self._start_mouse_capture()

    # ---------- 字段合并 ----------

    def _merge_fields(self, fields, sender_fields=None):
        """合并识别字段 + 寄件人 + 温层 + 付款方式 + 流向产品。"""
        merged = dict(empty_fields_dict())
        merged.update(fields)
        if sender_fields is None:
            sender_fields = self._sender_mgr.get_selected_sender_fields()
        merged.update(sender_fields)
        merged["temperature_layer"] = (
            merged.get("temperature_layer") or self._sender_mgr.get_temperature_layer()
        )
        merged["payment_method"] = (
            merged.get("payment_method")
            or self._sender_mgr.get_payment_method(self._template_key)
        )
        if not merged.get("delivery_product"):
            strategies = get_flow_strategies(self._app_config, self._template_key)
            if strategies:
                # 优先使用 config.json 中选中的策略；未选中或已失效时回退到内置第一条，
                # 保证 JD_OFFICIAL 等未写入 selected_strategy 的模板也能读取流向配置。
                strategy_id = self._sender_mgr.get_selected_strategy_id(self._template_key)
                strategy = next(
                    (s for s in strategies if s.get("id") == strategy_id), None
                )
                if strategy:
                    merged["delivery_product"] = resolve_product(
                        strategy, merged.get("province", ""), merged.get("city", "")
                    )
        if self._template_key == "JD_OFFICIAL":
            if not str(merged.get("weight") or "").strip():
                merged["weight"] = "1"
            if not str(merged.get("payment_method") or "").strip():
                merged["payment_method"] = "寄付现结"
        default_sender = self._config.get("default_sender") or {}
        merged["items"] = []
        merged["items_text"] = str(default_sender.get("items_text") or "").strip()
        if not bool(default_sender.get("recognize_item_count", False)):
            merged["item_count"] = ""
        else:
            merged["item_count"] = str(merged.get("item_count") or "").strip()
        return merged

    # ---------- 列表 ----------

    def _append_row(self, fields):
        """向列表添加一行：构建显示行并插入 Treeview。"""
        row = {"fields": fields, "raw": "", "selected": False}
        self._row_data.append(row)
        serial = len(self._row_data)
        values = self._frame.build_row(fields, serial=serial, selected=False)
        self._frame.insert_row(values)
        self._frame.update_select_header()
        self._frame.set_status(f"已识别 {len(self._row_data)} 条")
        return row

    def _rebuild_list(self):
        """按当前 _row_data 重建列表。"""
        self._frame.clear_rows()
        for i, row in enumerate(self._row_data, 1):
            values = self._frame.build_row(
                row["fields"], serial=i, selected=bool(row.get("selected"))
            )
            self._frame.insert_row(values)
        self._frame.update_select_header()

    def _on_cell_edited(self, item, col, value):
        """单元格编辑后同步到 _row_data。

        col 是 Treeview 列标识符（形如 "#2"），先转为表头文本再映射字段键；
        行号取 item 在树中的 0-based 位置，避免编辑值丢失或写错行。
        """
        try:
            row_index = self._frame._tree.index(item)
            header = self._frame._tree.heading(str(col or ""), "text")
        except Exception:
            logger.warning("单元格编辑同步失败: col=%s", col)
            return
        if not (0 <= row_index < len(self._row_data)):
            return
        key = self._field_key(header)
        if key:
            self._row_data[row_index]["fields"][key] = value

    # ---------- 剪贴板 ----------

    def _poll_clipboard(self):
        """主线程轮询剪贴板序列号变化。"""
        try:
            seq = self._clipboard_worker.get_latest_sequence()
            if seq is not None and seq != self._last_clipboard_seq:
                previous_seq = self._last_clipboard_seq
                self._last_clipboard_seq = seq
                text = self._clipboard_worker.get_latest_text()
                if text and text.strip():
                    logger.info(
                        "剪贴板轮询 | current_seq=%s previous_seq=%s "
                        "text_hash=%s length=%d line_count=%d",
                        seq,
                        previous_seq,
                        text_fingerprint(normalize_text(text)),
                        len(normalize_text(text)),
                        len(normalize_text(text).splitlines()),
                    )
                    self.handle_clipboard_text(
                        text,
                        source="poll",
                        seq=seq,
                    )
        except Exception as e:
            logger.warning("剪贴板轮询异常: %s", e)
        finally:
            self._frame.after(400, self._poll_clipboard)

    def _multi_receiver_single_text_enabled(self) -> bool:
        """是否允许 DeepSeek 将单段文本智能切分为多个收件人。"""
        config = getattr(self, "_config", {}) or {}
        return bool(
            ((config.get("default_sender") or {}).get(
                "recognize_multi_receiver_single_text",
                False,
            ))
        )

    def handle_clipboard_text(self, text, source="direct", seq=None):
        """剪贴板新文本：寄件框焦点优先，其次自动识别，再按其他焦点路由。"""
        receiver_text = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        normalized = normalize_text(receiver_text)
        if not normalized:
            return
        fingerprint = text_fingerprint(normalized)
        now = time.time()
        last_hash = str(
            getattr(self, "_last_handled_clipboard_hash", "") or ""
        )
        last_at = float(getattr(self, "_last_handled_clipboard_at", 0.0) or 0.0)
        last_source = str(getattr(self, "_last_clipboard_source", "") or "")
        duplicate_recent = bool(
            fingerprint == last_hash and 0 <= now - last_at <= 2.0
        )
        self._last_handled_clipboard_hash = fingerprint
        self._last_handled_clipboard_at = now
        self._last_clipboard_source = str(source or "")
        logger.info(
            "剪贴板处理 | source=%s seq=%s text_hash=%s length=%d "
            "line_count=%d duplicate_recent=%s last_source=%s",
            source,
            seq,
            fingerprint,
            len(normalized),
            len(normalized.splitlines()),
            duplicate_recent,
            last_source,
        )
        target = self._frame.get_focus_target()
        multi_receiver = self._multi_receiver_single_text_enabled()
        logger.info(
            "剪贴板路由 | source=%s target=%s auto_recognize=%s "
            "multi_receiver_single_text=%s",
            source,
            target,
            self._auto_recognize,
            multi_receiver,
        )
        if target == "sender":
            self._frame.replace_sender_selection(normalize_text(text))
            logger.info("剪贴板动作 | source=%s action=sender_replace", source)
            return
        if self._auto_recognize:
            if not self._recognition_config_ready():
                logger.info(
                    "剪贴板动作 | source=%s action=blocked_config",
                    source,
                )
                self._frame.set_status("寄件信息或流向产品配置未完成，操作前请先配置")
                return
            if self._deepseek_enabled() and is_order_like(normalized):
                auto_text = receiver_text if multi_receiver else normalized
                self._submit_ai_job(
                    "auto",
                    self._frame.get_sender_text(),
                    auto_text,
                )
                action = (
                    "deepseek_auto_smart"
                    if multi_receiver
                    else "deepseek_auto_single_line"
                )
                logger.info(
                    "剪贴板动作 | source=%s action=%s",
                    source,
                    action,
                )
                status = (
                    "DeepSeek 智能识别中..."
                    if multi_receiver
                    else "DeepSeek 识别中..."
                )
                self._frame.set_status(status)
                return
            lines = recognize_batch(normalized)
            if not lines:
                logger.info("剪贴板动作 | source=%s action=no_recognized_rows", source)
                return
            sender_fields = self._resolve_current_recognition_sender_fields()
            if sender_fields is None:
                logger.info(
                    "剪贴板动作 | source=%s action=blocked_sender",
                    source,
                )
                self._frame.set_status("寄件信息未配置，操作前请先配置")
                return
            for fields in lines:
                self._append_row(self._merge_fields(fields, sender_fields))
            logger.info(
                "剪贴板动作 | source=%s action=local_auto rows=%d",
                source,
                len(lines),
            )
            return
        if (
            multi_receiver
            and self._deepseek_enabled()
            and is_order_like(normalized)
        ):
            self._submit_ai_job("split_clipboard", "", receiver_text)
            logger.info(
                "剪贴板动作 | source=%s action=deepseek_split_for_review",
                source,
            )
            self._frame.set_status("DeepSeek 智能切分中...")
            return
        self._frame.append_receiver(normalized)
        logger.info("剪贴板动作 | source=%s action=receiver_append", source)

    # ---------- 连击复制 ----------

    def _start_mouse_capture(self):
        """启动全局鼠标钩子连击采集。"""
        try:
            self._mouse_hook = MouseHook()
            self._hook_active = bool(self._mouse_hook.start())
            if self._hook_active:
                self._frame.after(10, self._drain_mouse_hook)
                logger.info("连击采集已启动（WH_MOUSE_LL 钩子）")
            else:
                self._mouse_hook = None
        except Exception as e:
            logger.warning("连击钩子启动失败: %s", e)
            self._mouse_hook = None

    def _stop_mouse_capture(self):
        """停止连击采集。"""
        self._hook_active = False
        if self._mouse_hook is not None:
            try:
                self._mouse_hook.stop()
            except Exception:
                pass
            self._mouse_hook = None
        if self._hook_drain_id is not None:
            try:
                self._frame.after_cancel(self._hook_drain_id)
            except Exception:
                pass
            self._hook_drain_id = None
        if self._dc_fire_id is not None:
            try:
                self._frame.after_cancel(self._dc_fire_id)
            except Exception:
                pass
            self._dc_fire_id = None
        self._dc_click_count = 0

    def _drain_mouse_hook(self):
        """消费钩子队列的点击事件。"""
        self._hook_drain_id = None
        if not (self._hook_active and self._combo_copy):
            return
        try:
            hook = self._mouse_hook
            if hook is not None:
                guard = 0
                while guard < 50:
                    ev = hook.poll()
                    if ev is None:
                        break
                    t, x, y = ev
                    self._on_mouse_down(x, y, t)
                    guard += 1
        except Exception as e:
            logger.warning("钩子处理异常: %s", e)
        finally:
            if self._hook_active and self._combo_copy:
                self._hook_drain_id = self._frame.after(10, self._drain_mouse_hook)

    def _on_mouse_down(self, x, y, now):
        """识别连击序列，达到双击及以上则延迟触发复制。"""
        try:
            my_hwnd = int(self._frame.frame(), 16)
        except Exception:
            my_hwnd = None
        fg = ctypes.windll.user32.GetForegroundWindow()
        if my_hwnd and fg == my_hwnd:
            return

        time_diff = now - self._dc_last_click
        same_burst = (
            self._dc_click_count > 0
            and 0 < time_diff < 0.6
            and abs(x - self._dc_last_x) < 20
            and abs(y - self._dc_last_y) < 20
        )
        self._dc_click_count = self._dc_click_count + 1 if same_burst else 1
        logger.debug(
            "连击点击 | count=%d same_burst=%s x=%s y=%s",
            self._dc_click_count,
            same_burst,
            x,
            y,
        )
        if self._dc_click_count >= 2:
            self._schedule_dc_fire()
        self._dc_last_click = now
        self._dc_last_x = x
        self._dc_last_y = y

    def _schedule_dc_fire(self):
        """调度连击稳态触发。"""
        if self._dc_fire_id is not None:
            try:
                self._frame.after_cancel(self._dc_fire_id)
            except Exception:
                pass
        self._dc_fire_id = self._frame.after(450, self._dc_fire)

    def _dc_fire(self):
        """连击稳定后：发 Ctrl+C -> 等待剪贴板变化 -> 处理。"""
        self._dc_fire_id = None
        if not (self._combo_copy and self._hook_active):
            return
        if time.time() < self._dc_cooldown_until:
            self._dc_click_count = 0
            return
        self._dc_cooldown_until = time.time() + 0.8
        self._dc_click_count = 0
        prev_seq = self._clipboard_worker.get_latest_sequence()
        logger.info("连击复制触发 | previous_seq=%s", prev_seq)
        sent = send_ctrl_c()
        logger.info("连击复制发送 Ctrl+C | success=%s", sent)
        if sent:
            deadline = time.time() + 1.0
            while time.time() < deadline:
                new_seq = self._clipboard_worker.get_latest_sequence()
                if new_seq is not None and new_seq != prev_seq:
                    text = self._clipboard_worker.get_latest_text()
                    if text and text.strip():
                        normalized = normalize_text(text)
                        logger.info(
                            "连击复制检测内容 | previous_seq=%s current_seq=%s "
                            "text_hash=%s length=%d line_count=%d",
                            prev_seq,
                            new_seq,
                            text_fingerprint(normalized),
                            len(normalized),
                            len(normalized.splitlines()),
                        )
                        self._last_clipboard_seq = new_seq
                        self.handle_clipboard_text(
                            text,
                            source="double_click",
                            seq=new_seq,
                        )
                    break
                time.sleep(0.05)
            else:
                logger.info("连击复制等待剪贴板超时 | previous_seq=%s", prev_seq)

    # ---------- 文本识别按钮 ----------

    def _on_recognize(self):
        """文本识别按钮：按行批量识别收件框内容。"""
        text = self._frame.get_receiver_text()
        if not text:
            self._frame.set_status("收件人文本为空")
            return
        if not self._ensure_recognition_config("文本识别"):
            return
        if self._deepseek_enabled():
            sender_text = self._frame.get_sender_text()
            signature = self._manual_recognition_signature_value(
                sender_text,
                text,
            )
            now = time.time()
            self._expire_manual_recognition_lock_if_needed(now)
            if (
                getattr(self, "_manual_recognition_signature", "")
                and now < float(
                    getattr(self, "_manual_recognition_lock_until", 0.0)
                )
            ):
                logger.info(
                    "文本识别防重 | ignored=True text_hash=%s",
                    signature,
                )
                self._frame.set_status("文本识别进行中，请稍候")
                return
            self._manual_recognition_signature = signature
            self._manual_recognition_lock_until = (
                now + self._manual_recognition_lock_timeout()
            )
            self._frame.set_recognize_button_state(False)
            logger.info(
                "文本识别防重 | acquired=True text_hash=%s timeout=%d",
                signature,
                self._manual_recognition_lock_timeout(),
            )
            try:
                self._submit_ai_job("manual", sender_text, text)
            except Exception:
                self._release_manual_recognition_lock()
                raise
            self._frame.set_status("DeepSeek 识别中...")
            return
        sender_fields = self._resolve_current_recognition_sender_fields()
        if sender_fields is None:
            messagebox.showwarning("提示", "请配置寄件信息")
            return
        for fields in recognize_batch(text):
            self._append_row(self._merge_fields(fields, sender_fields))
        # 识别完成后清空收件框，防止同一批文本被再次识别导致重复
        self._frame.clear_receiver_text()
        self._frame.set_status(f"已识别 {len(self._row_data)} 条")

    # ---------- 导出 ----------

    def _export_excel(self):
        """导出 Excel：双行带色表头，成功后清空列表与持久化。"""
        if not self._row_data:
            messagebox.showinfo("提示", "列表无数据可导出")
            return
        categories = get_export_categories(self._template_key, self._app_config)
        if not categories:
            messagebox.showinfo("提示", "当前模板暂未配置可导出字段")
            return
        if not self._ensure_recognition_config("一键保存"):
            return
        # 必填校验：收件人姓名、地址必填，手机/座机二选一，缺失则阻断导出
        invalid_msg = self._validate_required_rows()
        if invalid_msg:
            messagebox.showwarning("校验未通过", invalid_msg)
            return
        headers = flatten_export_fields(categories)
        rows = []
        for row in self._row_data:
            fields = row["fields"]
            rows.append([str(fields.get(self._field_key(h), "") or "") for h in headers])

        if self._save_dir:
            fname = time.strftime("产地快打_%Y%m%d_%H%M%S.xlsx")
            path = os.path.join(self._save_dir, fname)
        else:
            path = filedialog.asksaveasfilename(
                defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")]
            )
        if not path:
            return

        dropdown = (
            (self._app_config.get("template_configs", {})
             .get(self._template_key, {}) or {})
            .get("dropdown_options")
        )
        write_export_excel(
            path,
            categories,
            rows,
            dropdown,
            single_row_header=(self._template_key == "JD_MONTHLY"),
        )
        self._row_data = []
        frame = getattr(self, "_frame", None)
        if frame is not None:
            try:
                frame.clear_rows()
                frame.update_select_header()
            except Exception:
                pass
        clear_collected_by_template(self._template_key)
        logger.info("导出成功 | %s | %d 条", path, len(rows))
        messagebox.showinfo("导出成功", f"已导出 {len(rows)} 条到:\n{path}")

    # ---------- 配置弹窗 / 保存目录 ----------

    def _on_config_clicked(self):
        """打开寄件信息配置弹窗。"""
        dialogs = SenderConfigDialog(
            self._frame, self._app_config, self._config,
            self._template_key, self._on_config_saved,
        )
        dialogs.wait_window()
        self._refresh_sender_config_status()

    def _on_config_saved(self, config):
        """寄件配置保存后持久化并刷新寄件人。"""
        self._config = config
        self._sender_mgr = SenderManager(config)
        save_config(config)
        self._refresh_sender_config_status()

    def _on_deepseek_config_clicked(self):
        """打开 DeepSeek 识别设置。"""
        dialog = DeepSeekConfigDialog(
            self._frame,
            self._config,
            getattr(self, "_master_key", None),
            self._on_deepseek_config_saved,
            self._test_deepseek_connection,
        )
        dialog.wait_window()

    def _on_deepseek_config_saved(self, config):
        """保存 DeepSeek 设置并重建 Key 解析和协调器。"""
        self._config = config
        save_config(self._config)
        self._secret_manager = SecretManager(
            self._config,
            resource_path("app_secret.generated.json"),
            getattr(self, "_master_key", None),
        )
        old_coordinator = getattr(self, "_recognition_coordinator", None)
        if old_coordinator is not None:
            old_coordinator.close()
        self._recognition_coordinator = RecognitionCoordinator(
            self._config,
            self._secret_manager,
            self._create_deepseek_client,
            self._resolve_text_recognition_sender_fields,
            self._local_recognize_rows,
        )
        self._frame.set_status("DeepSeek 配置已保存")

    def _test_deepseek_connection(self, config, input_key):
        """使用对话框当前配置和固定 JSON 验证 DeepSeek 连接。"""
        api_key = str(input_key or "").strip()
        if not api_key:
            current_secret_manager = SecretManager(
                config,
                resource_path("app_secret.generated.json"),
                getattr(self, "_master_key", None),
            )
            resolution = current_secret_manager.resolve()
            api_key = resolution.value
            if not api_key:
                raise RuntimeError(resolution.error or "API Key 未配置")
        client = self._create_deepseek_client(api_key, config)
        try:
            result = client.chat_json(
                "请严格输出 json：{\"ok\":true}",
                "{\"test\":true}",
            )
            if not isinstance(result, dict):
                raise RuntimeError("返回格式错误")
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

    def _on_save_dir_clicked(self):
        """选择文件保存目录。"""
        d = filedialog.askdirectory()
        if d:
            self._save_dir = d
            self._config["save_dir"] = d
            save_config(self._config)
            self._frame.set_status(f"保存目录: {d}")

    def _on_help_clicked(self):
        """帮助提示。"""
        messagebox.showinfo(
            "帮助",
            "选择寄件人后粘贴文本，自动识别开启时实时入列表；\n"
            "关闭时文本进入「收」框，点「文本识别」按行批量识别。",
        )

    def _on_template_changed(self, key):
        """模板切换：保存旧模板数据并分组，切换到新模板回显该模板数据。"""
        old_key = self._template_key
        save_collected_by_template(old_key, self._row_data)
        self._template_key = key
        self._list_headers = list(get_list_headers(key, self._app_config))
        self._frame._list_headers = self._list_headers
        self._row_data = load_collected_by_template(key)
        self._rebuild_list()
        self._frame.set_status(f"已识别 {len(self._row_data)} 条")
        self._config["selected_template"] = key
        save_config(self._config)

    def _on_auto_toggle(self, enabled):
        """自动识别开关：配置完整后才允许开启。"""
        self._auto_recognize = bool(enabled)
        if self._auto_recognize and not self._ensure_recognition_config("自动识别"):
            self._auto_recognize = False
            self._frame.set_auto_recognize_state(False)
            self._config["auto_recognize"] = False
            save_config(self._config)
            return
        self._config["auto_recognize"] = self._auto_recognize
        save_config(self._config)

    def _on_combo_toggle(self, enabled):
        """连击复制开关。"""
        self._combo_copy = bool(enabled)
        self._config["combo_copy"] = self._combo_copy
        save_config(self._config)
        if self._combo_copy and not self._hook_active:
            self._start_mouse_capture()
        elif not self._combo_copy and self._hook_active:
            self._stop_mouse_capture()

    # ---------- 持久化 ----------

    def _restore_saved_data(self):
        """启动回显当前模板上次未导出数据。"""
        self._row_data = load_collected_by_template(self._template_key)
        if self._row_data:
            self._rebuild_list()
            self._frame.set_status(f"已恢复 {len(self._row_data)} 条未导出数据")

    def _on_close(self):
        """关闭：保存未导出数据与配置，若有数据提示确认。"""
        if self._row_data:
            save_collected_by_template(self._template_key, self._row_data)
            if not messagebox.askyesno(
                "确认退出", f"列表还有 {len(self._row_data)} 条未导出数据，确定退出？"
            ):
                return
        # 关闭前把寄件人卡片编辑内容落盘到 sender_profiles
        frame = getattr(self, "_frame", None)
        if frame is not None and hasattr(frame, "flush_sender_profile"):
            try:
                frame.flush_sender_profile()
            except Exception:
                pass
        save_config(self._config)
        self._stop_mouse_capture()
        self._clipboard_worker.stop()
        ai_worker = getattr(self, "_ai_worker", None)
        if ai_worker is not None:
            ai_worker.stop()
        coordinator = getattr(self, "_recognition_coordinator", None)
        if coordinator is not None:
            coordinator.close()
        self._frame.destroy()

    # ---------- 字段映射 ----------

    @staticmethod
    def _field_key(header):
        mapping = {
            "收件人姓名": "name",
            "收货人": "name",
            "联系方式": "phone",
            "收件人手机": "phone",
            "收件人座机": "landline",
            "收件人地址": "full_address",
            "详细地址(省+市+区/县+街道号+门牌号)": "full_address",
            "物品类型": "items_text",
            "时效产品": "delivery_product",
            "产品类型": "delivery_product",
            "温层": "temperature_layer",
            "付款方式": "payment_method",
            "支付方式": "payment_method",
            "总件数": "item_count",
            "件数": "item_count",
            "重量（kg）": "weight",
            "重量(kg)": "weight",
            "面单备注": "notes",
            "运单备注": "notes",
            "寄件人姓名": "sender_name",
            "寄件人手机": "sender_phone",
            "寄件人座机": "sender_landline",
            "寄件人地址": "sender_address",
        }
        return mapping.get(header, "")

    def _validate_required_rows(self) -> str:
        """校验列表必填项：收件人姓名、地址必填，手机/座机二选一。

        Returns:
            返回空字符串表示校验通过；否则返回带行号的中文提示。
        """
        for idx, row in enumerate(self._row_data, start=1):
            fields = row.get("fields") or {}
            name = str(fields.get("name") or "").strip()
            address = str(fields.get("full_address") or "").strip()
            phone = str(fields.get("phone") or "").strip()
            landline = str(fields.get("landline") or "").strip()
            if not name:
                return f"第 {idx} 条：收件人姓名必填"
            if not address:
                return f"第 {idx} 条：收件人地址必填"
            if not (phone or landline):
                return f"第 {idx} 条：收件人手机、座机至少填一项"
        return ""

    def _resolve_sender_fields(self, sender_text: str) -> dict:
        """解析寄件人文本框为结构化字段；为空则回退默认寄件人信息。

        返回的字段会注入到「文本识别」生成的每一行列表数据中。
        """
        stripped = (sender_text or "").strip()
        if stripped:
            fields = self._parse_sender_fields(stripped)
            # 写回当前选中的寄件人档案，供后续导出复用
            self._sender_mgr.update_selected_sender_fields(fields)
            return fields
        return self._default_sender_fields()

    def _parse_sender_fields(self, text: str) -> dict:
        """使用现有解析器解析寄件人文本，映射为寄件人结构化字段。"""
        parsed = recognize_line(text)
        return {
            "sender_name": (parsed.get("name") or "").strip(),
            "sender_phone": (parsed.get("phone") or "").strip(),
            "sender_landline": (parsed.get("landline") or "").strip(),
            "sender_address": (parsed.get("full_address") or "").strip(),
            "sender_company": "",
            "sender_warehouse_code": "",
        }

    def _default_sender_fields(self) -> dict:
        """从寄件人信息配置读取默认寄件人字段。"""
        default = self._config.get("default_sender") or {}
        return {
            "sender_name": str(default.get("sender_name") or "").strip(),
            "sender_phone": str(default.get("sender_phone") or "").strip(),
            "sender_landline": str(default.get("sender_landline") or "").strip(),
            "sender_address": str(default.get("sender_address") or "").strip(),
            "sender_company": "",
            "sender_warehouse_code": "",
            "temperature_layer": str(default.get("temperature_layer") or "").strip(),
            "payment_method": str(default.get("payment_method") or "").strip(),
        }

    def _on_row_checked(self, item, checked: bool) -> None:
        """单行勾选切换后同步到 _row_data。"""
        try:
            row_index = self._frame._tree.index(item)
        except Exception:
            return
        if 0 <= row_index < len(self._row_data):
            self._row_data[row_index]["selected"] = bool(checked)

    def _on_select_all(self, checked: bool) -> None:
        """全选/全不选后同步到 _row_data。"""
        for row in self._row_data:
            row["selected"] = bool(checked)

    def _delete_selected_rows(self) -> None:
        """删除勾选的行并持久化当前模板数据。"""
        selected = [row for row in self._row_data if row.get("selected")]
        if not selected:
            messagebox.showinfo("提示", "请先勾选要删除的数据")
            return
        if not messagebox.askyesno("确认删除", f"确定删除选中的 {len(selected)} 条数据？"):
            return
        self._row_data = [row for row in self._row_data if not row.get("selected")]
        self._rebuild_list()
        self._frame.set_status(f"已删除 {len(selected)} 条")
        save_collected_by_template(self._template_key, self._row_data)

    def _sender_config_ready(self) -> bool:
        """判断默认寄件配置是否完整。"""
        return not self._sender_config_errors()

    def _resolve_text_recognition_sender_fields(self, sender_text: str):
        """按当前寄件人组文本框优先、默认配置兜底解析寄件字段。"""
        if not self._sender_config_ready():
            return None
        selected_sender = str(self._config.get("selected_sender") or "").strip()
        if selected_sender and str(sender_text or "").strip():
            return self._resolve_sender_fields(sender_text)
        return self._default_sender_fields()

    def _sender_config_errors(self) -> list:
        """返回默认寄件配置缺失项。"""
        default_sender = self._config.get("default_sender") or {}
        return validate_sender_default_fields(default_sender)

    def _refresh_sender_config_status(self, restored_count: int = 0) -> None:
        """根据寄件与流向配置状态更新状态栏。"""
        if self._recognition_config_ready():
            if restored_count:
                self._frame.set_status(
                    f"已恢复 {restored_count} 条未导出数据"
                )
            else:
                self._frame.set_status("")
            return
        status = "寄件信息或流向产品配置未完成，操作前请先配置"
        if restored_count:
            status = f"已恢复 {restored_count} 条未导出数据；{status}"
        self._frame.set_status(status)

    def _ensure_sender_config(self, action_name: str) -> bool:
        """执行业务操作前校验配置，并在需要时引导用户配置。"""
        errors = self._sender_config_errors()
        if not errors:
            return True
        self._frame.set_status("寄件信息未配置，操作前请先配置")
        message = (
            f"使用【{action_name}】前需完成寄件信息配置："
            + "、".join(errors)
            + "。是否现在配置？"
        )
        if not messagebox.askyesno("寄件信息未配置", message):
            return False
        self._on_config_clicked()
        if self._sender_config_errors():
            return False
        self._frame.set_status("寄件信息配置已完成")
        return True

    def _resolve_current_recognition_sender_fields(self):
        """使用当前寄件文本框解析识别寄件字段，空文本回退默认配置。"""
        return self._resolve_text_recognition_sender_fields(
            self._frame.get_sender_text()
        )

    def _flow_config_errors(self) -> list:
        """返回当前模板流向产品配置缺失项。"""
        template_key = getattr(self, "_template_key", "")
        app_config = getattr(self, "_app_config", {}) or {}
        strategies = get_flow_strategies(app_config, template_key)
        selected_map = getattr(self, "_config", {}).get("selected_strategy") or {}
        selected_id = str(selected_map.get(template_key) or "").strip()
        return validate_flow_strategy_selection(strategies, selected_id)

    def _recognition_config_errors(self) -> list:
        """返回文本识别和自动识别所需的完整配置错误。"""
        return self._sender_config_errors() + self._flow_config_errors()

    def _recognition_config_ready(self) -> bool:
        """判断寄件信息与流向产品配置是否完整。"""
        return not self._recognition_config_errors()

    def _ensure_recognition_config(self, action_name: str) -> bool:
        """执行识别或导出前校验寄件与流向配置。"""
        errors = self._recognition_config_errors()
        if not errors:
            return True
        self._frame.set_status("寄件信息或流向产品配置未完成，操作前请先配置")
        message = (
            f"使用【{action_name}】前需完成以下配置："
            + "、".join(errors)
            + "。是否现在配置？"
        )
        if not messagebox.askyesno("配置未完成", message):
            return False
        self._on_config_clicked()
        if self._recognition_config_errors():
            return False
        self._frame.set_status("识别配置已完成")
        return True


    # ---------- DeepSeek 异步识别 ----------

    def _deepseek_enabled(self) -> bool:
        """存在 DeepSeek 配置时固定启用，不再读取旧开关状态。"""
        config = getattr(self, "_config", {}) or {}
        return isinstance(config.get("deepseek"), dict)

    def _init_ai_recognition(self) -> None:
        """初始化 DeepSeek 协调器、后台线程和主线程轮询。"""
        self._pending_ai_jobs = {}
        self._ai_request_seq = 0
        self._master_key = load_master_key(resource_path("app_secret_key.generated.py"))
        self._secret_manager = SecretManager(
            self._config,
            resource_path("app_secret.generated.json"),
            self._master_key,
        )
        self._recognition_coordinator = RecognitionCoordinator(
            self._config,
            self._secret_manager,
            self._create_deepseek_client,
            self._resolve_text_recognition_sender_fields,
            self._local_recognize_rows,
        )
        self._ai_worker = AiRecognitionWorker(
            self._recognize_in_worker,
            warmup_callback=self._recognition_coordinator.prewarm,
        )
        self._ai_worker.start()
        self._frame.after(100, self._poll_ai_results)

    def _create_deepseek_client(self, api_key, config=None):
        """按指定或当前配置创建 DeepSeek 客户端。"""
        cfg = ((config or self._config).get("deepseek") or {})
        return DeepSeekClient(
            api_key=api_key,
            base_url=cfg.get("base_url", "https://api.deepseek.com"),
            model=cfg.get("model", "deepseek-flash"),
            thinking_enabled=False,
            timeout_seconds=int(cfg.get("timeout_seconds", 25)),
            max_retries=int(cfg.get("max_retries", 1)),
        )

    def _local_recognize_rows(self, text):
        """为协调器提供本地收件人识别。"""
        return recognize_batch(text)

    def _recognize_in_worker(self, operation, sender_text, receiver_text):
        """在后台线程执行 DeepSeek 切分或识别，不访问 Tkinter。"""
        if operation == "split":
            return self._recognition_coordinator.split_receivers(receiver_text)
        if operation == "recognize_line":
            return self._recognition_coordinator.recognize_pair(
                sender_text,
                receiver_text,
            )
        return self._recognition_coordinator.recognize_smart(
            sender_text,
            receiver_text,
        )

    def _submit_ai_job(self, kind, sender_text, receiver_text) -> None:
        """提交后台 AI 切分或识别任务。"""
        self._ai_request_seq += 1
        request_id = "ai-" + str(self._ai_request_seq)
        self._pending_ai_jobs[request_id] = {
            "kind": kind,
            "sender_text": str(sender_text or ""),
            "receiver_text": str(receiver_text or ""),
        }
        if kind == "split_clipboard":
            operation = "split"
        elif self._multi_receiver_single_text_enabled():
            operation = "recognize_smart"
        else:
            operation = "recognize_line"
        self._ai_worker.submit(
            request_id,
            sender_text,
            receiver_text,
            operation=operation,
        )

    def _poll_ai_results(self) -> None:
        """主线程轮询后台识别结果。"""
        self._expire_manual_recognition_lock_if_needed()
        while True:
            result = self._ai_worker.poll_result()
            if result is None:
                break
            request_id, outcome, error = result
            job = self._pending_ai_jobs.pop(request_id, {})
            kind = job.get("kind", "auto")
            if error is not None:
                if kind == "split_clipboard":
                    self._apply_split_outcome(
                        job,
                        SplitOutcome(
                            [],
                            "error",
                            ["DeepSeek 切分失败: " + type(error).__name__],
                        ),
                    )
                elif self._deepseek_enabled():
                    if kind == "auto":
                        self._preserve_auto_input_for_review(job)
                    if kind == "manual":
                        self._release_manual_recognition_lock()
                    self._frame.set_status("DeepSeek 识别失败，未使用本地兜底")
                else:
                    self._apply_local_fallback(job)
                continue
            if kind == "split_clipboard":
                self._apply_split_outcome(job, outcome)
            elif kind == "auto":
                self._apply_recognition_outcome(kind, outcome, job=job)
            else:
                self._apply_recognition_outcome(kind, outcome)
        if self._frame.winfo_exists():
            self._frame.after(100, self._poll_ai_results)

    @staticmethod
    def _manual_recognition_signature_value(sender_text, receiver_text):
        """生成手动识别内容签名，不包含明文。"""
        combined = normalize_text(sender_text) + "\x1f" + normalize_text(receiver_text)
        return text_fingerprint(combined)

    def _manual_recognition_lock_timeout(self) -> int:
        """返回防重锁兜底时间，默认至少 90 秒。"""
        config = getattr(self, "_config", {}) or {}
        deepseek = config.get("deepseek") or {}
        timeout = max(1, int(deepseek.get("timeout_seconds", 25)))
        retries = max(0, int(deepseek.get("max_retries", 1)))
        computed = (timeout + 2) * (retries + 1) + 10
        return int(max(90, min(120, computed)))

    def _release_manual_recognition_lock(self) -> None:
        """释放手动识别防重锁并恢复按钮。"""
        had_lock = bool(getattr(self, "_manual_recognition_signature", ""))
        self._manual_recognition_signature = ""
        self._manual_recognition_lock_until = 0.0
        frame = getattr(self, "_frame", None)
        if frame is not None:
            frame.set_recognize_button_state(True)
        if had_lock:
            logger.info("文本识别防重 | released=True")

    def _expire_manual_recognition_lock_if_needed(self, now=None) -> None:
        """超时未返回结果时自动释放防重锁。"""
        signature = str(
            getattr(self, "_manual_recognition_signature", "") or ""
        )
        if not signature:
            return
        current = time.time() if now is None else float(now)
        lock_until = float(
            getattr(self, "_manual_recognition_lock_until", 0.0) or 0.0
        )
        if current >= lock_until:
            logger.info(
                "文本识别防重 | timeout=True text_hash=%s",
                signature,
            )
            self._release_manual_recognition_lock()

    def _apply_split_outcome(self, job: dict, outcome: SplitOutcome) -> None:
        """把智能切分结果放入收件框，失败时保留原文供人工审核。"""
        raw_text = str(job.get("receiver_text") or "")
        if outcome.source == "error" or not outcome.lines:
            if raw_text.strip():
                self._frame.append_receiver(raw_text)
            warning = outcome.warnings[0] if outcome.warnings else "智能切分失败"
            logger.info(
                "智能切分失败 | raw_hash=%s raw_len=%d reason=%s",
                text_fingerprint(raw_text),
                len(raw_text),
                warning,
            )
            self._frame.set_status(warning + "，已填入原文，请手动核对")
            return
        split_text = "\n".join(outcome.lines)
        self._frame.append_receiver(split_text)
        logger.info(
            "智能切分完成 | raw_hash=%s raw_len=%d count=%d "
            "result_hash=%s result_len=%d",
            text_fingerprint(raw_text),
            len(raw_text),
            len(outcome.lines),
            text_fingerprint(split_text),
            len(split_text),
        )
        self._frame.set_status(
            "DeepSeek 已智能切分 "
            + str(len(outcome.lines))
            + " 条，请审核后点击文本识别"
        )

    def _preserve_auto_input_for_review(self, job: dict) -> None:
        """自动识别失败时不生成列表，把原文放入收件框供核对。"""
        raw_text = str(job.get("receiver_text") or "")
        if raw_text.strip():
            self._frame.append_receiver(raw_text)

    def _apply_local_fallback(self, job: dict) -> None:
        """后台异常时在主线程执行本地兜底。"""
        receiver_text = str(job.get("receiver_text") or "")
        sender_text = str(job.get("sender_text") or "")
        kind = job.get("kind", "auto")
        rows = recognize_batch(receiver_text)
        sender_fields = self._resolve_text_recognition_sender_fields(sender_text)
        if sender_fields is None:
            self._frame.set_status("寄件信息未配置，已使用本地识别")
            return
        for fields in rows:
            self._append_row(self._merge_fields(fields, sender_fields))
        if kind == "manual":
            self._frame.clear_receiver_text()
            self._release_manual_recognition_lock()
        self._frame.set_status("DeepSeek 不可用，已使用本地识别")

    def _apply_recognition_outcome(self, kind, outcome: RecognitionOutcome, job=None) -> None:
        """把协调器结果合入列表，并处理手动识别清空。"""
        if outcome.source == "error":
            if kind == "auto" and job is not None:
                self._preserve_auto_input_for_review(job)
            if kind == "manual":
                self._release_manual_recognition_lock()
            message = outcome.warnings[0] if outcome.warnings else "DeepSeek 识别失败"
            self._frame.set_status(message)
            return
        sender_fields = {}
        sender_mgr = getattr(self, "_sender_mgr", None)
        if sender_mgr is not None:
            sender_fields.update(sender_mgr.get_selected_sender_fields())
        for key, value in (outcome.sender_fields or {}).items():
            if str(value or "").strip():
                sender_fields[key] = value
        for fields in outcome.receiver_rows:
            self._append_row(self._merge_fields(fields, sender_fields))
        if kind == "manual":
            self._frame.clear_receiver_text()
            self._release_manual_recognition_lock()
        status = "已识别 " + str(len(self._row_data)) + " 条"
        if outcome.warnings:
            if outcome.source == "local":
                status += "，" + str(len(outcome.warnings)) + " 项使用本地识别"
            else:
                status += "，" + str(len(outcome.warnings)) + " 项需要核对"
        self._frame.set_status(status)

def main() -> None:
    """主入口：单实例 + 崩溃处理 + 加载配置 + 启动主窗口。"""
    if sys.platform != "win32":
        logger.error("产地快打仅支持 Windows")
        return
    handle = acquire_single_instance()
    if handle is None:
        logger.info("已有实例运行，跳过启动")
        return
    migrate_legacy_data_files(data_dir(), app_dir())
    logger.info("统一数据目录: %s", data_dir())
    install_crash_handler()
    config = load_config()
    app_config = load_app_config()
    configure_surnames(app_config)
    try:
        app = App(config, app_config)
        app._frame.mainloop()
    except Exception as e:
        log_exception(logger, e, "应用启动失败")
        show_error_dialog("启动失败", f"产地快打无法启动：{e}", str(e))


if __name__ == "__main__":
    main()
