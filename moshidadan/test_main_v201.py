"""主应用组装单元测试（用 __new__ 最小实例，不触发 Tk/剪贴板）。"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import main as main_mod


class MainV201Test(unittest.TestCase):
    def test_merge_fields_merges_sender_and_flow(self):
        app = main_mod.App.__new__(main_mod.App)
        app._app_config = {}
        app._config = {"selected_template": "JD_MONTHLY", "selected_strategy": {"JD_MONTHLY": "p1"}}
        app._template_key = "JD_MONTHLY"
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {
            "sender_name": "张伟", "sender_phone": "13800001111",
            "sender_landline": "", "sender_address": "北京", "sender_company": "", "sender_warehouse_code": "",
        }
        app._sender_mgr.get_temperature_layer.return_value = "冷藏(0-4℃)"
        app._sender_mgr.get_payment_method.return_value = "寄付月结"
        app._sender_mgr.get_selected_strategy_id.return_value = "p1"
        # 返回空 strategy 列表 -> delivery_product 保持为空
        with mock.patch.object(main_mod, "get_flow_strategies", return_value=[]):
            fields = app._merge_fields({
                "name": "李四", "phone": "13900139000", "full_address": "北京市朝阳区xx路",
                "province": "北京", "city": "北京", "delivery_product": "",
                "temperature_layer": "", "payment_method": "", "notes": "",
            })
        self.assertEqual(fields["sender_name"], "张伟")
        self.assertEqual(fields["temperature_layer"], "冷藏(0-4℃)")
        self.assertEqual(fields["payment_method"], "寄付月结")

    def test_merge_fields_keeps_product_empty_when_strategy_not_selected(self):
        """未选择流向策略时不得静默使用第一条规则。"""
        app = main_mod.App.__new__(main_mod.App)
        app._app_config = {}
        app._config = {"selected_template": "JD_OFFICIAL", "selected_strategy": {}}
        app._template_key = "JD_OFFICIAL"
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {}
        app._sender_mgr.get_temperature_layer.return_value = "冷藏(0-4℃)"
        app._sender_mgr.get_payment_method.return_value = ""
        app._sender_mgr.get_selected_strategy_id.return_value = ""
        strategy_q1 = {
            "id": "q1", "name": "江浙沪-生鲜标快，其他-生鲜特快",
            "rules": [{"provinces": ["江苏", "浙江", "上海"], "cities": [], "product": "生鲜标快"}],
            "fallback_product": "生鲜特快",
        }
        with mock.patch.object(
            main_mod, "get_flow_strategies", return_value=[strategy_q1]
        ):
            fields = app._merge_fields({
                "name": "关羽", "full_address": "江苏省宿迁市宿城区", "delivery_product": "",
                "province": "江苏", "city": "宿迁", "temperature_layer": "",
                "payment_method": "", "notes": "",
            })
        self.assertEqual(fields["delivery_product"], "")

    def test_export_excel_clears_and_saves(self):
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = [{
            "fields": {
                "name": "张三", "full_address": "北京市朝阳区xx路", "phone": "13900139000",
            }
        }]
        app._template_key = "JD_MONTHLY"
        app._config = self._complete_sender_config()
        app._app_config = {
            "template_configs": {
                "JD_MONTHLY": {
                    "export_categories": [{"name": "收件人", "color": "FFF2CC", "fields": ["收件人姓名"]}],
                    "dropdown_options": None,
                }
            }
        }
        app._save_dir = ""
        with mock.patch.object(main_mod, "filedialog") as fd, \
                mock.patch.object(main_mod, "write_export_excel") as write, \
                mock.patch.object(main_mod, "messagebox") as msg:
            fd.asksaveasfilename.return_value = "out.xlsx"
            app._export_excel()
        write.assert_called_once()
        self.assertTrue(write.call_args.kwargs["single_row_header"])
        self.assertEqual(app._row_data, [])

    def test_export_excel_uses_double_header_for_official(self):
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = [{
            "fields": {
                "name": "张三",
                "full_address": "北京市朝阳区xx路",
                "phone": "13900139000",
            }
        }]
        app._template_key = "JD_OFFICIAL"
        app._config = self._complete_sender_config()
        app._app_config = {
            "template_configs": {
                "JD_OFFICIAL": {
                    "export_categories": [
                        {
                            "name": "收件人",
                            "color": "FFF2CC",
                            "fields": ["收件人姓名"],
                        }
                    ],
                    "dropdown_options": None,
                }
            }
        }
        app._save_dir = ""
        with mock.patch.object(main_mod, "filedialog") as fd, \
                mock.patch.object(main_mod, "write_export_excel") as write, \
                mock.patch.object(main_mod, "messagebox"):
            fd.asksaveasfilename.return_value = "out.xlsx"
            app._export_excel()
        write.assert_called_once()
        self.assertFalse(write.call_args.kwargs["single_row_header"])

    @staticmethod
    def _complete_sender_config():
        """返回满足默认寄件配置门禁的完整配置。"""
        return {
            "default_sender": {
                "sender_name": "默认寄件人",
                "sender_phone": "13800138000",
                "sender_landline": "",
                "sender_address": "北京市朝阳区",
                "items_text": "文件",
            }
        }

    def _base_app(self):
        """构造最小 App 实例（不含导出所需额外字段）。"""
        app = main_mod.App.__new__(main_mod.App)
        app._template_key = "JD_MONTHLY"
        app._config = self._complete_sender_config()
        app._app_config = {
            "template_configs": {
                "JD_MONTHLY": {
                    "export_categories": [{"name": "收件人", "color": "FFF2CC", "fields": ["收件人姓名"]}],
                }
            }
        }
        return app

    def test_export_blocks_when_name_missing(self):
        app = self._base_app()
        app._row_data = [{"fields": {"full_address": "北京市", "phone": "13900139000"}}]
        with mock.patch.object(main_mod, "messagebox") as msg:
            app._export_excel()
        self.assertEqual(
            msg.showwarning.call_args[0][1], "第 1 条：收件人姓名必填"
        )

    def test_export_blocks_when_address_missing(self):
        app = self._base_app()
        app._row_data = [{"fields": {"name": "张三", "phone": "13900139000"}}]
        with mock.patch.object(main_mod, "messagebox") as msg:
            app._export_excel()
        self.assertEqual(
            msg.showwarning.call_args[0][1], "第 1 条：收件人地址必填"
        )

    def test_export_blocks_when_contact_missing(self):
        app = self._base_app()
        app._row_data = [{"fields": {"name": "张三", "full_address": "北京市"}}]
        with mock.patch.object(main_mod, "messagebox") as msg:
            app._export_excel()
        self.assertEqual(
            msg.showwarning.call_args[0][1], "第 1 条：收件人手机、座机至少填一项"
        )

    def test_template_switch_saves_old_and_loads_new(self):
        app = main_mod.App.__new__(main_mod.App)
        old_rows = [
            {"fields": {"name": "张三", "phone": "13800138000"}},
            {"fields": {"name": "李四", "phone": "13900139000"}},
        ]
        app._row_data = old_rows
        app._app_config = {}
        app._template_key = "JD_MONTHLY"
        app._config = {"selected_template": "JD_MONTHLY"}
        app._frame = mock.Mock()
        new_headers = ["序号", "收件人姓名", "收件人手机", "收件人地址"]
        with mock.patch.object(main_mod, "get_list_headers", return_value=new_headers), \
                mock.patch.object(main_mod, "save_config") as save, \
                mock.patch.object(main_mod, "save_collected_by_template") as save_tpl, \
                mock.patch.object(main_mod, "load_collected_by_template", return_value=[]) as load_tpl:
            app._on_template_changed("JD_OFFICIAL")
        # 旧模板数据落盘到对应分组
        save_tpl.assert_called_once_with("JD_MONTHLY", old_rows)
        # 新模板无历史 -> 列表清空，状态 0 条
        load_tpl.assert_called_once_with("JD_OFFICIAL")
        self.assertEqual(app._row_data, [])
        self.assertEqual(app._template_key, "JD_OFFICIAL")
        self.assertEqual(app._frame._list_headers, new_headers)
        self.assertEqual(app._config["selected_template"], "JD_OFFICIAL")
        app._frame.clear_rows.assert_called_once()
        app._frame.set_status.assert_called_once_with("已识别 0 条")
        save.assert_called_once()

    def test_template_switch_back_restores_data(self):
        app = main_mod.App.__new__(main_mod.App)
        saved_rows = [
            {"fields": {"name": "张三", "phone": "13800138000"}},
        ]
        app._row_data = []
        app._app_config = {}
        app._template_key = "JD_OFFICIAL"
        app._config = {"selected_template": "JD_OFFICIAL"}
        app._frame = mock.Mock()
        new_headers = ["序号", "收件人姓名", "收件人手机", "收件人地址"]
        with mock.patch.object(main_mod, "get_list_headers", return_value=new_headers), \
                mock.patch.object(main_mod, "save_config"), \
                mock.patch.object(main_mod, "save_collected_by_template"), \
                mock.patch.object(main_mod, "load_collected_by_template", return_value=saved_rows) as load_tpl:
            app._on_template_changed("JD_MONTHLY")
        # 切回原模板回显历史数据，状态 1 条
        load_tpl.assert_called_once_with("JD_MONTHLY")
        self.assertEqual(app._row_data, saved_rows)
        self.assertEqual(app._frame.set_status.call_args[0][0], "已识别 1 条")

    def test_cell_edit_writes_back_to_correct_row(self):
        """回归：双击编辑「收件人姓名」单元格，值必须写回对应行、对应字段。"""
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = [
            {"fields": {"name": "", "phone": ""}},
            {"fields": {"name": "", "phone": ""}},
        ]
        frame = mock.Mock()
        tree = mock.Mock()
        tree.index.return_value = 0  # item 在树中的 0-based 行序号
        tree.heading.side_effect = {
            "#1": "序号",
            "#2": "收件人姓名",
            "#3": "收件人手机",
        }.get
        frame._tree = tree
        app._frame = frame

        # col 实为列标识符 "#2"（不是表头文本），旧实现会解析失败导致编辑丢失
        app._on_cell_edited("iid1", "#2", "张三")

        self.assertEqual(app._row_data[0]["fields"]["name"], "张三")
        self.assertEqual(app._row_data[1]["fields"]["name"], "")
        self.assertEqual(app._row_data[0]["fields"]["phone"], "")

    def test_cell_edit_ignores_unmapped_column(self):
        """回归：编辑「序号」这类无字段映射的列，不应写入任何字段。"""
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = [{"fields": {"name": ""}}]
        frame = mock.Mock()
        tree = mock.Mock()
        tree.index.return_value = 0
        tree.heading.side_effect = {"#1": "序号", "#2": "收件人姓名"}.get
        frame._tree = tree
        app._frame = frame

        app._on_cell_edited("iid1", "#1", "99")

        self.assertEqual(app._row_data[0]["fields"]["name"], "")

    def test_cell_edit_offical_header_maps_to_name(self):
        """回归：JD_OFFICIAL 表头「收货人」应映射到 name，保证编辑写回。"""
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = [{"fields": {"name": ""}}]
        frame = mock.Mock()
        tree = mock.Mock()
        tree.index.return_value = 0
        tree.heading.side_effect = {"#1": "序号", "#2": "收货人"}.get
        frame._tree = tree
        app._frame = frame

        app._on_cell_edited("iid1", "#2", "王五")

        self.assertEqual(app._row_data[0]["fields"]["name"], "王五")

    def test_on_select_all_updates_rows(self):
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = [
            {"fields": {"name": "a"}, "selected": False},
            {"fields": {"name": "b"}, "selected": False},
        ]
        app._on_select_all(True)
        self.assertTrue(all(r["selected"] for r in app._row_data))
        app._on_select_all(False)
        self.assertTrue(all(not r["selected"] for r in app._row_data))

    def test_delete_selected_rows_removes_checked(self):
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = [
            {"fields": {"name": "a"}, "selected": True},
            {"fields": {"name": "b"}, "selected": False},
        ]
        app._template_key = "JD_MONTHLY"
        app._frame = mock.Mock()
        with mock.patch.object(main_mod, "messagebox") as msg, \
                mock.patch.object(main_mod, "save_collected_by_template") as save:
            msg.askyesno.return_value = True
            app._delete_selected_rows()
        self.assertEqual(len(app._row_data), 1)
        self.assertEqual(app._row_data[0]["fields"]["name"], "b")
        save.assert_called_once_with("JD_MONTHLY", app._row_data)

    def test_delete_selected_rows_prompts_when_none(self):
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = [{"fields": {"name": "a"}, "selected": False}]
        with mock.patch.object(main_mod, "messagebox") as msg:
            app._delete_selected_rows()
        msg.showinfo.assert_called_once()
        self.assertEqual(len(app._row_data), 1)


    def test_clipboard_with_auto_recognize_off_appends_single_line(self):
        """自动识别关闭时，多行剪贴板内容应折叠为一行后追加。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = False
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = "receiver"

        app.handle_clipboard_text(
            "张三 13800138000\r\n\r\n北京市朝阳区xx路1号 "
        )

        app._frame.append_receiver.assert_called_once_with(
            "张三 13800138000 北京市朝阳区xx路1号"
        )

    def test_local_auto_recognize_receives_single_line_from_clipboard(self):
        """本地自动识别应把多行剪贴板作为一条收件人处理。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = self._complete_sender_config()
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = "receiver"
        app._frame.get_sender_text.return_value = ""
        app._recognition_config_ready = mock.Mock(return_value=True)
        app._resolve_current_recognition_sender_fields = mock.Mock(return_value={})
        app._merge_fields = mock.Mock(return_value={"name": "张三"})
        app._append_row = mock.Mock()

        with mock.patch.object(
            main_mod, "recognize_batch", return_value=[{"name": "张三"}]
        ) as recognize_batch:
            app.handle_clipboard_text(
                "张三 13800138000\n北京市朝阳区xx路1号"
            )

        recognize_batch.assert_called_once_with(
            "张三 13800138000 北京市朝阳区xx路1号"
        )
        app._append_row.assert_called_once_with({"name": "张三"})

    def test_manual_receiver_lines_are_preserved_for_text_recognition(self):
        """手动换行仍应作为多个收件人的分隔符传给文本识别。"""
        app = self._make_recognize_app()
        receiver_text = (
            "张三 13800138000 北京市朝阳区xx路1号\n"
            "李四 13900139000 上海市浦东新区yy路2号"
        )
        app._frame.get_receiver_text.return_value = receiver_text

        with mock.patch.object(
            main_mod, "recognize_batch", return_value=[{"name": "张三"}]
        ) as recognize_batch:
            app._on_recognize()

        recognize_batch.assert_called_once_with(receiver_text)

    def test_duplicate_clipboard_hash_is_marked_in_diagnostic_log(self):
        """不同序列的相同剪贴板内容应记录为近期重复，且日志不包含明文。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = False
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = "receiver"

        with self.assertLogs(main_mod.logger, level="INFO") as captured:
            app.handle_clipboard_text(
                "张三 13800138000 北京市朝阳区",
                source="double_click",
                seq=10,
            )
            app.handle_clipboard_text(
                "张三 13800138000 北京市朝阳区",
                source="poll",
                seq=11,
            )

        messages = "\n".join(captured.output)
        self.assertIn("duplicate_recent=True", messages)
        self.assertNotIn("13800138000", messages)

    def test_auto_recognize_takes_priority_over_receiver_focus(self):
        """回归：自动识别开启时，收件框焦点不应拦截剪辑板文本。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = self._complete_sender_config()
        app._frame = mock.Mock()
        app._frame.get_sender_text.return_value = "张三 13800138000 北京 水果"
        app._frame.get_focus_target.return_value = "receiver"
        app._merge_fields = mock.Mock(return_value={"name": "李四"})
        app._append_row = mock.Mock()

        with mock.patch.object(
            main_mod, "recognize_batch", return_value=[{"name": "李四"}]
        ):
            app.handle_clipboard_text("李四 13900139000 上海 文件")

        app._frame.append_receiver.assert_not_called()
        app._append_row.assert_called_once_with({"name": "李四"})

    def test_sender_focus_takes_priority_over_auto_recognize(self):
        """寄件框有焦点时，新剪贴板文本应写入寄件框而不是识别入列表。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = self._complete_sender_config()
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = "sender"
        app._append_row = mock.Mock()

        with mock.patch.object(main_mod, "recognize_batch") as recognize:
            app.handle_clipboard_text("李四 13900139000 上海 文件")

        app._frame.replace_sender_selection.assert_called_once_with(
            "李四 13900139000 上海 文件"
        )
        app._append_row.assert_not_called()
        recognize.assert_not_called()

    def test_sender_focus_route_skips_sender_config_gate(self):
        """寄件框只编辑文本，不应因默认配置缺失而阻断路由。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = {"default_sender": {}}
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = "sender"

        app.handle_clipboard_text("王五 13700137000 北京市 文件")

        app._frame.replace_sender_selection.assert_called_once_with(
            "王五 13700137000 北京市 文件"
        )
        app._frame.set_status.assert_not_called()

    def test_auto_route_replaces_selected_sender_text(self):
        """回归：自动路由到寄件框时，应替换选区而不是整段覆盖。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = False
        app._config = {}
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = "sender"

        app.handle_clipboard_text("13900139000")

        app._frame.replace_sender_selection.assert_called_once_with("13900139000")
        app._frame.set_sender_text.assert_not_called()

    def test_deepseek_is_always_enabled_even_with_legacy_false(self):
        """旧配置关闭 DeepSeek 时，运行时仍应强制使用 DeepSeek。"""
        app = main_mod.App.__new__(main_mod.App)
        app._config = {"deepseek": {"enabled": False}}
        self.assertTrue(app._deepseek_enabled())

    def test_auto_recognize_blocks_when_sender_config_incomplete(self):
        """回归：寄件框为空且寄件信息配置不完整时，阻断识别并提示配置。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = {
            "default_sender": {
                "sender_name": "张三",
                "sender_address": "",
                "items_text": "",
                "sender_phone": "",
                "sender_landline": "",
            }
        }
        app._frame = mock.Mock()
        app._frame.get_sender_text.return_value = ""
        app._frame.get_focus_target.return_value = "receiver"
        app._append_row = mock.Mock()

        with mock.patch.object(main_mod, "messagebox") as msg:
            app.handle_clipboard_text("李四 13900139000 上海 文件")

        msg.showwarning.assert_not_called()
        app._frame.set_status.assert_called_once_with(
            "寄件信息或流向产品配置未完成，操作前请先配置"
        )
        app._frame.append_receiver.assert_not_called()
        app._append_row.assert_not_called()

    def test_auto_recognize_continues_when_sender_config_complete(self):
        """回归：寄件框为空但寄件信息配置完整时，仍自动识别入列表。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = {
            "default_sender": {
                "sender_name": "张三",
                "sender_address": "北京",
                "items_text": "水果",
                "sender_phone": "13800138000",
                "sender_landline": "",
            }
        }
        app._frame = mock.Mock()
        app._frame.get_sender_text.return_value = ""
        app._frame.get_focus_target.return_value = "receiver"
        app._merge_fields = mock.Mock(return_value={"name": "李四"})
        app._append_row = mock.Mock()

        with mock.patch.object(
            main_mod, "recognize_batch", return_value=[{"name": "李四"}]
        ), mock.patch.object(main_mod, "messagebox") as msg:
            app.handle_clipboard_text("李四 13900139000 上海 文件")

        msg.showwarning.assert_not_called()
        app._frame.append_receiver.assert_not_called()
        app._append_row.assert_called_once_with({"name": "李四"})


    def _make_recognize_app(self, template_key="JD_MONTHLY"):
        """构造文本识别测试所需的 App 最小实例。"""
        app = main_mod.App.__new__(main_mod.App)
        app._template_key = template_key
        app._row_data = []
        app._config = {
            "selected_sender": "寄件人1",
            "default_sender": {
                "sender_name": "默认寄件人",
                "sender_phone": "13800138000",
                "sender_landline": "",
                "sender_address": "北京市朝阳区",
                "items_text": "水果",
            },
        }
        app._frame = mock.Mock()
        app._frame.get_receiver_text.return_value = "李四 13900139000 上海市浦东新区"
        app._frame.get_sender_text.return_value = ""
        app._append_row = mock.Mock()
        app._merge_fields = mock.Mock(return_value={"name": "李四"})
        return app

    def test_jd_monthly_text_recognize_prefers_sender_text(self):
        """京东月结：已选组且文本框有内容时，文本框解析结果优先。"""
        app = self._make_recognize_app()
        app._frame.get_sender_text.return_value = "王五 13700137000 北京市 文件"
        app._resolve_sender_fields = mock.Mock(
            return_value={"sender_name": "王五"}
        )
        app._default_sender_fields = mock.Mock()

        with mock.patch.object(
            main_mod, "recognize_batch", return_value=[{"name": "李四"}]
        ):
            app._on_recognize()

        app._resolve_sender_fields.assert_called_once_with(
            "王五 13700137000 北京市 文件"
        )
        app._default_sender_fields.assert_not_called()
        app._append_row.assert_called_once_with({"name": "李四"})
        app._frame.clear_receiver_text.assert_called_once()

    def test_jd_monthly_text_recognize_falls_back_default_when_sender_text_empty(self):
        """京东月结：已选组但文本框为空时，使用默认寄件配置。"""
        app = self._make_recognize_app()
        default_fields = {"sender_name": "默认寄件人"}
        app._resolve_sender_fields = mock.Mock()
        app._default_sender_fields = mock.Mock(return_value=default_fields)
        app._merge_fields.return_value = {"name": "李四", "sender_name": "默认寄件人"}

        with mock.patch.object(
            main_mod, "recognize_batch", return_value=[{"name": "李四"}]
        ):
            app._on_recognize()

        app._resolve_sender_fields.assert_not_called()
        app._default_sender_fields.assert_called_once()
        app._append_row.assert_called_once_with(
            {"name": "李四", "sender_name": "默认寄件人"}
        )

    def test_jd_monthly_text_recognize_blocks_when_default_incomplete(self):
        """京东月结：已选组但文本框为空且默认配置不完整时阻断。"""
        app = self._make_recognize_app()
        app._config["default_sender"]["items_text"] = ""
        app._ensure_recognition_config = mock.Mock(return_value=False)

        app._on_recognize()

        app._ensure_recognition_config.assert_called_once_with("文本识别")
        app._append_row.assert_not_called()
        app._frame.clear_receiver_text.assert_not_called()

    def test_jd_monthly_text_recognize_ignores_text_when_no_sender_selected(self):
        """京东月结：未选择寄件人组时忽略文本框，使用默认寄件配置。"""
        app = self._make_recognize_app()
        app._config["selected_sender"] = ""
        app._frame.get_sender_text.return_value = "王五 13700137000 北京市 文件"
        app._resolve_sender_fields = mock.Mock()
        app._default_sender_fields = mock.Mock(
            return_value={"sender_name": "默认寄件人"}
        )

        with mock.patch.object(
            main_mod, "recognize_batch", return_value=[{"name": "李四"}]
        ):
            app._on_recognize()

        app._resolve_sender_fields.assert_not_called()
        app._default_sender_fields.assert_called_once()
        app._append_row.assert_called_once()

    def test_jd_monthly_text_recognize_blocks_when_no_group_and_default_incomplete(self):
        """京东月结：未选择寄件人组且默认配置不完整时阻断。"""
        app = self._make_recognize_app()
        app._config["selected_sender"] = ""
        app._config["default_sender"]["sender_name"] = ""
        app._ensure_recognition_config = mock.Mock(return_value=False)

        app._on_recognize()

        app._ensure_recognition_config.assert_called_once_with("文本识别")
        app._append_row.assert_not_called()

    def test_non_jd_monthly_text_recognize_uses_default_without_sender_group(self):
        """非京东月结模板在未选寄件组时统一使用默认寄件配置。"""
        app = self._make_recognize_app(template_key="JD_OFFICIAL")
        app._config["selected_sender"] = ""
        app._config["default_sender"]["items_text"] = "水果"
        app._resolve_sender_fields = mock.Mock()
        app._default_sender_fields = mock.Mock(return_value={"sender_name": "默认寄件人"})

        with mock.patch.object(
            main_mod, "recognize_batch", return_value=[{"name": "李四"}]
        ):
            app._on_recognize()

        app._resolve_sender_fields.assert_not_called()
        app._default_sender_fields.assert_called_once()
        app._append_row.assert_called_once()

    def test_official_weight_headers_map_to_weight_field(self):
        """京东散单重量表头应映射到独立 weight 字段。"""
        self.assertEqual(main_mod.App._field_key("重量（kg）"), "weight")
        self.assertEqual(main_mod.App._field_key("重量(kg)"), "weight")

    def test_empty_fields_contains_weight(self):
        """空字段模型应包含 weight，供识别、列表和导出共用。"""
        from template_manager import empty_fields_dict

        self.assertEqual(empty_fields_dict()["weight"], "")

    def test_empty_fields_contains_item_count(self):
        """空字段模型应包含 item_count，供识别、列表和导出共用。"""
        from template_manager import empty_fields_dict

        self.assertEqual(empty_fields_dict()["item_count"], "")

    def test_official_merge_fields_applies_weight_and_payment_defaults(self):
        """京东散单识别空值时应补充重量和支付方式默认值。"""
        app = main_mod.App.__new__(main_mod.App)
        app._app_config = {}
        app._config = {"selected_template": "JD_OFFICIAL"}
        app._template_key = "JD_OFFICIAL"
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {}
        app._sender_mgr.get_temperature_layer.return_value = ""
        app._sender_mgr.get_payment_method.return_value = ""

        with mock.patch.object(main_mod, "get_flow_strategies", return_value=[]):
            fields = app._merge_fields({
                "weight": "",
                "payment_method": "",
            })

        self.assertEqual(fields["weight"], "1")
        self.assertEqual(fields["payment_method"], "寄付现结")

    def test_official_merge_fields_keeps_existing_weight_and_payment(self):
        """京东散单已有重量和支付方式时不得覆盖。"""
        app = main_mod.App.__new__(main_mod.App)
        app._app_config = {}
        app._config = {"selected_template": "JD_OFFICIAL"}
        app._template_key = "JD_OFFICIAL"
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {}
        app._sender_mgr.get_temperature_layer.return_value = ""
        app._sender_mgr.get_payment_method.return_value = "到付"

        with mock.patch.object(main_mod, "get_flow_strategies", return_value=[]):
            fields = app._merge_fields({
                "weight": "2.5",
                "payment_method": "寄付月结",
            })

        self.assertEqual(fields["weight"], "2.5")
        self.assertEqual(fields["payment_method"], "寄付月结")

    def test_monthly_merge_fields_does_not_apply_official_defaults(self):
        """京东月结不得应用京东散单的重量和支付默认值。"""
        app = main_mod.App.__new__(main_mod.App)
        app._app_config = {}
        app._config = {"selected_template": "JD_MONTHLY"}
        app._template_key = "JD_MONTHLY"
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {}
        app._sender_mgr.get_temperature_layer.return_value = ""
        app._sender_mgr.get_payment_method.return_value = ""

        with mock.patch.object(main_mod, "get_flow_strategies", return_value=[]):
            fields = app._merge_fields({
                "weight": "",
                "payment_method": "",
            })

        self.assertEqual(fields["weight"], "")
        self.assertEqual(fields["payment_method"], "")



    def test_refresh_sender_config_status_combines_restored_rows(self):
        """启动恢复数据且配置缺失时，应展示组合状态提示。"""
        app = main_mod.App.__new__(main_mod.App)
        app._config = {"default_sender": {}}
        app._row_data = [{"fields": {}}]
        app._frame = mock.Mock()

        app._refresh_sender_config_status(restored_count=1)

        app._frame.set_status.assert_called_once_with(
            "已恢复 1 条未导出数据；寄件信息或流向产品配置未完成，操作前请先配置"
        )

    def test_ensure_sender_config_cancel_keeps_action_blocked(self):
        """取消配置提示后，原业务操作应保持阻断。"""
        app = main_mod.App.__new__(main_mod.App)
        app._config = {"default_sender": {}}
        app._row_data = []
        app._frame = mock.Mock()
        app._on_config_clicked = mock.Mock()

        with mock.patch.object(main_mod.messagebox, "askyesno", return_value=False) as ask:
            result = app._ensure_sender_config("文本识别")

        self.assertFalse(result)
        ask.assert_called_once()
        app._on_config_clicked.assert_not_called()

    def test_ensure_sender_config_resumes_after_save(self):
        """完成配置后，应允许原业务操作继续。"""
        app = main_mod.App.__new__(main_mod.App)
        app._config = {"default_sender": {}}
        app._row_data = []
        app._frame = mock.Mock()

        def complete_config():
            app._config["default_sender"] = {
                "sender_name": "张三",
                "sender_email": "",
                "sender_phone": "13900139000",
                "sender_landline": "",
                "sender_address": "上海市浦东新区",
                "items_text": "文件",
            }

        app._on_config_clicked = mock.Mock(side_effect=complete_config)

        with mock.patch.object(main_mod.messagebox, "askyesno", return_value=True):
            result = app._ensure_sender_config("文本识别")

        self.assertTrue(result)
        app._on_config_clicked.assert_called_once()
        app._frame.set_status.assert_called_with("寄件信息配置已完成")

    def test_on_config_saved_refreshes_sender_config_status(self):
        """配置保存后应刷新配置状态提示。"""
        app = main_mod.App.__new__(main_mod.App)
        app._refresh_sender_config_status = mock.Mock()

        with mock.patch.object(main_mod, "SenderManager"), \
                mock.patch.object(main_mod, "save_config"):
            app._on_config_saved({})

        app._refresh_sender_config_status.assert_called_once()
    def test_auto_toggle_stays_off_when_config_canceled(self):
        """取消配置后自动识别开关必须恢复关闭。"""
        app = main_mod.App.__new__(main_mod.App)
        app._config = {}
        app._frame = mock.Mock()
        app._ensure_recognition_config = mock.Mock(return_value=False)

        with mock.patch.object(main_mod, "save_config") as save:
            app._on_auto_toggle(True)

        self.assertFalse(app._auto_recognize)
        app._ensure_recognition_config.assert_called_once_with("自动识别")
        app._frame.set_auto_recognize_state.assert_called_once_with(False)
        save.assert_called_once()

    def test_auto_toggle_continues_when_config_confirmed(self):
        """配置确认完成后自动识别应保持开启。"""
        app = main_mod.App.__new__(main_mod.App)
        app._config = {}
        app._frame = mock.Mock()
        app._ensure_recognition_config = mock.Mock(return_value=True)

        with mock.patch.object(main_mod, "save_config") as save:
            app._on_auto_toggle(True)

        self.assertTrue(app._auto_recognize)
        app._ensure_recognition_config.assert_called_once_with("自动识别")
        app._frame.set_auto_recognize_state.assert_not_called()
        save.assert_called_once()
    def test_text_recognize_blocks_when_sender_text_exists_but_config_incomplete(self):
        """寄件文本框有内容时仍必须先通过默认配置门禁。"""
        app = self._make_recognize_app()
        app._frame.get_sender_text.return_value = "王五 13700137000 北京市 文件"
        app._config["default_sender"]["items_text"] = ""
        app._ensure_recognition_config = mock.Mock(return_value=False)

        app._on_recognize()

        app._ensure_recognition_config.assert_called_once_with("文本识别")
        app._append_row.assert_not_called()
        app._frame.clear_receiver_text.assert_not_called()

    def test_export_blocks_when_sender_config_incomplete(self):
        """一键保存前必须通过默认寄件配置门禁。"""
        app = self._base_app()
        app._config = {"default_sender": {}}
        app._row_data = [
            {"fields": {"name": "张三", "full_address": "北京", "phone": "13900139000"}}
        ]
        app._ensure_recognition_config = mock.Mock(return_value=False)

        app._export_excel()

        app._ensure_recognition_config.assert_called_once_with("一键保存")
    def test_auto_recognize_blocks_when_config_incomplete_even_with_sender_text(self):
        """后台自动识别不得用寄件文本框绕过默认配置门禁。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = {"default_sender": {"sender_name": "张三"}}
        app._frame = mock.Mock()
        app._frame.get_sender_text.return_value = "王五 13700137000 北京市 文件"
        app._merge_fields = mock.Mock(return_value={"name": "李四"})
        app._append_row = mock.Mock()

        with mock.patch.object(
            main_mod, "recognize_batch", return_value=[{"name": "李四"}]
        ), mock.patch.object(main_mod, "messagebox") as msg:
            app.handle_clipboard_text("李四 13900139000 上海 文件")

        msg.showwarning.assert_not_called()
        app._frame.set_status.assert_called_once_with(
            "寄件信息或流向产品配置未完成，操作前请先配置"
        )
        app._append_row.assert_not_called()
    def test_config_status_does_not_label_existing_rows_as_restored(self):
        """运行期间已有数据时，状态刷新不得误标为启动恢复。"""
        app = main_mod.App.__new__(main_mod.App)
        app._config = self._complete_sender_config()
        app._row_data = [{"fields": {}}]
        app._frame = mock.Mock()

        app._refresh_sender_config_status()

        app._frame.set_status.assert_called_once_with("")
    def test_merge_fields_uses_configured_item_type(self):
        """物品类型必须取默认寄件配置，并清空识别商品。"""
        app = main_mod.App.__new__(main_mod.App)
        app._app_config = {}
        app._config = {
            "default_sender": {
                "items_text": "文件",
            }
        }
        app._template_key = "JD_MONTHLY"
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {}
        app._sender_mgr.get_temperature_layer.return_value = ""
        app._sender_mgr.get_payment_method.return_value = ""
        app._sender_mgr.get_selected_strategy_id.return_value = ""

        fields = app._merge_fields({
            "name": "张三",
            "phone": "13800138000",
            "items": [{"name": "苹果", "raw": "苹果x2", "qty": "2"}],
            "items_text": "苹果x2",
            "notes": "苹果x2; 周末配送",
        })

        self.assertEqual(fields["items"], [])
        self.assertEqual(fields["items_text"], "文件")
        self.assertEqual(fields["notes"], "苹果x2; 周末配送")

    def test_merge_fields_clears_item_count_when_recognition_disabled(self):
        """未勾选识别件数时，即使解析器返回件数也不得回填。"""
        app = main_mod.App.__new__(main_mod.App)
        app._app_config = {}
        app._config = {
            "default_sender": {
                "items_text": "文件",
                "recognize_item_count": False,
            }
        }
        app._template_key = "JD_MONTHLY"
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {}
        app._sender_mgr.get_temperature_layer.return_value = ""
        app._sender_mgr.get_payment_method.return_value = ""
        app._sender_mgr.get_selected_strategy_id.return_value = ""

        fields = app._merge_fields({"name": "张三", "item_count": "5"})

        self.assertEqual(fields["item_count"], "")

    def test_merge_fields_keeps_item_count_when_recognition_enabled(self):
        """勾选识别件数时，应保留已经识别的总件数。"""
        app = main_mod.App.__new__(main_mod.App)
        app._app_config = {}
        app._config = {
            "default_sender": {
                "items_text": "文件",
                "recognize_item_count": True,
            }
        }
        app._template_key = "JD_MONTHLY"
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {}
        app._sender_mgr.get_temperature_layer.return_value = ""
        app._sender_mgr.get_payment_method.return_value = ""
        app._sender_mgr.get_selected_strategy_id.return_value = ""

        fields = app._merge_fields({"name": "张三", "item_count": "5"})

        self.assertEqual(fields["item_count"], "5")

    def test_auto_recognize_uses_configured_item_type(self):
        """自动识别应把商品归备注并使用配置物品类型。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = self._complete_sender_config()
        app._config["default_sender"]["items_text"] = "文件"
        app._template_key = "JD_MONTHLY"
        app._app_config = {}
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = ""
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {}
        app._sender_mgr.get_temperature_layer.return_value = ""
        app._sender_mgr.get_payment_method.return_value = ""
        app._sender_mgr.get_selected_strategy_id.return_value = ""
        app._append_row = mock.Mock()

        app.handle_clipboard_text(
            "张三 13800138000 北京市朝阳区xx路1号 苹果x2 周末配送"
        )

        fields = app._append_row.call_args.args[0]
        self.assertEqual(fields["items"], [])
        self.assertEqual(fields["items_text"], "文件")
        self.assertIn("苹果x2", fields["notes"])
        self.assertIn("周末配送", fields["notes"])


    def test_auto_recognize_prefers_selected_sender_text(self):
        """自动识别应优先使用当前寄件人组文本框。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = self._complete_sender_config()
        app._config["selected_sender"] = "寄件人1"
        app._config["default_sender"]["items_text"] = "文件"
        app._template_key = "JD_MONTHLY"
        app._app_config = {}
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = ""
        app._frame.get_sender_text.return_value = "王五 13700137000 北京市朝阳区"
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {
            "sender_name": "默认寄件人",
            "sender_phone": "13800138000",
            "sender_landline": "",
            "sender_address": "北京市朝阳区",
        }
        app._sender_mgr.get_temperature_layer.return_value = ""
        app._sender_mgr.get_payment_method.return_value = ""
        app._sender_mgr.get_selected_strategy_id.return_value = ""
        app._append_row = mock.Mock()

        app.handle_clipboard_text("李四 13900139000 上海市浦东新区 文件")

        fields = app._append_row.call_args.args[0]
        self.assertEqual(fields["sender_name"], "王五")
        self.assertEqual(fields["sender_phone"], "13700137000")
        app._sender_mgr.get_selected_sender_fields.assert_not_called()

    def test_auto_recognize_uses_default_when_selected_sender_text_empty(self):
        """寄件文本框为空时应使用默认配置，而不是寄件人档案旧值。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = self._complete_sender_config()
        app._config["selected_sender"] = "寄件人1"
        app._template_key = "JD_MONTHLY"
        app._app_config = {}
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = ""
        app._frame.get_sender_text.return_value = ""
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {
            "sender_name": "寄件人档案旧值",
            "sender_phone": "13600136000",
            "sender_landline": "",
            "sender_address": "旧地址",
        }
        app._sender_mgr.get_temperature_layer.return_value = ""
        app._sender_mgr.get_payment_method.return_value = ""
        app._sender_mgr.get_selected_strategy_id.return_value = ""
        app._append_row = mock.Mock()

        app.handle_clipboard_text("李四 13900139000 上海市浦东新区 文件")

        fields = app._append_row.call_args.args[0]
        self.assertEqual(fields["sender_name"], "默认寄件人")
        self.assertEqual(fields["sender_phone"], "13800138000")
        app._sender_mgr.get_selected_sender_fields.assert_not_called()
    def test_merge_fields_does_not_default_first_strategy(self):
        """未选择流向策略时不得静默使用第一条。"""
        app = main_mod.App.__new__(main_mod.App)
        app._config = self._complete_sender_config()
        app._config["selected_strategy"] = {}
        app._template_key = "JD_MONTHLY"
        app._app_config = {
            "flow_product_config": {
                "JD_MONTHLY": {
                    "strategies": [
                        {
                            "id": "p0",
                            "name": "全流向-生鲜特快",
                            "rules": [],
                            "fallback_product": "生鲜特快",
                        }
                    ]
                }
            }
        }
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {}
        app._sender_mgr.get_temperature_layer.return_value = ""
        app._sender_mgr.get_payment_method.return_value = ""
        app._sender_mgr.get_selected_strategy_id.return_value = ""

        fields = app._merge_fields({
            "name": "张三",
            "phone": "13800138000",
            "province": "北京",
            "city": "北京",
            "delivery_product": "",
        })

        self.assertEqual(fields["delivery_product"], "")

    def test_recognition_config_requires_flow_strategy(self):
        """寄件信息完整但未选择流向产品时，识别配置仍不完整。"""
        app = main_mod.App.__new__(main_mod.App)
        app._config = self._complete_sender_config()
        app._config["selected_strategy"] = {}
        app._template_key = "JD_MONTHLY"
        app._app_config = {
            "flow_product_config": {
                "JD_MONTHLY": {
                    "strategies": [
                        {"id": "p0", "name": "全流向-生鲜特快", "rules": [], "fallback_product": "生鲜特快"}
                    ]
                }
            }
        }
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_strategy_id.return_value = ""

        self.assertFalse(app._recognition_config_ready())

    def test_ensure_recognition_config_prompts_for_flow_strategy(self):
        """显式识别缺少流向配置时应引导配置并继续原操作。"""
        app = main_mod.App.__new__(main_mod.App)
        app._config = self._complete_sender_config()
        app._config["selected_strategy"] = {}
        app._template_key = "JD_MONTHLY"
        app._app_config = {
            "flow_product_config": {
                "JD_MONTHLY": {
                    "strategies": [
                        {"id": "p0", "name": "全流向-生鲜特快", "rules": [], "fallback_product": "生鲜特快"}
                    ]
                }
            }
        }
        app._frame = mock.Mock()

        def select_strategy():
            app._config["selected_strategy"]["JD_MONTHLY"] = "p0"

        app._on_config_clicked = mock.Mock(side_effect=select_strategy)

        with mock.patch.object(main_mod.messagebox, "askyesno", return_value=True):
            result = app._ensure_recognition_config("文本识别")

        self.assertTrue(result)
        app._on_config_clicked.assert_called_once()
        app._frame.set_status.assert_called_with("识别配置已完成")

    def test_background_auto_recognize_blocks_without_flow_strategy(self):
        """后台自动识别缺少流向配置时只更新状态，不生成列表。"""
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = self._complete_sender_config()
        app._config["selected_strategy"] = {}
        app._template_key = "JD_MONTHLY"
        app._app_config = {
            "flow_product_config": {
                "JD_MONTHLY": {
                    "strategies": [
                        {"id": "p0", "name": "全流向-生鲜特快", "rules": [], "fallback_product": "生鲜特快"}
                    ]
                }
            }
        }
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = ""
        app._append_row = mock.Mock()

        app.handle_clipboard_text("张三 13800138000 北京市朝阳区 苹果x2")

        app._frame.set_status.assert_called_once_with(
            "寄件信息或流向产品配置未完成，操作前请先配置"
        )
        app._append_row.assert_not_called()


if __name__ == "__main__":
    unittest.main()
