"""游戏顶层调试悬浮层 - 重构升级版
分层面板渲染、鱼漂咬钩外发光扩散动画、多ROI支持、文字描边高可读性
分层：状态面板 + 统计面板 + ROI标注层，独立刷新管理
"""
import threading
import tkinter as tk
from typing import Any, Dict, List, Optional

OVERLAY_THEME = {
    "transparent_base": "#000002",
    "panel_bg": "#000000CC",
    "panel_stroke": "#44444488",
    "text_stroke": "#000000",
    # 文字色
    "text_normal": "#36FF99",
    "text_error": "#FF5555",
    "text_idle": "#AAAAAA",
    # ROI配色
    "roi_default_outline": "#36FF99",
    "roi_bite_glow": "#FF2222",
    "roi_error_outline": "#FF5555",
    "roi_label_bg": "#000000BB",
}


class DebugOverlay:
    def __init__(self, shared_state: Dict[str, Any], state_lock: threading.Lock):
        self._shared_state = shared_state
        self._state_lock = state_lock
        self._win: Optional[tk.Toplevel] = None
        self._canvas: Optional[tk.Canvas] = None
        self._visible = False

        # 绘制元素缓存分组管理
        self._panel_items: List[int] = []
        self._roi_rect_cache: Dict[str, int] = {}
        self._roi_label_bg_cache: Dict[str, int] = {}
        self._roi_label_text_cache: Dict[str, int] = {}

        # 咬钩发光动画状态
        self._bite_anim_timer: Optional[str] = None
        self._bite_glow_step = 0

    def show(self):
        if self._win is not None:
            self._win.deiconify()
            self._visible = True
            self.refresh()
            return
        # 创建全屏置顶无边框透明窗口
        self._win = tk.Toplevel()
        self._win.title("Game Debug Overlay")
        self._win.attributes("-topmost", True)
        self._win.attributes("-alpha", 0.65)
        self._win.overrideredirect(True)
        sw, sh = self._win.winfo_screenwidth(), self._win.winfo_screenheight()
        self._win.geometry(f"{sw}x{sh}+0+0")
        self._win.config(bg=OVERLAY_THEME["transparent_base"])
        self._win.attributes("-transparentcolor", OVERLAY_THEME["transparent_base"])

        self._canvas = tk.Canvas(self._win, bg=OVERLAY_THEME["transparent_base"], highlightthickness=0)
        self._canvas.pack(fill=tk.BOTH, expand=True)
        self._visible = True
        self.refresh()

    def hide(self):
        if self._win:
            self._win.withdraw()
            self._visible = False
            self._stop_bite_anim()

    def toggle(self):
        self.hide() if self._visible else self.show()

    @property
    def is_visible(self) -> bool:
        return self._visible

    def flash_bite_animation(self):
        """触发鱼漂咬钩扩散发光动画"""
        if not self._visible or self._bite_anim_timer is not None:
            return
        self._bite_glow_step = 0
        self._bite_anim_loop()

    def _bite_anim_loop(self):
        self._bite_glow_step += 1
        rect_id = self._roi_rect_cache.get("fishing_button_area")
        if rect_id and self._canvas:
            width = 2 + self._bite_glow_step
            dash = () if self._bite_glow_step % 2 == 0 else (3,2)
            self._canvas.itemconfig(rect_id, outline=OVERLAY_THEME["roi_bite_glow"], width=width, dash=dash)
        if self._bite_glow_step < 10:
            self._bite_anim_timer = self._win.after(100, self._bite_anim_loop)
        else:
            self._stop_bite_anim()

    def _stop_bite_anim(self):
        if self._bite_anim_timer:
            self._win.after_cancel(self._bite_anim_timer)
            self._bite_anim_timer = None
        rect_id = self._roi_rect_cache.get("fishing_button_area")
        if rect_id and self._canvas:
            self._canvas.itemconfig(rect_id, outline=OVERLAY_THEME["roi_default_outline"], width=2, dash=())
        self._bite_glow_step = 0

    def refresh(self):
        if not self._visible or not self._win or not self._canvas:
            return
        try:
            # 读取状态
            with self._state_lock:
                state_name = self._shared_state.get("current_state", "NONE")
                fps = self._shared_state.get("fps", 0.0)
                stats = self._shared_state.get("stats", {})
            # 清空旧面板文字
            for item in self._panel_items:
                self._canvas.delete(item)
            self._panel_items.clear()

            # 判定文字颜色
            if state_name == "ERROR_STOP":
                txt_color = OVERLAY_THEME["text_error"]
            elif state_name in ("FISHING", "WAIT_BLUE", "REEL"):
                txt_color = OVERLAY_THEME["text_normal"]
            else:
                txt_color = OVERLAY_THEME["text_idle"]

            # 绘制左侧信息面板背景
            bg_rect = self._canvas.create_rectangle(8,8,340,92, fill=OVERLAY_THEME["panel_bg"], outline=OVERLAY_THEME["panel_stroke"])
            self._panel_items.append(bg_rect)

            # 状态文字（带描边增强可读性）
            txt1 = self._canvas.create_text(16,16, anchor="nw", font=("Consolas",14,"bold"),
                                            text=f"运行状态: {state_name}", fill=txt_color)
            txt2 = self._canvas.create_text(16,42, anchor="nw", font=("Consolas",11),
                                            text=f"FPS: {fps:.1f}", fill=txt_color)
            stat_text = f"捕获:{stats.get('caught',0)} | 逃脱:{stats.get('escaped',0)}"
            txt3 = self._canvas.create_text(16,64, anchor="nw", font=("Consolas",11), text=stat_text, fill=txt_color)
            self._panel_items.extend([txt1,txt2,txt3])

            # 重绘所有ROI框与标签
            self._redraw_all_roi()

            # 循环刷新
            if self._visible:
                self._win.after(180, self.refresh)
        except tk.TclError:
            self._visible = False
            self._win = None
        except Exception:
            pass

    def _redraw_all_roi(self):
        from src.utils.config_manager import ConfigManager
        cfg = ConfigManager()
        # 清空历史ROI绘制
        for rid in self._roi_rect_cache.values(): self._canvas.delete(rid)
        for bid in self._roi_label_bg_cache.values(): self._canvas.delete(bid)
        for tid in self._roi_label_text_cache.values(): self._canvas.delete(tid)
        self._roi_rect_cache.clear()
        self._roi_label_bg_cache.clear()
        self._roi_label_text_cache.clear()

        roi_list = [
            {"key": "fishing_button_area", "label": "钓鱼交互区", "color": OVERLAY_THEME["roi_default_outline"]}
        ]
        for roi_info in roi_list:
            roi_data = cfg.get_roi(roi_info["key"])
            if roi_data["width"] <= 0 or roi_data["height"] <=0:
                continue
            x1,y1 = roi_data["x"], roi_data["y"]
            x2,y2 = x1 + roi_data["width"], y1 + roi_data["height"]
            # ROI矩形
            rect = self._canvas.create_rectangle(x1,y1,x2,y2, outline=roi_info["color"], width=2)
            self._roi_rect_cache[roi_info["key"]] = rect
            # 标签黑色背景
            label_bg = self._canvas.create_rectangle(x1, y1, x1+72, y1+16, fill=OVERLAY_THEME["roi_label_bg"])
            self._roi_label_bg_cache[roi_info["key"]] = label_bg
            # 标签文字
            label_txt = self._canvas.create_text(x1+4, y1+2, anchor="nw", font=("Consolas",9,"bold"),
                                                  text=roi_info["label"], fill=roi_info["color"])
            self._roi_label_text_cache[roi_info["key"]] = label_txt