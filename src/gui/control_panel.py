"""
异环自动钓鱼助手 主控制面板 - 全新分栏现代深色重构版
布局：左右双栏
左栏：软件介绍、操作教程、ROI预览、辅助快捷功能
右栏：运行控制、状态仪表盘、实时数据统计、日志导出工具
支持发光状态灯、大渐变启停按钮、数据仪表盘卡片、模块化分区
对外API完全保留，上层调用无需修改
"""
import queue
import threading
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Dict, Optional

# ===================== 全局统一现代深色主题系统 =====================
UI_THEME = {
    # 基础背景
    "bg_root": "#12121A",
    "bg_card": "#1E1E2F",
    "bg_card_hover": "#26263C",
    "bg_subcard": "#28283F",
    # 文字层级
    "text_h1": "#FFFFFF",
    "text_h2": "#E4E4F0",
    "text_body": "#B8B8D8",
    "text_hint": "#7C7CA8",
    "text_warn": "#FFC857",
    "text_err": "#FF5C5C",
    "text_success": "#36D399",
    # 边框分割线
    "border_light": "#38385A",
    "border_dim": "#2A2A42",
    # 主按钮（启停）
    "btn_run_bg": "#059669",
    "btn_run_hover": "#10B981",
    "btn_stop_bg": "#DC2626",
    "btn_stop_hover": "#EF4444",
    # 工具按钮
    "btn_tool_bg": "#31314E",
    "btn_tool_hover": "#3F3F62",
    # 状态灯发光色
    "led_idle": "#636391",
    "led_running": "#36D399",
    "led_error": "#FF5C5C",
}

INFO_FULL_TEXT = """异环 自动钓鱼 Bot
版本：自动化图像识别挂机工具

操作完整流程：
1. 点击【ROI/模板配置】框选游戏钓鱼交互按钮
2. 返回主界面，点击右侧绿色启动按钮 / 快捷键 ` 开始挂机
3. 挂机自动流程：F抛竿 → 等待鱼漂变色 → F收杆 → L打开背包 → 等待冷却 → ESC关闭界面

快捷键说明：
` 一键启动 / 停止 Bot
"""


