"""DeepSeek 识别入口集成测试。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import main as main_mod
from deepseek_key_tool import collect_generated_secret_datas
from ai_recognition import RecognitionOutcome, SplitOutcome


class DeepSeekIntegrationTest(unittest.TestCase):
    def test_manual_recognize_submits_background_job_when_enabled(self):
        app = main_mod.App.__new__(main_mod.App)
        app._config = {"deepseek": {"enabled": True}}
        app._frame = mock.Mock()
        app._frame.get_receiver_text.return_value = "李四 13900139000 上海市浦东新区"
        app._frame.get_sender_text.return_value = "王五 13700137000 北京市"
        app._ensure_recognition_config = mock.Mock(return_value=True)
        app._submit_ai_job = mock.Mock()

        app._on_recognize()

        app._submit_ai_job.assert_called_once_with(
            "manual", "王五 13700137000 北京市", "李四 13900139000 上海市浦东新区"
        )
        app._frame.clear_receiver_text.assert_not_called()

    def test_auto_order_like_submits_background_job_when_enabled(self):
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = {"deepseek": {"enabled": True}}
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = "receiver"
        app._frame.get_sender_text.return_value = "王五 13700137000 北京市"
        app._recognition_config_ready = mock.Mock(return_value=True)
        app._submit_ai_job = mock.Mock()

        app.handle_clipboard_text("李四 13900139000 上海市")

        app._submit_ai_job.assert_called_once_with(
            "auto", "王五 13700137000 北京市", "李四 13900139000 上海市"
        )

    def test_repeated_manual_recognize_while_pending_submits_once(self):
        app = main_mod.App.__new__(main_mod.App)
        app._config = {
            "deepseek": {
                "enabled": True,
                "timeout_seconds": 25,
                "max_retries": 1,
            }
        }
        app._frame = mock.Mock()
        app._frame.get_receiver_text.return_value = "张三 13800138000 北京市朝阳区"
        app._frame.get_sender_text.return_value = "李四 13900139000 上海市"
        app._ensure_recognition_config = mock.Mock(return_value=True)
        app._submit_ai_job = mock.Mock()
        app._manual_recognition_signature = ""
        app._manual_recognition_lock_until = 0.0

        app._on_recognize()
        app._on_recognize()

        app._submit_ai_job.assert_called_once_with(
            "manual",
            "李四 13900139000 上海市",
            "张三 13800138000 北京市朝阳区",
        )
        app._frame.set_recognize_button_state.assert_called_once_with(False)

    def test_manual_recognition_lock_failure_releases_button(self):
        app = main_mod.App.__new__(main_mod.App)
        app._frame = mock.Mock()
        app._manual_recognition_signature = "abc"
        app._manual_recognition_lock_until = 9999999999.0
        outcome = RecognitionOutcome(
            sender_fields={},
            receiver_rows=[],
            source="error",
            warnings=["DeepSeek 识别失败"],
        )

        app._apply_recognition_outcome("manual", outcome)

        self.assertEqual(app._manual_recognition_signature, "")
        self.assertEqual(app._manual_recognition_lock_until, 0.0)
        app._frame.set_recognize_button_state.assert_called_once_with(True)

    def test_manual_recognition_lock_success_releases_button(self):
        app = main_mod.App.__new__(main_mod.App)
        app._frame = mock.Mock()
        app._row_data = []
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {}
        app._merge_fields = mock.Mock(return_value={"name": "李四"})
        app._append_row = mock.Mock()
        app._manual_recognition_signature = "abc"
        app._manual_recognition_lock_until = 9999999999.0
        outcome = RecognitionOutcome(
            sender_fields={},
            receiver_rows=[{"name": "李四"}],
            source="deepseek",
            warnings=[],
        )

        app._apply_recognition_outcome("manual", outcome)

        self.assertEqual(app._manual_recognition_signature, "")
        app._frame.set_recognize_button_state.assert_called_once_with(True)

    def test_manual_recognition_lock_timeout_is_ninety_seconds(self):
        app = main_mod.App.__new__(main_mod.App)
        app._config = {
            "deepseek": {
                "enabled": True,
                "timeout_seconds": 25,
                "max_retries": 1,
            }
        }
        self.assertEqual(app._manual_recognition_lock_timeout(), 90)

    def test_expired_manual_recognition_lock_is_released(self):
        app = main_mod.App.__new__(main_mod.App)
        app._frame = mock.Mock()
        app._manual_recognition_signature = "legacy"
        app._manual_recognition_lock_until = 1.0

        app._expire_manual_recognition_lock_if_needed(now=1000.0)

        self.assertEqual(app._manual_recognition_signature, "")
        app._frame.set_recognize_button_state.assert_called_once_with(True)

    def test_auto_off_clipboard_submits_split_job(self):
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = False
        app._config = {
            "deepseek": {"enabled": True},
            "default_sender": {
                "recognize_multi_receiver_single_text": True,
            },
        }
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = "receiver"
        app._submit_ai_job = mock.Mock()

        app.handle_clipboard_text(
            "张三 13800138000 北京市朝阳区\n"
            "李四 13900139000 上海市浦东新区"
        )

        app._submit_ai_job.assert_called_once_with(
            "split_clipboard",
            "",
            "张三 13800138000 北京市朝阳区\n李四 13900139000 上海市浦东新区",
        )
        app._frame.append_receiver.assert_not_called()

    def test_auto_off_without_multi_receiver_append_single_line(self):
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = False
        app._config = {
            "deepseek": {"enabled": True},
            "default_sender": {
                "recognize_multi_receiver_single_text": False,
            },
        }
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = "receiver"
        app._submit_ai_job = mock.Mock()

        app.handle_clipboard_text(
            "张三 13800138000 北京市朝阳区\n"
            "李四 13900139000 上海市浦东新区"
        )

        app._submit_ai_job.assert_not_called()
        app._frame.append_receiver.assert_called_once_with(
            "张三 13800138000 北京市朝阳区 李四 13900139000 上海市浦东新区"
        )

    def test_auto_on_without_multi_receiver_uses_single_line(self):
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = {
            "deepseek": {"enabled": True},
            "default_sender": {
                "recognize_multi_receiver_single_text": False,
            },
        }
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = "receiver"
        app._frame.get_sender_text.return_value = "王五 13700137000 北京市"
        app._recognition_config_ready = mock.Mock(return_value=True)
        app._submit_ai_job = mock.Mock()

        app.handle_clipboard_text(
            "张三 13800138000 北京市朝阳区\n"
            "李四 13900139000 上海市浦东新区"
        )

        app._submit_ai_job.assert_called_once_with(
            "auto",
            "王五 13700137000 北京市",
            "张三 13800138000 北京市朝阳区 李四 13900139000 上海市浦东新区",
        )

    def test_submit_ai_job_uses_line_mode_when_multi_receiver_disabled(self):
        app = main_mod.App.__new__(main_mod.App)
        app._config = {
            "deepseek": {"enabled": True},
            "default_sender": {
                "recognize_multi_receiver_single_text": False,
            },
        }
        app._ai_worker = mock.Mock()
        app._pending_ai_jobs = {}
        app._ai_request_seq = 0

        app._submit_ai_job("manual", "", "张三\n李四")

        self.assertEqual(
            app._ai_worker.submit.call_args.kwargs["operation"],
            "recognize_line",
        )

    def test_submit_ai_job_uses_smart_mode_when_multi_receiver_enabled(self):
        app = main_mod.App.__new__(main_mod.App)
        app._config = {
            "deepseek": {"enabled": True},
            "default_sender": {
                "recognize_multi_receiver_single_text": True,
            },
        }
        app._ai_worker = mock.Mock()
        app._pending_ai_jobs = {}
        app._ai_request_seq = 0

        app._submit_ai_job("manual", "", "张三 李四")

        self.assertEqual(
            app._ai_worker.submit.call_args.kwargs["operation"],
            "recognize_smart",
        )

    def test_split_outcome_appends_auditable_lines(self):
        app = main_mod.App.__new__(main_mod.App)
        app._frame = mock.Mock()
        app._config = {"deepseek": {"enabled": True}}
        job = {"receiver_text": "张三 13800138000 北京市朝阳区 李四 13900139000 上海市浦东新区"}
        outcome = SplitOutcome(
            lines=[
                "张三 13800138000 北京市朝阳区",
                "李四 13900139000 上海市浦东新区",
            ],
            source="deepseek",
            warnings=[],
        )

        with self.assertLogs(main_mod.logger, level="INFO") as captured:
            app._apply_split_outcome(job, outcome)

        app._frame.append_receiver.assert_called_once_with(
            "张三 13800138000 北京市朝阳区\n李四 13900139000 上海市浦东新区"
        )
        self.assertIn("审核", app._frame.set_status.call_args.args[0])
        messages = "\n".join(captured.output)
        self.assertIn("智能切分完成", messages)
        self.assertIn("count=2", messages)
        self.assertNotIn("13800138000", messages)

    def test_split_failure_preserves_raw_text_for_review(self):
        app = main_mod.App.__new__(main_mod.App)
        app._frame = mock.Mock()
        raw = "张三 13800138000 北京市朝阳区\n李四 13900139000 上海市浦东新区"
        job = {"receiver_text": raw}
        outcome = SplitOutcome(lines=[], source="error", warnings=["切分失败"])

        app._apply_split_outcome(job, outcome)

        app._frame.append_receiver.assert_called_once_with(raw)
        self.assertIn("切分失败", app._frame.set_status.call_args.args[0])

    def test_poll_applies_outcome_and_repeats(self):
        app = main_mod.App.__new__(main_mod.App)
        outcome = RecognitionOutcome(
            sender_fields={"sender_name": "王五"},
            receiver_rows=[{"name": "李四"}],
            source="deepseek",
            warnings=[],
        )
        app._ai_worker = mock.Mock()
        app._ai_worker.poll_result.side_effect = [("ai-1", outcome, None), None]
        app._pending_ai_jobs = {"ai-1": {"kind": "manual"}}
        app._apply_recognition_outcome = mock.Mock()
        app._frame = mock.Mock()
        app._frame.winfo_exists.return_value = False

        app._poll_ai_results()

        app._apply_recognition_outcome.assert_called_once_with("manual", outcome)

    def test_apply_outcome_merges_sender_and_clears_manual_text(self):
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = []
        app._frame = mock.Mock()
        app._sender_mgr = mock.Mock()
        app._sender_mgr.get_selected_sender_fields.return_value = {}
        app._merge_fields = mock.Mock(side_effect=lambda row, sender: {"name": row["name"], "sender": sender})
        app._append_row = mock.Mock()
        outcome = RecognitionOutcome(
            sender_fields={"sender_name": "王五"},
            receiver_rows=[{"name": "李四"}],
            source="deepseek",
            warnings=[],
        )

        app._apply_recognition_outcome("manual", outcome)

        app._append_row.assert_called_once_with({"name": "李四", "sender": {"sender_name": "王五"}})
        app._frame.clear_receiver_text.assert_called_once()
        self.assertIn("已识别", app._frame.set_status.call_args.args[0])


class PackagingLayoutTest(unittest.TestCase):
    """验证可选密钥文件的打包收集规则。"""

    def test_generated_secret_files_are_optional(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(collect_generated_secret_datas(directory), [])
            secret = Path(directory) / "app_secret.generated.json"
            key = Path(directory) / "app_secret_key.generated.py"
            secret.write_text("{}", encoding="utf-8")
            key.write_text("SECRET_KEY_B64 = ''\n", encoding="utf-8")
            self.assertEqual(
                collect_generated_secret_datas(directory),
                [
                    ("app_secret.generated.json", "."),
                    ("app_secret_key.generated.py", "."),
                ],
            )


    def test_auto_multiline_clipboard_stays_raw_for_one_smart_recognition(self):
        app = main_mod.App.__new__(main_mod.App)
        app._auto_recognize = True
        app._config = {
            "deepseek": {"enabled": True},
            "default_sender": {
                "recognize_multi_receiver_single_text": True,
            },
        }
        app._frame = mock.Mock()
        app._frame.get_focus_target.return_value = "receiver"
        app._frame.get_sender_text.return_value = "王五 13700137000 北京市"
        app._recognition_config_ready = mock.Mock(return_value=True)
        app._submit_ai_job = mock.Mock()

        app.handle_clipboard_text(
            "张三 13800138000 北京市朝阳区xx路1号\n"
            "李四 13900139000 上海市浦东新区yy路2号"
        )

        app._submit_ai_job.assert_called_once_with(
            "auto",
            "王五 13700137000 北京市",
            "张三 13800138000 北京市朝阳区xx路1号\n李四 13900139000 上海市浦东新区yy路2号",
        )


    def test_build_batch_checks_pyinstaller_exit_code(self):
        content = Path(__file__).with_name("build.bat").read_text(encoding="utf-8")
        self.assertIn("PyInstaller 打包失败", content)
        self.assertIn("if errorlevel 1", content)


    def test_build_batch_uses_script_directory_and_windows_line_endings(self):
        batch = Path(__file__).with_name("build.bat")
        raw = batch.read_bytes()
        content = raw.decode("utf-8")
        self.assertIn('cd /d "%~dp0"', content)
        self.assertTrue(content.startswith("@echo off"))
        self.assertIn("\r\n", raw.decode("utf-8"))
        self.assertTrue(content.rstrip().endswith("pause"))


    def test_mixed_outcome_status_uses_needs_review_wording(self):
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = []
        app._frame = mock.Mock()
        app._merge_fields = mock.Mock(return_value={"name": ""})
        app._append_row = mock.Mock()
        outcome = RecognitionOutcome(
            sender_fields={},
            receiver_rows=[{"name": ""}],
            source="mixed",
            warnings=["DeepSeek 未返回有效收件人信息，原文已放入备注"],
        )

        app._apply_recognition_outcome("auto", outcome)

        status = app._frame.set_status.call_args.args[0]
        self.assertIn("需要核对", status)
        self.assertNotIn("本地兜底", status)


    def test_auto_error_preserves_raw_input_in_receiver_box(self):
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = []
        app._frame = mock.Mock()
        raw = "张三 13800138000 北京市朝阳区\n李四 13900139000 上海市浦东新区"
        outcome = RecognitionOutcome(
            sender_fields={},
            receiver_rows=[],
            source="error",
            warnings=["DeepSeek 智能识别失败"],
        )

        app._apply_recognition_outcome(
            "auto",
            outcome,
            job={"receiver_text": raw},
        )

        app._frame.append_receiver.assert_called_once_with(raw)
        self.assertIn("智能识别失败", app._frame.set_status.call_args.args[0])

    def test_error_outcome_does_not_clear_manual_text(self):
        app = main_mod.App.__new__(main_mod.App)
        app._row_data = []
        app._frame = mock.Mock()
        outcome = RecognitionOutcome(
            sender_fields={},
            receiver_rows=[],
            source="error",
            warnings=["DeepSeek 识别失败，未使用本地兜底"],
        )

        app._apply_recognition_outcome("manual", outcome)

        app._frame.clear_receiver_text.assert_not_called()
        self.assertIn("未使用本地兜底", app._frame.set_status.call_args.args[0])

    def test_worker_error_does_not_local_fallback_when_deepseek_enabled(self):
        app = main_mod.App.__new__(main_mod.App)
        app._config = {"deepseek": {"enabled": True}}
        app._ai_worker = mock.Mock()
        app._ai_worker.poll_result.side_effect = [
            ("ai-1", None, RuntimeError("worker failed")),
            None,
        ]
        app._pending_ai_jobs = {"ai-1": {"kind": "manual", "receiver_text": "李四 13900139000 上海市"}}
        app._apply_local_fallback = mock.Mock()
        app._apply_recognition_outcome = mock.Mock()
        app._frame = mock.Mock()
        app._frame.winfo_exists.return_value = False

        app._poll_ai_results()

        app._apply_local_fallback.assert_not_called()
        self.assertIn("未使用本地兜底", app._frame.set_status.call_args.args[0])


    def test_connection_test_uses_current_dialog_config(self):
        app = main_mod.App.__new__(main_mod.App)
        app._config = {"deepseek": {"api_key_enc": "old-user-key", "model": "old-model"}}
        app._master_key = b"8" * 32
        app._secret_manager = mock.Mock()
        app._secret_manager.resolve.return_value = mock.Mock(value="sk-old-user")
        client = mock.Mock()
        client.chat_json.return_value = {}
        app._create_deepseek_client = mock.Mock(return_value=client)
        current_config = {"deepseek": {"api_key_enc": "", "model": "new-model"}}

        with mock.patch.object(main_mod, "SecretManager") as secret_cls, \
                mock.patch.object(main_mod, "resource_path", return_value="builtin.json"):
            secret_cls.return_value.resolve.return_value = mock.Mock(value="sk-built-in")
            app._test_deepseek_connection(current_config, "")

        secret_cls.assert_called_once_with(current_config, "builtin.json", app._master_key)
        app._create_deepseek_client.assert_called_once_with("sk-built-in", current_config)
        app._secret_manager.resolve.assert_not_called()
        client.close.assert_called_once_with()


    def test_deepseek_client_defaults_disable_thinking_and_use_flash(self):
        app = main_mod.App.__new__(main_mod.App)
        app._config = {"deepseek": {"thinking_enabled": True}}
        with mock.patch.object(main_mod, "DeepSeekClient") as client_cls:
            app._create_deepseek_client("sk-1234567890")
        kwargs = client_cls.call_args.kwargs
        self.assertEqual(kwargs["model"], "deepseek-flash")
        self.assertFalse(kwargs["thinking_enabled"])
