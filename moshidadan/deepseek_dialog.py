"""DeepSeek 识别设置弹窗。"""
import copy
import tkinter as tk
from tkinter import messagebox, ttk

from secret_manager import encrypt_api_key


class DeepSeekConfigDialog(tk.Toplevel):
    """配置内置/用户自定义 DeepSeek Key 和模型参数。"""

    def __init__(self, master, config, master_key, on_save, test_connection=None):
        super().__init__(master)
        self._config = copy.deepcopy(config)
        self._master_key = master_key
        self._on_save = on_save
        self._test_connection = test_connection
        self.title("DeepSeek 识别设置")
        self.geometry("640x500")
        self.resizable(False, False)
        self.grab_set()
        self._build_ui()

    def _build_ui(self) -> None:
        """构建配置控件。"""
        cfg = self._config.get("deepseek") or {}
        container = ttk.Frame(self, padding=16)
        container.pack(fill=tk.BOTH, expand=True)

        self._enabled_var = tk.BooleanVar(value=bool(cfg.get("enabled", True)))
        self._model_var = tk.StringVar(value=cfg.get("model", "deepseek-flash"))
        self._timeout_var = tk.StringVar(value=str(cfg.get("timeout_seconds", 25)))
        self._key_var = tk.StringVar(value="")
        self._show_key_var = tk.BooleanVar(value=False)
        self._enabled_check_text = tk.StringVar(
            value=self._check_text(
                "启用 DeepSeek 优先识别",
                self._enabled_var.get(),
            )
        )
        self._show_key_check_text = tk.StringVar(
            value=self._check_text("显示 API Key", self._show_key_var.get())
        )
        self._enabled_var.trace_add("write", self._sync_enabled_check_text)
        self._show_key_var.trace_add("write", self._sync_show_key_check_text)
        self._configure_check_style()

        ttk.Checkbutton(
            container,
            textvariable=self._enabled_check_text,
            variable=self._enabled_var,
            style="DeepSeekCheck.TCheckbutton",
        ).pack(anchor="w", pady=4)

        source = "用户自定义 Key" if cfg.get("api_key_enc") else "内置 Key 或未配置"
        ttk.Label(container, text="当前来源：" + source).pack(anchor="w", pady=(8, 2))
        ttk.Label(
            container,
            text="输入新的自定义 Key 后优先于程序内置 Key",
        ).pack(anchor="w", pady=(0, 4))

        key_row = ttk.Frame(container)
        key_row.pack(fill=tk.X, pady=4)
        self._key_entry = ttk.Entry(
            key_row, textvariable=self._key_var, show="*"
        )
        self._key_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Checkbutton(
            key_row,
            textvariable=self._show_key_check_text,
            variable=self._show_key_var,
            style="DeepSeekCheck.TCheckbutton",
            command=self._toggle_key_visibility,
        ).pack(side=tk.LEFT, padx=(8, 0))

        ttk.Label(container, text="模型").pack(anchor="w", pady=(10, 2))
        ttk.Combobox(
            container,
            textvariable=self._model_var,
            state="readonly",
            values=("deepseek-flash", "deepseek-v4-pro"),
        ).pack(fill=tk.X)

        ttk.Label(container, text="请求超时（秒）").pack(anchor="w")
        ttk.Entry(container, textvariable=self._timeout_var).pack(fill=tk.X)

        footer = ttk.Frame(container)
        footer.pack(fill=tk.X, pady=(18, 0))
        ttk.Button(
            footer,
            text="恢复内置 Key",
            command=self._clear_user_key,
        ).pack(side=tk.LEFT)
        ttk.Button(
            footer,
            text="测试连接",
            command=self._test_clicked,
        ).pack(side=tk.LEFT, padx=8)
        ttk.Button(footer, text="保存", command=self._on_confirm).pack(side=tk.RIGHT)
        ttk.Button(footer, text="取消", command=self.destroy).pack(
            side=tk.RIGHT, padx=8
        )

    def _toggle_key_visibility(self) -> None:
        """切换 API Key 明文显示。"""
        self._key_entry.configure(show="" if self._show_key_var.get() else "*")

    def _read_form(self) -> dict:
        """读取并校验当前表单值。"""
        return {
            "enabled": self._enabled_var.get(),
            "model": self._model_var.get().strip(),
            "timeout_seconds": int(self._timeout_var.get().strip() or "25"),
            "user_api_key": self._key_var.get().strip(),
        }

    def _clear_user_key(self) -> None:
        """清空用户 Key，保存后恢复使用内置 Key。"""
        self._config.setdefault("deepseek", {})["api_key_enc"] = ""
        self._key_var.set("")
        messagebox.showinfo(
            "提示",
            "已清空用户 Key，点击保存后切换为程序内置 Key",
            parent=self,
        )

    def _on_confirm(self) -> None:
        """加密并保存 DeepSeek 配置。"""
        try:
            values = self._read_form()
        except ValueError:
            messagebox.showwarning("校验失败", "请求超时必须是整数", parent=self)
            return
        key = values.pop("user_api_key")
        cfg = self._config.setdefault("deepseek", {})
        cfg.update(values)
        cfg["thinking_enabled"] = False
        cfg.setdefault("base_url", "https://api.deepseek.com")
        cfg.setdefault("cooldown_seconds", 60)
        cfg.setdefault("max_input_chars", 6000)
        if key:
            if self._master_key is None:
                messagebox.showwarning("无法保存", "加密主密钥不可用", parent=self)
                return
            try:
                cfg["api_key_cipher"] = "aes-256-gcm-v1"
                cfg["api_key_enc"] = encrypt_api_key(key, self._master_key)
                cfg.setdefault("key_version", "v1")
            except Exception as exc:
                messagebox.showwarning(
                    "无法保存", "API Key 加密失败：" + type(exc).__name__, parent=self
                )
                return
        if self._on_save:
            self._on_save(self._config)
        self.destroy()

    def _test_clicked(self) -> None:
        """使用固定测试内容验证连接。"""
        if not callable(self._test_connection):
            return
        try:
            self._test_connection(self._config, self._key_var.get().strip())
            messagebox.showinfo("测试成功", "DeepSeek 配置可用", parent=self)
        except Exception as exc:
            message = str(exc).strip() or type(exc).__name__
            messagebox.showwarning("测试失败", message, parent=self)

    @staticmethod
    def _check_text(label, enabled):
        """生成 DeepSeek 复选框的方框或对钩文字。"""
        return ("√ " if bool(enabled) else "□ ") + str(label)

    def _sync_enabled_check_text(self, *_args):
        """同步启用 DeepSeek 复选框标记。"""
        self._enabled_check_text.set(
            self._check_text(
                "启用 DeepSeek 优先识别",
                self._enabled_var.get(),
            )
        )

    def _sync_show_key_check_text(self, *_args):
        """同步显示 API Key 复选框标记。"""
        self._show_key_check_text.set(
            self._check_text("显示 API Key", self._show_key_var.get())
        )

    def _configure_check_style(self):
        """移除主题默认指示器，使用统一方框和对钩。"""
        style = ttk.Style(self)
        style.layout(
            "DeepSeekCheck.TCheckbutton",
            [
                (
                    "Checkbutton.padding",
                    {
                        "sticky": "w",
                        "children": [
                            ("Checkbutton.label", {"sticky": "w"}),
                        ],
                    },
                )
            ],
        )
        style.configure("DeepSeekCheck.TCheckbutton", padding=0)
        style.map(
            "DeepSeekCheck.TCheckbutton",
            background=[("active", "#F3F3F3")],
        )