class ControlPanel(ttk.Frame):
    """全新双栏布局主控制面板，全部UI组件重构，业务逻辑兼容旧调用"""
    def __init__(self, parent: tk.Widget, shared_state: Dict[str, Any],
                 state_lock: threading.Lock, cmd_queue: queue.Queue,
                 on_quit: Callable[[], None],
                 worker_start_fn: Optional[Callable[[], None]] = None,
                 open_log_fn: Optional[Callable[[], None]] = None,
                 export_log_fn: Optional[Callable[[], None]] = None,
                 open_config_fn: Optional[Callable[[], None]] = None,
                 toggle_overlay_fn: Optional[Callable[[], None]] = None) -> None:
        # 全局窗口底色统一
        parent.tk_setPalette(background=UI_THEME["bg_root"], foreground=UI_THEME["text_body"])
        super().__init__(parent, padding=18, style="Root.TFrame")
        self._init_ttk_style()

        # 外部传入资源
        self._shared_state = shared_state
        self._state_lock = state_lock
        self._cmd_queue = cmd_queue
        self._on_quit = on_quit
        self._worker_start_fn = worker_start_fn
        self._open_log_fn = open_log_fn
        self._export_log_fn = export_log_fn
        self._open_config_fn = open_config_fn
        self._toggle_overlay_fn = toggle_overlay_fn

        # 内部状态
        self._bot_active = False
        self._led_blink_timer: Optional[str] = None
        self._runtime_sec = 0
        self._runtime_var = tk.StringVar(value="运行时长：00:00:00")
        self._tutorial_popup: Optional[tk.Toplevel] = None

        # 构建左右分栏布局
        self._build_two_column_layout()
        self._bind_global_shortcut(parent)

    def _init_ttk_style(self):
        """初始化全部ttk组件深色样式"""
        style = ttk.Style(self)
        style.theme_use("clam")

        # 基础容器
        style.configure("Root.TFrame", background=UI_THEME["bg_root"])
        style.configure("Card.TFrame", background=UI_THEME["bg_card"])
        style.configure("SubCard.TFrame", background=UI_THEME["bg_subcard"])

        # 文字标签分级样式
        style.configure("H1.TLabel", background=UI_THEME["bg_card"],
                        foreground=UI_THEME["text_h1"], font=("Microsoft YaHei UI", 13, "bold"))
        style.configure("H2.TLabel", background=UI_THEME["bg_card"],
                        foreground=UI_THEME["text_h2"], font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("Body.TLabel", background=UI_THEME["bg_card"],
                        foreground=UI_THEME["text_body"], font=("Microsoft YaHei UI", 9))
        style.configure("Hint.TLabel", background=UI_THEME["bg_card"],
                        foreground=UI_THEME["text_hint"], font=("Microsoft YaHei UI", 8))
        style.configure("MonoData.TLabel", background=UI_THEME["bg_subcard"],
                        foreground=UI_THEME["text_h1"], font=("Consolas", 12, "bold"))
        style.configure("MonoSmall.TLabel", background=UI_THEME["bg_card"],
                        foreground=UI_THEME["text_body"], font=("Consolas", 9))

        # 分割线
        style.configure("Sep.TSeparator", background=UI_THEME["border_light"])

        # 工具按钮统一样式
        style.configure("Tool.TButton", padding=8, font=("Microsoft YaHei UI", 9),
                        background=UI_THEME["btn_tool_bg"], foreground=UI_THEME["text_h2"])
        style.map("Tool.TButton",
                  background=[("active", UI_THEME["btn_tool_hover"])],
                  foreground=[("active", "#FFFFFF")])

    def _bind_global_shortcut(self, root_win):
        """全局快捷键绑定"""
        root_win.bind("`", lambda e: self.toggle())

    def _build_two_column_layout(self):
        # 单栏布局容器，整体可随窗口缩放
        container = ttk.Frame(self, style="Card.TFrame", padding=14)
        container.pack(fill=tk.BOTH, expand=True)
        # 横向也跟随拉伸
        container.columnconfigure(0, weight=1)
        # 给各行分配纵向权重：仪表盘0 / 启停按钮1 / 快捷功能标题0 / 功能按钮1 / 退出按钮1 / 统计标题0 / 统计卡片2
        container.rowconfigure(0, weight=0)  # dash title
        container.rowconfigure(1, weight=0)  # separator
        container.rowconfigure(2, weight=0)  # dash frame
        container.rowconfigure(3, weight=1)  # toggle button
        container.rowconfigure(4, weight=0)  # util title
        container.rowconfigure(5, weight=1)  # util buttons
        container.rowconfigure(6, weight=1)  # exit button
        container.rowconfigure(7, weight=0)  # stat title
        container.rowconfigure(8, weight=0)  # stat separator
        container.rowconfigure(9, weight=2)  # stat card

        # 1. 状态仪表盘模块
        dash_title = ttk.Label(container, text="📊 运行状态仪表盘", style="H1.TLabel")
        dash_title.grid(row=0, column=0, sticky="nw")
        sep1 = ttk.Separator(container, style="Sep.TSeparator")
        sep1.grid(row=1, column=0, sticky="ew", pady=(6, 10))

        dash_frame = ttk.Frame(container, style="SubCard.TFrame", padding=10)
        dash_frame.grid(row=2, column=0, sticky="ew", pady=(0, 14))
        dash_frame.columnconfigure(1, weight=1)

        # 发光LED状态灯
        self._led_canvas = tk.Canvas(dash_frame, width=28, height=28, bg=UI_THEME["bg_subcard"], highlightthickness=0)
        self._led_canvas.grid(row=0, column=0, rowspan=2, padx=(0,10))
        self._led_outer = self._led_canvas.create_oval(2,2,26,26, fill=UI_THEME["led_idle"])
        self._led_inner = self._led_canvas.create_oval(9,9,19,19, fill="#FFFFFF")

        self._state_title_label = ttk.Label(dash_frame, text="未运行", style="H2.TLabel")
        self._state_title_label.grid(row=0, column=1, sticky="w")
        self._state_detail_label = ttk.Label(dash_frame, text="内部状态：IDLE", style="Hint.TLabel")
        self._state_detail_label.grid(row=1, column=1, sticky="w")
        ttk.Label(dash_frame, textvariable=self._runtime_var, style="MonoSmall.TLabel")\
            .grid(row=0, column=2, rowspan=2, padx=(12,0))

        # 2. 超大启停主按钮（可纵向拉伸）
        self._toggle_btn = tk.Button(
            container, text="▶ 启动挂机 快捷键 `",
            command=self.toggle,
            font=("Microsoft YaHei UI", 16, "bold"),
            bg=UI_THEME["btn_run_bg"], fg="#FFFFFF",
            activebackground=UI_THEME["btn_run_hover"], activeforeground="#FFFFFF",
            relief=tk.FLAT, bd=0, cursor="hand2"
        )
        self._toggle_btn.grid(row=3, column=0, sticky="nsew", pady=(0, 10), ipady=12)

        # 3. 快捷功能按钮（可纵向拉伸）
        util_title = ttk.Label(container, text="⚡ 快捷功能", style="H2.TLabel")
        util_title.grid(row=4, column=0, sticky="nw", pady=(0, 6))
        util_frame = ttk.Frame(container, style="Card.TFrame")
        util_frame.grid(row=5, column=0, sticky="nsew")
        util_frame.columnconfigure([0, 1], weight=1)
        util_frame.rowconfigure([0, 1], weight=1)

        ttk.Button(util_frame, text="📖 使用教程", command=self._show_tutorial_popup, style="Tool.TButton")\
            .grid(row=0, column=0, sticky="nsew", padx=2, pady=3)
        ttk.Button(util_frame, text="⚙ ROI模板配置", command=self._handle_open_config, style="Tool.TButton")\
            .grid(row=0, column=1, sticky="nsew", padx=2, pady=3)
        ttk.Button(util_frame, text="📄 实时日志", command=self._handle_open_log, style="Tool.TButton")\
            .grid(row=1, column=0, sticky="nsew", padx=2, pady=3)
        ttk.Button(util_frame, text="💾 导出日志", command=self._handle_export_log, style="Tool.TButton")\
            .grid(row=1, column=1, sticky="nsew", padx=2, pady=3)

        # 退出按钮（可纵向拉伸）
        ttk.Button(container, text="✕ 完全退出程序", command=self._on_quit, style="Tool.TButton")\
            .grid(row=6, column=0, sticky="nsew", pady=(10, 10))

        # 4. 实时数据统计卡片（可纵向拉伸）
        stat_title = ttk.Label(container, text="🎣 钓鱼实时统计", style="H1.TLabel")
        stat_title.grid(row=7, column=0, sticky="nw")
        sep2 = ttk.Separator(container, style="Sep.TSeparator")
        sep2.grid(row=8, column=0, sticky="ew", pady=(6, 10))

        stat_card = ttk.Frame(container, style="SubCard.TFrame", padding=12)
        stat_card.grid(row=9, column=0, sticky="nsew")
        stat_card.columnconfigure([0, 1, 2, 3], weight=1)
        stat_card.rowconfigure(0, weight=1)

        self._stat_vars = {
            "caught": tk.StringVar(value="捕获\n0"),
            "escaped": tk.StringVar(value="逃脱\n0"),
            "rate": tk.StringVar(value="成功率\n--%"),
            "fps": tk.StringVar(value="画面FPS\n--"),
        }
        col_idx = 0
        for var in self._stat_vars.values():
            ttk.Label(stat_card, textvariable=var, style="MonoData.TLabel", anchor="center")\
                .grid(row=0, column=col_idx, sticky="nsew", padx=4)
            col_idx += 1

    def _show_tutorial_popup(self):
        """弹出使用教程窗口"""
        if self._tutorial_popup is not None and self._tutorial_popup.winfo_exists():
            self._tutorial_popup.deiconify()
            self._tutorial_popup.lift()
            self._tutorial_popup.focus_force()
            return

        win = tk.Toplevel(self)
        win.title("使用教程 - 异环自动钓鱼助手")
        win.geometry("480x380")
        win.configure(bg=UI_THEME["bg_card"])
        self._tutorial_popup = win

        # 标题
        header = tk.Frame(win, bg=UI_THEME["bg_card"])
        header.pack(fill=tk.X, padx=20, pady=(20, 0))
        tk.Label(header, text="📖 使用教程", font=("Microsoft YaHei UI", 14, "bold"),
                 fg=UI_THEME["text_h1"], bg=UI_THEME["bg_card"]).pack(anchor="w")
        tk.Frame(header, bg=UI_THEME["border_light"], height=1).pack(fill=tk.X, pady=(8, 12))

        # 教程内容
        text_frame = tk.Frame(win, bg=UI_THEME["bg_subcard"])
        text_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=(0, 20))

        content = tk.Text(text_frame, wrap=tk.WORD, font=("Microsoft YaHei UI", 10),
                          bg=UI_THEME["bg_subcard"], fg=UI_THEME["text_body"],
                          relief=tk.FLAT, border=0, padx=16, pady=16,
                          selectbackground=UI_THEME["border_light"])
        content.pack(fill=tk.BOTH, expand=True)
        content.insert("1.0", INFO_FULL_TEXT)
        content.config(state=tk.DISABLED)

        win.protocol("WM_DELETE_WINDOW", win.withdraw)

    def _draw_rounded_card_canvas(self, canvas: tk.Canvas, text: str):
        canvas.delete("all")
        w = canvas.winfo_width()
        h = canvas.winfo_height()
        if w < 10:
            canvas.bind("<Configure>", lambda e: self._draw_rounded_card_canvas(canvas, text))
            return
        self._round_rect(canvas, 4,4,w-4,h-4, r=16, fill=UI_THEME["bg_subcard"], outline=UI_THEME["border_light"], width=1)
        canvas.create_text(16,12, anchor="nw", text=text, font=("Microsoft YaHei UI",9), fill=UI_THEME["text_body"])

    @staticmethod
    def _round_rect(canvas: tk.Canvas, x1,y1,x2,y2,r=20,**kwargs):
        pts = [
            x1+r,y1, x2-r,y1, x2,y1, x2,y1+r,
            x2,y2-r, x2,y2, x2-r,y2, x1+r,y2,
            x1,y2, x1,y2-r, x1,y1+r, x1,y1
        ]
        canvas.create_polygon(pts, smooth=True,**kwargs)

    # ==================== 外部刷新入口（主线程调用） ====================
    def refresh(self):
        with self._state_lock:
            state_data = dict(self._shared_state)
        current_state = state_data.get("current_state", "NONE")
        is_running = state_data.get("is_running", False)
        fps = state_data.get("fps", 0.0)
        stats = state_data.get("stats", {})
        run_sec = state_data.get("run_seconds", 0)

        running = is_running and current_state not in ("IDLE", "SHUTDOWN", "NONE")

        # 状态灯与文字更新
        if current_state == "ERROR_STOP":
            led_fill = UI_THEME["led_error"]
            status_text = "运行异常"
            text_color = UI_THEME["text_err"]
            self._start_led_blink()
        elif running:
            led_fill = UI_THEME["led_running"]
            status_text = "运行中"
            text_color = UI_THEME["text_success"]
            self._stop_led_blink()
        else:
            led_fill = UI_THEME["led_idle"]
            status_text = "未运行"
            text_color = UI_THEME["text_hint"]
            self._stop_led_blink()

        self._led_canvas.itemconfig(self._led_outer, fill=led_fill)
        self._state_title_label.config(text=status_text, foreground=text_color)
        self._state_detail_label.config(text=f"内部状态：{current_state}")

        # 运行时长格式化
        h = run_sec // 3600
        m = (run_sec % 3600) // 60
        s = run_sec % 60
        self._runtime_var.set(f"运行时长：{h:02d}:{m:02d}:{s:02d}")

        # 统计数值刷新
        caught = stats.get("caught",0)
        escaped = stats.get("escaped",0)
        total = caught + escaped
        rate_str = f"{caught/total*100:.1f}%" if total>0 else "--%"
        self._stat_vars["caught"].set(f"捕获\n{caught}")
        self._stat_vars["escaped"].set(f"逃脱\n{escaped}")
        self._stat_vars["rate"].set(f"成功率\n{rate_str}")
        self._stat_vars["fps"].set(f"画面FPS\n{fps:.1f}" if fps>0 else "画面FPS\n--")

        # 异常自动重置按钮状态
        if current_state == "ERROR_STOP" and self._bot_active:
            self._bot_active = False
            self._sync_toggle_btn_style()

    # ==================== LED闪烁动画 ====================
    def _start_led_blink(self):
        if self._led_blink_timer:
            self.after_cancel(self._led_blink_timer)
        def blink_loop():
            inner_fill = "#FFFFFF" if self._led_canvas.itemcget(self._led_inner, "fill") != "#FFAAAA" else "#FFAAAA"
            self._led_canvas.itemconfig(self._led_inner, fill=inner_fill)
            self._led_blink_timer = self.after(350, blink_loop)
        blink_loop()

    def _stop_led_blink(self):
        if self._led_blink_timer:
            self.after_cancel(self._led_blink_timer)
            self._led_blink_timer = None
        self._led_canvas.itemconfig(self._led_inner, fill="#FFFFFF")

    # ==================== 启停核心逻辑 ====================
    def _sync_toggle_btn_style(self):
        if self._bot_active:
            self._toggle_btn.config(text="⏹ 停止挂机 快捷键 `",
                                    bg=UI_THEME["btn_stop_bg"],
                                    activebackground=UI_THEME["btn_stop_hover"])
        else:
            self._toggle_btn.config(text="▶ 启动挂机 快捷键 `",
                                    bg=UI_THEME["btn_run_bg"],
                                    activebackground=UI_THEME["btn_run_hover"])

    def toggle(self):
        if self._bot_active:
            self._stop_bot()
        else:
            self._start_bot()

    def _start_bot(self):
        if self._worker_start_fn:
            self._worker_start_fn()
        self._cmd_queue.put({"action": "start"})
        self._bot_active = True
        self._sync_toggle_btn_style()

    def _stop_bot(self):
        self._cmd_queue.put({"action": "stop"})
        self._bot_active = False
        self._sync_toggle_btn_style()

    # ==================== 工具按钮回调 ====================
    def _handle_open_log(self):
        if self._open_log_fn: self._open_log_fn()
    def _handle_export_log(self):
        if self._export_log_fn: self._export_log_fn()
    def _handle_open_config(self):
        if self._open_config_fn: self._open_config_fn()