# -*- coding: utf-8 -*-
"""
多任务定时提醒程序 TimesKang（iOS 风格 UI）
功能：
  1. 主窗口：添加任务控制台（倒计时 / 定时到 HH:MM + 自定义提示词）
  2. 到点在屏幕中央弹出提醒窗口，持续震动 + 蜂鸣
  3. 桌面悬浮时钟（可选）：圆角置顶半透明，显示当前时间 + 所有任务倒计时
依赖：customtkinter（pip install customtkinter）
运行：python timer_app.py
"""

import tkinter as tk
from tkinter import messagebox
import datetime
import uuid
import winsound  # Windows 提示音
import os
import sys
import ctypes

import customtkinter as ctk

try:
    import pystray
    from pystray import MenuItem as TrayMenuItem
    from PIL import Image as PILImage
    _PYSTRAY_AVAILABLE = True
except Exception:
    _PYSTRAY_AVAILABLE = False


def resource_path(rel: str) -> str:
    """PyInstaller 打包后（sys._MEIPASS）取临时资源目录，否则取脚本所在目录"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


ICON_PATH = resource_path("favicon.ico")


def set_app_user_model_id():
    """设置 Windows AppUserModelID，确保任务栏图标与程序分组正确显示"""
    try:
        # 任意唯一字符串即可，推荐使用 "公司名.产品名.版本号" 格式
        myappid = "TimesKang.Product.v1.3.2"
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
    except Exception:
        pass


def set_window_icon(window):
    """统一给窗口设置图标（iconbitmap + iconphoto 双保险）"""
    if os.path.exists(ICON_PATH):
        try:
            window.iconbitmap(ICON_PATH)
        except Exception:
            pass
        try:
            # iconphoto 对任务栏显示更友好，使用 Tk 自带的 PhotoImage 加载
            img = tk.PhotoImage(file=ICON_PATH)
            window.iconphoto(True, img)
            # 保留引用，防止被 GC 回收
            window._icon_photo_ref = img
        except Exception:
            pass


# ---------- 开机自启（Windows 注册表） ----------
AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "TimesKang"


def _autostart_target_path() -> str:
    """开机自启时执行的命令行"""
    if getattr(sys, "frozen", False):
        # 打包后的 exe：直接运行 exe 本身
        return f'"{sys.executable}"'
    # 开发模式：用当前 Python 解释器运行脚本
    return f'"{sys.executable}" "{os.path.abspath(__file__)}"'


def is_autostart_enabled() -> bool:
    """查询开机自启是否已开启"""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             AUTOSTART_KEY, 0, winreg.KEY_READ)
        try:
            winreg.QueryValueEx(key, AUTOSTART_NAME)
            return True
        except FileNotFoundError:
            return False
        finally:
            winreg.CloseKey(key)
    except Exception:
        return False


def set_autostart(enabled: bool) -> bool:
    """开启/关闭开机自启，返回操作是否成功"""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             AUTOSTART_KEY, 0, winreg.KEY_SET_VALUE)
        if enabled:
            winreg.SetValueEx(key, AUTOSTART_NAME, 0,
                              winreg.REG_SZ, _autostart_target_path())
        else:
            try:
                winreg.DeleteValue(key, AUTOSTART_NAME)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
        return True
    except Exception:
        return False


# ---------- iOS 风格主题配置 ----------
class Theme:
    BG_DARK = "#1e1e2e"          # 主背景（深色）
    BG_CARD = "#313244"          # 卡片背景
    BG_INPUT = "#45475a"         # 输入框背景
    TEXT_PRIMARY = "#cdd6f4"     # 主文字
    TEXT_MUTED = "#9399b2"       # 次要文字
    ACCENT_BLUE = "#89b4fa"      # iOS 蓝（主按钮）
    ACCENT_GREEN = "#a6e3a1"     # 倒计时绿
    ACCENT_RED = "#f38ba8"       # 到时红 / 删除
    ACCENT_PINK = "#f5c2e7"      # 完成按钮
    FONT_TITLE = ("等线", 22, "bold")
    FONT_BODY = ("等线", 14)
    FONT_BUTTON = ("等线", 14, "bold")
    FONT_SMALL = ("等线", 11)
    FONT_BIG_MONO = ("Consolas", 32, "bold")
    FONT_MID_MONO = ("Consolas", 14, "bold")
    FONT_BIG = ("等线", 26, "bold")
    FONT_TIP = ("等线", 13)
    FONT_MSG = ("等线", 12)
    FONT_TINY_BTN = ("等线", 10)
    FONT_MONO = ("Consolas", 13, "bold")
    CORNER_RADIUS = 12
    PADDING = 16


ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


class Task:
    """单个定时任务，到点后弹出提醒窗口"""
    def __init__(self, mode: str, end_time: datetime.datetime, message: str, raw_input: str):
        self.id = uuid.uuid4().hex[:8]
        self.mode = mode          # "倒计时" | "定时"
        self.end_time = end_time  # 触发时刻
        self.message = message    # 自定义提示词
        self.raw_input = raw_input
        self.alarm_window: tk.Toplevel | None = None  # 到点弹出的提醒窗口
        self.shake_after_id = None     # 提醒窗口震动循环 id
        self.triggered = False

    def to_dict(self):
        return {
            "mode": self.mode,
            "end_time": self.end_time.isoformat(),
            "message": self.message,
            "raw_input": self.raw_input,
            "triggered": self.triggered,
        }

    @staticmethod
    def from_dict(d):
        t = Task(d["mode"],
                 datetime.datetime.fromisoformat(d["end_time"]),
                 d["message"],
                 d.get("raw_input", ""))
        t.triggered = d.get("triggered", False)
        return t


class TimerApp:
    def __init__(self, root: ctk.CTk):
        # 先设置 AppUserModelID（必须在窗口显示前调用）
        set_app_user_model_id()
        self.root = root
        self.root.title("TimesKang")
        self.root.geometry("460x380")
        self.root.resizable(False, False)
        self.root.configure(fg_color=Theme.BG_DARK)
        # 设置窗口图标（任务栏 + 标题栏，双保险）
        set_window_icon(self.root)

        self.tasks: list[Task] = []
        self.floating_clock = None
        self._floating_after_id = None
        self._tick_after_id = None  # 主循环：每秒检查所有任务是否到点
        self._main_hidden = False  # 主窗口是否已隐藏（最小化到托盘）
        self._tray_icon = None  # pystray 托盘图标实例

        # 拦截关闭按钮：弹出确认对话框（最小化 / 退出）
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_ui()
        # 从磁盘恢复上次未完成的任务
        self._load_tasks()
        # 程序启动后自动打开悬浮时钟
        self.root.after(100, self._create_floating_clock)
        # 如果有任务（未触发或已过期），启动 tick 循环
        if self.tasks:
            self.root.after(200, self._tick)

    # ---------- 系统托盘 ----------
    def _tray_load_image(self):
        """加载托盘图标（优先使用 favicon.ico，不存在则返回空图）"""
        if os.path.exists(ICON_PATH):
            try:
                return PILImage.open(ICON_PATH)
            except Exception:
                pass
        return PILImage.new("RGBA", (32, 32), (30, 30, 46, 255))

    def _tray_show(self):
        """创建并显示系统托盘图标（pystray 在独立线程运行，回调通过 after 切回主线程）"""
        if not _PYSTRAY_AVAILABLE or self._tray_icon is not None:
            return

        def on_show(icon, item):
            self.root.after(0, self._show_from_tray)

        def on_quit(icon, item):
            self.root.after(0, self._quit_all)

        def on_default(icon, item):
            # 双击托盘图标时的默认动作
            self.root.after(0, self._show_from_tray)

        image = self._tray_load_image()
        menu = pystray.Menu(
            TrayMenuItem("显示主窗口", on_show, default=True),
            TrayMenuItem("退出程序", on_quit),
        )
        self._tray_icon = pystray.Icon("TimesKang", image, "TimesKang", menu)
        # 启动托盘线程（daemon=True 随主程序退出）
        import threading
        t = threading.Thread(target=self._tray_icon.run, daemon=True)
        t.start()

    def _tray_hide(self):
        """隐藏并停止托盘图标"""
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception:
                pass
            self._tray_icon = None

    def _show_from_tray(self):
        """从托盘恢复主窗口"""
        self._main_hidden = False
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self._tray_hide()

    def _quit_all(self):
        """从托盘菜单退出：销毁主窗口（Toplevel/任务都会在 destroy 时被清理）"""
        self._tray_hide()
        try:
            self.root.destroy()
        except Exception:
            pass

    # ---------- 关闭确认对话框 ----------
    def _on_close(self):
        """点击关闭按钮时弹出确认：最小化到托盘 / 直接退出"""
        dlg = tk.Toplevel(self.root)
        dlg.title("关闭确认")
        dlg.geometry("380x220")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.configure(bg=Theme.BG_DARK)
        dlg.attributes("-topmost", True)
        set_window_icon(dlg)

        # 居中显示
        dlg.update_idletasks()
        sw = dlg.winfo_screenwidth()
        sh = dlg.winfo_screenheight()
        x = (sw - 380) // 2
        y = (sh - 220) // 2
        dlg.geometry(f"+{x}+{y}")

        # 提示文字
        tk.Label(dlg, text="关闭主窗口后，您希望：",
                 font=Theme.FONT_BODY, fg=Theme.TEXT_PRIMARY,
                 bg=Theme.BG_DARK).pack(pady=(30, 6))
        sub_text = "悬浮时钟继续显示，托盘可随时恢复" if _PYSTRAY_AVAILABLE \
            else "当前未安装托盘支持，将最小化到任务栏"
        tk.Label(dlg, text=sub_text,
                 font=Theme.FONT_SMALL, fg=Theme.TEXT_MUTED,
                 bg=Theme.BG_DARK).pack(pady=(0, 18))

        # 按钮区
        btn_frame = tk.Frame(dlg, bg=Theme.BG_DARK)
        btn_frame.pack(pady=8)

        def do_minimize():
            dlg.destroy()
            self._main_hidden = True
            if _PYSTRAY_AVAILABLE:
                # 最小化到托盘：隐藏主窗口 + 显示托盘图标
                self._tray_show()
                self.root.withdraw()
            else:
                # 兜底：pystray 不可用时走任务栏最小化
                self.root.iconify()

        def do_quit():
            dlg.destroy()
            self._quit_all()

        btn1_text = "最小化到托盘" if _PYSTRAY_AVAILABLE else "最小化到任务栏"
        ctk.CTkButton(btn_frame, text=btn1_text,
                      width=150, height=40,
                      font=Theme.FONT_BUTTON,
                      fg_color=Theme.ACCENT_BLUE,
                      hover_color="#74a0f0",
                      corner_radius=10,
                      command=do_minimize).pack(side="left", padx=8)
        ctk.CTkButton(btn_frame, text="直接退出",
                      width=150, height=40,
                      font=Theme.FONT_BUTTON,
                      fg_color=Theme.ACCENT_RED,
                      hover_color="#e5718f",
                      corner_radius=10,
                      command=do_quit).pack(side="left", padx=8)

    # ---------- 主窗口 UI（iOS 风格） ----------
    def _build_ui(self):
        # 标题
        title = ctk.CTkLabel(self.root, text="TimesKang",
                             font=Theme.FONT_TITLE,
                             text_color=Theme.TEXT_PRIMARY)
        title.pack(pady=(20, 12))

        # 主卡片容器
        card = ctk.CTkFrame(self.root,
                            fg_color=Theme.BG_CARD,
                            corner_radius=Theme.CORNER_RADIUS)
        card.pack(fill="x", padx=Theme.PADDING, pady=(0, Theme.PADDING))

        # 模式选择（iOS 分段控件风格）
        self.mode_var = ctk.StringVar(value="倒计时")
        seg = ctk.CTkSegmentedButton(card,
                                     values=["倒计时", "定时"],
                                     variable=self.mode_var,
                                     command=self._switch_mode,
                                     font=Theme.FONT_BODY,
                                     height=36,
                                     corner_radius=10,
                                     selected_color=Theme.ACCENT_BLUE,
                                     selected_hover_color="#74a0f0",
                                     unselected_color=Theme.BG_INPUT,
                                     unselected_hover_color="#51526a")
        seg.pack(fill="x", padx=14, pady=(14, 10))

        # 倒计时输入区（小时 + 分钟 + 秒，留空默认为 0）
        self.countdown_frame = ctk.CTkFrame(card, fg_color="transparent")
        ctk.CTkLabel(self.countdown_frame, text="倒计时",
                     font=Theme.FONT_BODY,
                     text_color=Theme.TEXT_MUTED).pack(side="left")
        self.cd_hour_entry = ctk.CTkEntry(self.countdown_frame,
                                          width=70, height=36,
                                          font=Theme.FONT_BODY,
                                          fg_color=Theme.BG_INPUT,
                                          text_color=Theme.TEXT_PRIMARY,
                                          border_width=0,
                                          corner_radius=8,
                                          placeholder_text="0")
        self.cd_hour_entry.pack(side="left", padx=(10, 4))
        ctk.CTkLabel(self.countdown_frame, text="时",
                     font=Theme.FONT_BODY,
                     text_color=Theme.TEXT_MUTED).pack(side="left")
        self.cd_minute_entry = ctk.CTkEntry(self.countdown_frame,
                                             width=70, height=36,
                                             font=Theme.FONT_BODY,
                                             fg_color=Theme.BG_INPUT,
                                             text_color=Theme.TEXT_PRIMARY,
                                             border_width=0,
                                             corner_radius=8,
                                             placeholder_text="0")
        self.cd_minute_entry.pack(side="left", padx=(8, 4))
        ctk.CTkLabel(self.countdown_frame, text="分",
                     font=Theme.FONT_BODY,
                     text_color=Theme.TEXT_MUTED).pack(side="left")
        self.cd_second_entry = ctk.CTkEntry(self.countdown_frame,
                                             width=70, height=36,
                                             font=Theme.FONT_BODY,
                                             fg_color=Theme.BG_INPUT,
                                             text_color=Theme.TEXT_PRIMARY,
                                             border_width=0,
                                             corner_radius=8,
                                             placeholder_text="0")
        self.cd_second_entry.pack(side="left", padx=(8, 4))
        ctk.CTkLabel(self.countdown_frame, text="秒",
                     font=Theme.FONT_BODY,
                     text_color=Theme.TEXT_MUTED).pack(side="left")

        # 定时输入区（小时 + 分钟，24 小时制）
        self.clock_frame = ctk.CTkFrame(card, fg_color="transparent")
        ctk.CTkLabel(self.clock_frame, text="目标时刻",
                     font=Theme.FONT_BODY,
                     text_color=Theme.TEXT_MUTED).pack(side="left")
        self.hour_entry = ctk.CTkEntry(self.clock_frame,
                                       width=70, height=36,
                                       font=Theme.FONT_BODY,
                                       fg_color=Theme.BG_INPUT,
                                       text_color=Theme.TEXT_PRIMARY,
                                       border_width=0,
                                       corner_radius=8,
                                       placeholder_text="0")
        self.hour_entry.pack(side="left", padx=(10, 4))
        ctk.CTkLabel(self.clock_frame, text="时",
                     font=Theme.FONT_BODY,
                     text_color=Theme.TEXT_MUTED).pack(side="left")
        self.minute_entry = ctk.CTkEntry(self.clock_frame,
                                         width=70, height=36,
                                         font=Theme.FONT_BODY,
                                         fg_color=Theme.BG_INPUT,
                                         text_color=Theme.TEXT_PRIMARY,
                                         border_width=0,
                                         corner_radius=8,
                                         placeholder_text="0")
        self.minute_entry.pack(side="left", padx=(8, 4))
        ctk.CTkLabel(self.clock_frame, text="分",
                     font=Theme.FONT_BODY,
                     text_color=Theme.TEXT_MUTED).pack(side="left")

        # 24 小时制提示
        ctk.CTkLabel(self.clock_frame, text="24h",
                     font=Theme.FONT_SMALL,
                     text_color=Theme.TEXT_MUTED).pack(side="left", padx=10)

        # 提示词输入
        msg_row = ctk.CTkFrame(card, fg_color="transparent")
        msg_row.pack(fill="x", padx=14, pady=(12, 10))
        ctk.CTkLabel(msg_row, text="提醒内容",
                     font=Theme.FONT_BODY,
                     text_color=Theme.TEXT_MUTED).pack(side="left")
        self.message_entry = ctk.CTkEntry(msg_row,
                                          width=240, height=36,
                                          font=Theme.FONT_BODY,
                                          fg_color=Theme.BG_INPUT,
                                          text_color=Theme.TEXT_PRIMARY,
                                          border_width=0,
                                          corner_radius=8)
        self.message_entry.insert(0, "该休息一下啦！")
        self.message_entry.pack(side="left", padx=10)

        # 操作按钮
        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=14, pady=(4, 14))
        ctk.CTkButton(btn_row, text="添加任务",
                      width=130, height=40,
                      font=Theme.FONT_BUTTON,
                      fg_color=Theme.ACCENT_BLUE,
                      hover_color="#74a0f0",
                      corner_radius=10,
                      command=self._add_task).pack(side="left")
        ctk.CTkButton(btn_row, text="悬浮时钟",
                      width=130, height=40,
                      font=Theme.FONT_BUTTON,
                      fg_color=Theme.BG_INPUT,
                      hover_color="#51526a",
                      text_color=Theme.TEXT_PRIMARY,
                      corner_radius=10,
                      command=self._toggle_floating_clock).pack(side="left", padx=10)

        # 底部配置区（左下角）：开机自启开关
        config_row = ctk.CTkFrame(self.root, fg_color="transparent")
        config_row.pack(fill="x", padx=Theme.PADDING, pady=(0, 8))
        config_left = ctk.CTkFrame(config_row, fg_color="transparent")
        config_left.pack(side="left")

        ctk.CTkLabel(config_left, text="开机自启",
                     font=Theme.FONT_SMALL,
                     text_color=Theme.TEXT_MUTED).pack(side="left", padx=(2, 8))
        # 用 IntVar 驱动开关状态，启动时根据注册表状态初始化
        self._autostart_var = tk.IntVar(value=1 if is_autostart_enabled() else 0)
        self._autostart_user_ready = False  # 初始化中，回调不做操作
        self.autostart_switch = ctk.CTkSwitch(
            config_left,
            text="",
            variable=self._autostart_var,
            width=46, height=26,
            progress_color=Theme.ACCENT_GREEN,
            fg_color=Theme.BG_INPUT,
            button_color="#ffffff",
            button_hover_color="#e0e0e0",
            corner_radius=13,
            command=self._on_autostart_toggle)
        self.autostart_switch.pack(side="left")
        # 延迟一帧后标记初始化完成，确保 IntVar 设置不会触发写入
        self.root.after(100, lambda: setattr(self, "_autostart_user_ready", True))

        # 为时间输入框建立「widget → 最大值」映射，用于滚轮调整
        # 倒计时：时/分/秒 最大 999；定时：小时最大 24，分钟最大 60
        # 注意：CTkEntry 内部有 _entry 子组件，点击后焦点在 _entry 上，
        # 因此把 CTkEntry 与其内部 _entry 同时加入映射
        self._wheel_entries = {}
        for entry, max_val in (
            (self.cd_hour_entry, 999),
            (self.cd_minute_entry, 999),
            (self.cd_second_entry, 999),
            (self.hour_entry, 24),
            (self.minute_entry, 60),
        ):
            self._wheel_entries[entry] = max_val
            inner = getattr(entry, "_entry", None)
            if inner is not None:
                self._wheel_entries[inner] = max_val
        # 全局绑定滚轮事件，仅在输入框获得焦点时生效
        self.root.bind_all("<MouseWheel>", self._on_entry_wheel)

        self._switch_mode()

    def _on_entry_wheel(self, event):
        """鼠标滚轮调整输入框数值：仅当输入框被选中时生效
        向前滚动 +1，向后滚动 -1，最小 0，最大为该输入框配置的上限"""
        focused = self.root.focus_get()
        # 当前焦点不是已注册的时间输入框（含内部 _entry）→ 不处理
        if focused not in self._wheel_entries:
            return
        max_val = self._wheel_entries[focused]
        # 统一用外层 CTkEntry 操作文本（焦点可能在内部 _entry 上）
        entry = focused
        try:
            cur = entry.get().strip()
            cur_val = int(cur) if cur else 0
        except ValueError:
            cur_val = 0
        # event.delta > 0 表示滚轮向前（向上）滚动 → 增大
        delta = 1 if event.delta > 0 else -1
        new_val = cur_val + delta
        if new_val < 0:
            new_val = 0
        if new_val > max_val:
            new_val = max_val
        # 删除旧内容并写入新值
        entry.delete(0, "end")
        entry.insert(0, str(new_val))
        # 光标移到末尾
        try:
            entry.icursor("end")
        except Exception:
            pass
        return "break"

    def _switch_mode(self, value: str = ""):
        # CTkSegmentedButton 回调会传入选中值（"倒计时"/"定时"）
        self.clock_frame.pack_forget()
        self.countdown_frame.pack_forget()
        if self.mode_var.get() == "倒计时":
            self.countdown_frame.pack(fill="x", pady=(0, 4))
        else:
            self.clock_frame.pack(fill="x", pady=(0, 4))

    # ---------- 开机自启 ----------
    def _on_autostart_toggle(self):
        """开关切换时写入/删除注册表项"""
        # 初始化阶段不做操作
        if not getattr(self, "_autostart_user_ready", False):
            return
        enabled = bool(self._autostart_var.get())
        ok = set_autostart(enabled)
        if not ok:
            # 操作失败：回滚开关状态并提示
            if enabled:
                self._autostart_var.set(0)
            else:
                self._autostart_var.set(1)
            messagebox.showerror("操作失败", "修改开机自启设置失败，请检查权限。")
            return
        if enabled:
            messagebox.showinfo("已开启", "已设置开机自启动，下次开机会自动运行。")
        else:
            messagebox.showinfo("已关闭", "已取消开机自启动。")

    # ---------- 任务管理 ----------
    # ---------- 任务持久化 ----------
    def _get_task_file(self):
        appdata = os.environ.get("APPDATA", os.path.expanduser("~"))
        d = os.path.join(appdata, "TimesKang")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "tasks.json")

    def _save_tasks(self):
        try:
            import json
            with open(self._get_task_file(), "w", encoding="utf-8") as f:
                json.dump([t.to_dict() for t in self.tasks], f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _load_tasks(self):
        try:
            import json
            path = self._get_task_file()
            if not os.path.exists(path):
                return
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            now = datetime.datetime.now()
            for d in data:
                t = Task.from_dict(d)
                # 如果已过期但之前未触发，标记为已过期（triggered=True）
                if not t.triggered and now >= t.end_time:
                    t.triggered = True
                self.tasks.append(t)
        except Exception:
            pass

    def _add_task(self):
        mode = self.mode_var.get()
        now = datetime.datetime.now()
        raw_input = ""
        if mode == "倒计时":
            # 小时 + 分钟 + 秒三个输入框，留空默认为 0
            hour_str = self.cd_hour_entry.get().strip()
            minute_str = self.cd_minute_entry.get().strip()
            second_str = self.cd_second_entry.get().strip()
            try:
                hour = int(hour_str) if hour_str else 0
                minute = int(minute_str) if minute_str else 0
                second = int(second_str) if second_str else 0
                if hour < 0 or minute < 0 or minute >= 60 or second < 0 or second >= 60:
                    raise ValueError
            except ValueError:
                messagebox.showerror("输入错误", "请输入合法值：分钟 0-59，秒 0-59，小时 ≥0")
                return
            if hour == 0 and minute == 0 and second == 0:
                messagebox.showerror("输入错误", "倒计时时长不能为 0")
                return
            end_time = now + datetime.timedelta(hours=hour, minutes=minute, seconds=second)
            raw_input = f"{hour}h{minute}m{second}s"
        else:
            # 定时模式：从小时、分钟两个输入框取值（24 小时制）
            hour_str = self.hour_entry.get().strip()
            minute_str = self.minute_entry.get().strip()
            try:
                hour = int(hour_str)
                minute = int(minute_str)
                if not (0 <= hour <= 23) or not (0 <= minute <= 59):
                    raise ValueError
            except ValueError:
                messagebox.showerror("输入错误", "请输入合法时间：小时 0-23，分钟 0-59")
                return
            t = datetime.time(hour=hour, minute=minute)
            end_time = datetime.datetime.combine(now.date(), t)
            if end_time <= now:
                end_time += datetime.timedelta(days=1)
            raw_input = f"{hour:02d}:{minute:02d}"

        message = self.message_entry.get().strip() or "时间到！"
        task = Task(mode, end_time, message, raw_input)
        self.tasks.append(task)
        self._save_tasks()
        # 不立刻弹窗；启动主 tick 循环，到点后在屏幕中央弹出提醒
        if self._tick_after_id is None:
            self._tick()

    def _tick(self):
        """每秒检查所有任务，到点的在屏幕中央弹出提醒窗口"""
        now = datetime.datetime.now()
        for t in self.tasks:
            if not t.triggered and now >= t.end_time:
                t.triggered = True
                self._show_alarm(t)
        # 只要还有未触发或弹窗未关的任务，继续循环
        has_pending = any(not t.triggered for t in self.tasks) or \
                      any(t.alarm_window is not None for t in self.tasks)
        if has_pending:
            self._tick_after_id = self.root.after(1000, self._tick)
        else:
            self._tick_after_id = None

    def _show_alarm(self, task: Task):
        """到点后弹出居中的透明无边框提醒窗（仅显示提示词 + 震动 + 蜂鸣）"""
        TRANSPARENT = "magenta"
        top = tk.Toplevel(self.root)
        top.title("时间到！")
        # 解除与父窗口的 transient 关系，避免跟随其他窗口移动
        top.transient(None)
        # 先设置图标（在 overrideredirect 之前，某些系统下需先设置）
        set_window_icon(top)
        top.overrideredirect(True)  # 无标题栏无边框
        top.attributes("-topmost", True)
        top.attributes("-toolwindow", True)  # 不在任务栏显示
        top.configure(bg=TRANSPARENT)
        try:
            top.attributes("-transparentcolor", TRANSPARENT)  # magenta 区域挖空
        except Exception:
            pass
        task.alarm_window = top

        # 卡片样式参数
        card_w = 400
        card_h = 180

        # 圆角卡片背景（magenta 方角会被 transparentcolor 挖空，实现真透明圆角）
        canvas = tk.Canvas(top, width=card_w, height=card_h,
                           bg=TRANSPARENT, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)

        # 半透明深色卡片：用纯色 + 整窗 alpha 实现"半透明玻璃感"
        # 这里用稍深一点的深色作为卡片底，配合 -alpha 形成毛玻璃效果
        CARD_BG = "#1e1e2e"
        radius = 20
        self._draw_round_rect(canvas, 0, 0, card_w, card_h, radius,
                              fill=CARD_BG, outline=CARD_BG)

        # 内容容器放在 Canvas 上
        content = tk.Frame(canvas, bg=CARD_BG)
        canvas.create_window(card_w // 2, card_h // 2, window=content,
                             anchor="center", width=card_w - 40)

        # 仅显示提示词，大字居中
        msg = task.message if task.message else "时间到！"
        tk.Label(content, text=msg,
                 font=Theme.FONT_BIG,
                 fg="#f5e0dc", bg=CARD_BG,
                 wraplength=card_w - 60, justify="center",
                 pady=30).pack(fill="both", expand=True)

        # 整窗半透明（玻璃感）
        top.attributes("-alpha", 0.92)

        # 居中显示到屏幕中央（使用绝对屏幕坐标，不依赖父窗口位置）
        sw = top.winfo_screenwidth()
        sh = top.winfo_screenheight()
        x = (sw - card_w) // 2
        y = (sh - card_h) // 2
        top.geometry(f"{card_w}x{card_h}+{x}+{y}")
        top.update_idletasks()

        # 到点响一声长蜂鸣
        try:
            winsound.Beep(frequency=1000, duration=600)
        except Exception:
            pass

        # 持续震动（幅度小，可拖动后围绕新位置继续）
        shake_steps = [0, 3, 0, -3, 0, -2, 0, 2]
        step_idx = {"i": 0}
        round_base_x = [top.winfo_x()]
        round_base_y = [top.winfo_y()]

        def shake_loop():
            if top.winfo_exists() is False:
                return
            if step_idx["i"] % len(shake_steps) == 0:
                round_base_x[0] = top.winfo_x()
                round_base_y[0] = top.winfo_y()
            offset = shake_steps[step_idx["i"] % len(shake_steps)]
            top.geometry(f"+{round_base_x[0] + offset}+{round_base_y[0]}")
            step_idx["i"] += 1
            if step_idx["i"] % len(shake_steps) == 0:
                try:
                    winsound.Beep(frequency=1000, duration=200)
                except Exception:
                    pass
            task.shake_after_id = top.after(60, shake_loop)

        def close_alarm():
            # 点击提醒窗口关闭：仅停止震动+蜂鸣并销毁提醒窗
            # 任务不从列表删除，保留在悬浮时钟中显示"已到时"
            # 由用户在悬浮时钟点击"完成"按钮才会真正移除
            if task.shake_after_id is not None:
                try:
                    top.after_cancel(task.shake_after_id)
                except Exception:
                    pass
                task.shake_after_id = None
            try:
                top.destroy()
            except Exception:
                pass
            task.alarm_window = None

        # 点击任意位置关闭
        def bind_close(w):
            w.bind("<Button-1>", lambda e: close_alarm())
            for c in w.winfo_children():
                bind_close(c)
        bind_close(top)

        top.after(100, shake_loop)

    def _on_task_window_closed(self, task: Task):
        # 兼容旧调用，现无独立小窗口，保留为空
        pass

    def _remove_task(self, task: Task):
        """统一删除任务：关闭对应提醒窗口（若有） + 从列表移除（悬浮窗按钮调用）"""
        if task not in self.tasks:
            return
        # 关闭可能已弹出的提醒窗口
        if task.alarm_window is not None:
            try:
                if task.shake_after_id is not None:
                    try:
                        task.alarm_window.after_cancel(task.shake_after_id)
                    except Exception:
                        pass
                    task.shake_after_id = None
                task.alarm_window.destroy()
            except Exception:
                pass
            task.alarm_window = None
        self.tasks.remove(task)
        self._save_tasks()

    # ---------- 悬浮时钟 ----------
    def _toggle_floating_clock(self):
        if self.floating_clock is not None and self.floating_clock.winfo_exists():
            self.floating_clock.destroy()
            self.floating_clock = None
        else:
            self._create_floating_clock()

    def _draw_round_rect(self, canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int,
                         r: int, **kwargs) -> int:
        """在 Canvas 上画一个圆角矩形，返回 item id"""
        points = [
            x1 + r, y1,
            x2 - r, y1,
            x2, y1,
            x2, y1 + r,
            x2, y2 - r,
            x2, y2,
            x2 - r, y2,
            x1 + r, y2,
            x1, y2,
            x1, y2 - r,
            x1, y1 + r,
            x1, y1,
        ]
        return canvas.create_polygon(points, smooth=True, **kwargs)

    def _create_floating_clock(self):
        # 透明色 key：用 magenta 作为"挖空"颜色，Canvas 方角会被透明掉
        TRANSPARENT = "magenta"
        BG = Theme.BG_DARK
        FC_WIDTH = 340
        RADIUS = 18

        fc = tk.Toplevel(self.root)
        fc.title("悬浮时钟")
        # 先设置图标（在 overrideredirect 之前）
        set_window_icon(fc)
        fc.overrideredirect(True)
        fc.attributes("-topmost", True)
        fc.attributes("-alpha", 0.92)
        fc.attributes("-toolwindow", True)  # 不在任务栏显示
        try:
            fc.attributes("-transparentcolor", TRANSPARENT)
        except Exception:
            pass
        fc.configure(bg=TRANSPARENT)

        # 屏幕顶部居中
        screen_w = fc.winfo_screenwidth()
        init_x = (screen_w - FC_WIDTH) // 2
        init_y = 10
        fc.geometry(f"{FC_WIDTH}x150+{init_x}+{init_y}")

        canvas = tk.Canvas(fc, width=FC_WIDTH, height=150,
                           bg=TRANSPARENT, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)

        self._fc_bg_id = self._draw_round_rect(canvas, 0, 0, FC_WIDTH, 150,
                                               RADIUS, fill=BG, outline=BG)

        content = tk.Frame(canvas, bg=BG)
        self._fc_content_id = canvas.create_window(
            FC_WIDTH // 2, 0, window=content, anchor="n", width=FC_WIDTH - 24)

        # 时间行（大字，暖白色）
        time_lbl = tk.Label(content, text="--:--:--",
                            font=Theme.FONT_BIG_MONO,
                            fg="#f5e0dc", bg=BG)
        time_lbl.pack(pady=(12, 6))

        # 分隔线
        sep = tk.Frame(content, height=1, bg=Theme.BG_INPUT)
        sep.pack(fill="x", padx=12)

        # 任务容器
        tasks_frame = tk.Frame(content, bg=BG)
        tasks_frame.pack(fill="x", pady=(8, 12))

        self.floating_clock = fc
        self._fc_canvas = canvas
        self._fc_content = content
        self._fc_time_lbl = time_lbl
        self._fc_tasks_frame = tasks_frame
        self._fc_width = FC_WIDTH
        self._fc_radius = RADIUS
        self._fc_bg = BG
        self._fc_task_rows: list[tk.Frame] = []
        self._fc_last_sig = None  # 任务列表签名，用于判断是否需要重建行
        self._fc_time_labels = {}  # {id(task): time_label} 倒计时文字标签引用
        self._floating_after_id = None

        # 拖动绑定
        drag = {"x": 0, "y": 0}
        def start_drag(e):
            drag["x"], drag["y"] = e.x_root - fc.winfo_x(), e.y_root - fc.winfo_y()
        def do_drag(e):
            fc.geometry(f"+{e.x_root - drag['x']}+{e.y_root - drag['y']}")
        def restore_main(e):
            # 双击/右键只在主窗口隐藏（托盘）时恢复主窗口
            # 任何情况都不能通过双击/右键关闭悬浮时钟
            if self._main_hidden:
                self._show_from_tray()

        def bind_all(widget):
            if not isinstance(widget, tk.Button):
                widget.bind("<Button-1>", start_drag)
                widget.bind("<B1-Motion>", do_drag)
                widget.bind("<Double-Button-1>", restore_main)
                widget.bind("<Button-3>", restore_main)
            for child in widget.winfo_children():
                bind_all(child)

        bind_all(canvas)
        bind_all(content)

        self._floating_clock_loop()

    def _setup_msg_scroll(self, frame, label, full_text):
        """检测消息是否超出 frame 宽度，若超出则鼠标悬停时滚动"""
        def check():
            if not label.winfo_exists():
                return
            frame.update_idletasks()
            label.update_idletasks()
            fw = frame.winfo_width()
            lw = label.winfo_reqwidth()
            if lw <= fw:
                return  # 不超出，不需要滚动
            # 需要滚动：只在鼠标悬停时启动
            padded = full_text + "    "
            n = len(padded)
            char_w = lw / max(len(full_text), 1)
            max_chars = max(1, int(fw / char_w))
            state = {"offset": 0, "hovering": False, "after_id": None}

            def scroll():
                if not label.winfo_exists():
                    return
                if not state["hovering"]:
                    state["after_id"] = None
                    return
                end = state["offset"] + max_chars
                if end <= n:
                    display = padded[state["offset"]:end]
                else:
                    display = padded[state["offset"]:] + padded[:end - n]
                label.config(text=display)
                state["offset"] = (state["offset"] + 1) % n
                state["after_id"] = label.after(120, scroll)

            def on_enter(e):
                if not state["hovering"]:
                    state["hovering"] = True
                    if state["after_id"] is None:
                        scroll()

            def on_leave(e):
                state["hovering"] = False
                # 鼠标离开时恢复完整文本
                if label.winfo_exists():
                    label.config(text=full_text)

            label.bind("<Enter>", on_enter)
            label.bind("<Leave>", on_leave)
            # 默认显示完整文本（截断显示）
        label.after(100, check)

    def _floating_clock_loop(self):
        if self.floating_clock is None or not self.floating_clock.winfo_exists():
            self._floating_after_id = None
            return

        now = datetime.datetime.now()
        self._fc_time_lbl.config(text=now.strftime("%H:%M:%S"))

        upcoming = sorted([t for t in self.tasks if not t.triggered],
                          key=lambda t: t.end_time)
        overdue = [t for t in self.tasks if t.triggered]

        # 计算任务列表签名：只有任务增删或状态切换时才重建行，避免闪烁
        sig = tuple((id(t), t.triggered, t.message) for t in upcoming) + \
              tuple((id(t), t.triggered, t.message) for t in overdue)

        if sig != self._fc_last_sig:
            # —— 重建任务行 ——
            for row in self._fc_task_rows:
                try:
                    row.destroy()
                except Exception:
                    pass
            self._fc_task_rows.clear()
            self._fc_time_labels.clear()

            if not upcoming and not overdue:
                lbl = tk.Label(self._fc_tasks_frame, text="无待办任务",
                               font=Theme.FONT_TIP, fg=Theme.TEXT_MUTED,
                               bg=self._fc_bg, pady=6)
                lbl.pack(fill="x")
                self._fc_task_rows.append(lbl)
            else:
                # 未到期任务
                for t in upcoming:
                    secs = max(0, int((t.end_time - now).total_seconds()))
                    h, r = divmod(secs, 3600)
                    m, s = divmod(r, 60)
                    row = tk.Frame(self._fc_tasks_frame, bg=self._fc_bg)
                    row.pack(fill="x", pady=2)
                    # 完成按钮先固定到右侧
                    tk.Button(row, text="完成", width=4, font=Theme.FONT_TINY_BTN,
                              fg=Theme.ACCENT_PINK, bg=self._fc_bg, bd=0, activebackground=Theme.BG_CARD,
                              command=lambda task=t: self._remove_task(task)).pack(side="right", padx=(0, 10))
                    # 时间标签
                    t_lbl = tk.Label(row, text=f"{h:02d}:{m:02d}:{s:02d}",
                             font=Theme.FONT_MID_MONO,
                             fg=Theme.ACCENT_GREEN, bg=self._fc_bg)
                    t_lbl.pack(side="left", padx=(10, 10))
                    self._fc_time_labels[id(t)] = t_lbl
                    # 消息（固定宽度 frame，超出则滚动）
                    msg_frame = tk.Frame(row, bg=self._fc_bg, width=150, height=24)
                    msg_frame.pack(side="left", fill="x", expand=True)
                    msg_frame.pack_propagate(False)
                    msg_lbl = tk.Label(msg_frame, text=t.message,
                                       font=Theme.FONT_MSG,
                                       fg=Theme.TEXT_PRIMARY, bg=self._fc_bg,
                                       anchor="w")
                    msg_lbl.pack(fill="both", expand=True)
                    self._setup_msg_scroll(msg_frame, msg_lbl, t.message)
                    self._fc_task_rows.append(row)
                # 已过期任务
                for t in overdue:
                    row = tk.Frame(self._fc_tasks_frame, bg=self._fc_bg)
                    row.pack(fill="x", pady=2)
                    # 完成按钮先固定到右侧
                    tk.Button(row, text="完成", width=4, font=Theme.FONT_TINY_BTN,
                              fg=Theme.ACCENT_PINK, bg=self._fc_bg, bd=0, activebackground=Theme.BG_CARD,
                              command=lambda task=t: self._remove_task(task)).pack(side="right", padx=(0, 10))
                    # "已过期"标签紧贴按钮左侧
                    tk.Label(row, text="（已过期）",
                             font=Theme.FONT_SMALL,
                             fg=Theme.ACCENT_RED, bg=self._fc_bg).pack(side="right", padx=(2, 4))
                    # 左侧显示到期具体时间
                    tk.Label(row, text=t.end_time.strftime("%H:%M:%S"),
                             font=Theme.FONT_MID_MONO,
                             fg=Theme.ACCENT_RED, bg=self._fc_bg).pack(side="left", padx=(10, 10))
                    # 消息（固定宽度 frame，超出则滚动）
                    msg_frame = tk.Frame(row, bg=self._fc_bg, width=90, height=24)
                    msg_frame.pack(side="left", fill="x", expand=True)
                    msg_frame.pack_propagate(False)
                    msg_lbl = tk.Label(msg_frame, text=t.message,
                                       font=Theme.FONT_MSG,
                                       fg=Theme.TEXT_MUTED, bg=self._fc_bg,
                                       anchor="w")
                    msg_lbl.pack(fill="both", expand=True)
                    self._setup_msg_scroll(msg_frame, msg_lbl, t.message)
                    self._fc_task_rows.append(row)

            self._fc_last_sig = sig

            # 高度仅在重建后调整
            self._fc_content.update_idletasks()
            content_h = self._fc_content.winfo_reqheight()
            new_height = content_h + 14
            canvas = self._fc_canvas
            if canvas.winfo_height() != new_height or canvas.winfo_width() != self._fc_width:
                fc = self.floating_clock
                x, y = fc.winfo_x(), fc.winfo_y()
                fc.geometry(f"{self._fc_width}x{new_height}+{x}+{y}")
                canvas.config(width=self._fc_width, height=new_height)
                canvas.delete(self._fc_bg_id)
                self._fc_bg_id = self._draw_round_rect(
                    canvas, 0, 0, self._fc_width, new_height,
                    self._fc_radius, fill=self._fc_bg, outline=self._fc_bg)
                canvas.coords(self._fc_content_id, self._fc_width // 2, 0)
        else:
            # —— 仅刷新倒计时文字，不重建控件 ——
            for t in upcoming:
                lbl = self._fc_time_labels.get(id(t))
                if lbl and lbl.winfo_exists():
                    secs = max(0, int((t.end_time - now).total_seconds()))
                    h, r = divmod(secs, 3600)
                    m, s = divmod(r, 60)
                    lbl.config(text=f"{h:02d}:{m:02d}:{s:02d}")

        self._floating_after_id = self.floating_clock.after(500, self._floating_clock_loop)


if __name__ == "__main__":
    # ---- 单实例检测：用命名互斥锁防止重复运行 ----
    import ctypes
    from ctypes import wintypes
    Mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Global\\TimesKang_SingleInstance")
    # ERROR_ALREADY_EXISTS = 183
    if ctypes.windll.kernel32.GetLastError() == 183:
        # 已有实例运行：找到窗口并置顶
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "TimesKang")
        if hwnd:
            # 如果窗口最小化到托盘（隐藏），先恢复
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
        sys.exit(0)

    root = ctk.CTk()
    app = TimerApp(root)
    root.mainloop()
