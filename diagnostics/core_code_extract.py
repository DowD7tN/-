# ===================================================================
# 溜鱼检测核心代码提取 — 只含关键逻辑
# ===================================================================

# ==================== slider_tracker.py 核心 ====================

class SliderDetector:
    """关键常量"""
    CURSOR_MISS_LIMIT = 3
    GREEN_MISS_LIMIT = 8
    SLIDER_THRESHOLD = 0.70        # 光标模板匹配阈值
    LEFT_RIGHT_THRESHOLD = 0.62    # 边界模板匹配阈值
    BAR_WIDTH_MIN = 40             # 绿条最小宽度 (481px baseline)
    BAR_WIDTH_MAX = 180            # 绿条最大宽度
    BAR_FULL_VALID_FRAMES = 10     # 单侧检测信任窗口 (帧)
    GREEN_FUSION_TEMPLATE_WEIGHT = 0.7
    GREEN_FUSION_COLOR_WEIGHT = 0.3
    GREEN_FUSION_DISAGREE_PX = 30  # 模板和颜色融合最大分歧 (px)
    GREEN_ALPHA_SLOW = 0.35        # 动态 EMA 慢速
    GREEN_ALPHA_FAST = 0.70        # 动态 EMA 快速
    GREEN_JUMP_THRESHOLD = 25      # 跳变阈值 (px)
    CURSOR_ALPHA_SLOW = 0.45
    CURSOR_ALPHA_FAST = 0.85
    CURSOR_JUMP_THRESHOLD = 25

    # ---- 模板加载 ----
    def _load_templates(self):
        """加载 BGR 模板 + alpha mask + Canny 边缘模板"""
        def _load_bgr_mask(name):
            img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
            if img.shape[2] == 4:
                bgr = img[:, :, :3]
                mask = (img[:, :, 3] > 10).astype(np.uint8) * 255
            else:
                bgr, mask = img, None
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            edge = cv2.Canny(gray, 50, 150)
            return bgr, mask, edge

    # ---- 主入口 ----
    def tick(self, frame_bgra):
        bgr = cv2.cvtColor(frame_bgra, cv2.COLOR_BGRA2BGR)
        h, w = bgr.shape[:2]
        BASELINE_W = 481.0
        scale = BASELINE_W / w  # 缩放到 481 基准宽度

        if abs(scale - 1.0) > 0.02:
            bgr = cv2.resize(bgr, (int(BASELINE_W), int(h * scale)))
            self._detect_templates(bgr, result)
            result["green_x"] /= scale   # 映射回原始坐标
            result["cursor_x"] /= scale
        elif self._has_tpl:
            self._detect_templates(bgr, result)
        else:
            self._detect_color(bgr, result)  # 纯颜色 fallback

        # 安全检查：绿条宽度 > ROI 一半 → 丢弃
        if result["green_w"] > w * 0.5 or result["green_w"] > int(180 * w / 481):
            result["has_green"] = False
            result["green_x"] = None

        self._apply_smoothing(result)   # 动态 EMA
        if result["green_x"] and result["cursor_x"]:
            result["offset"] = result["cursor_x"] - result["green_x"]
        return result

    # ---- 模板 + 颜色融合检测 ----
    def _detect_templates(self, bgr, result):
        # ① 光标：mask-aware 模板匹配
        m_slider, x_slider, conf = self._match(bgr, self._tpl_slider,
            self.SLIDER_THRESHOLD, mask=self._tpl_slider_mask)
        if m_slider:
            self._cursor_source = "detected"; result["has_cursor"] = True
        elif self._cursor_miss < self.CURSOR_MISS_LIMIT:
            self._cursor_source = "reused"; result["has_cursor"] = True  # 复用上一帧
        else:
            self._cursor_source = ""

        # ② 绿条边界：edge-match + multi-scale
        m_left, x_left, lc = self._match(bgr, self._tpl_left,
            self.LEFT_RIGHT_THRESHOLD, mask=self._tpl_left_mask,
            edge_tpl=self._tpl_left_edge, multi_scale=True)
        m_right, x_right, rc = self._match(bgr, self._tpl_right,
            self.LEFT_RIGHT_THRESHOLD, mask=self._tpl_right_mask,
            edge_tpl=self._tpl_right_edge, multi_scale=True)

        # ③ 几何约束：宽度必须在 [40, 180] (481px baseline)
        if m_left and m_right:
            bar_width = max(x_left, x_right) - min(x_left, x_right)
            if self.BAR_WIDTH_MIN <= bar_width <= self.BAR_WIDTH_MAX:
                self._last_bar_width = 0.8 * self._last_bar_width + 0.2 * bar_width  # EMA
                template_green_x = (bar_left + bar_right) / 2.0
                template_ok = True
        elif m_left or m_right:
            # 单侧检测：仅在 10 帧内有完整检测时信任
            if self._frames_since_full_bar <= self.BAR_FULL_VALID_FRAMES:
                template_green_x = single_side_x ± _last_bar_width / 2
                template_ok = True

        # ④ 颜色融合：HSV 绿色检测
        color_x, color_px, color_ok, color_w = self._detect_green_color(bgr)
        if template_ok and color_ok:
            if abs(template_x - color_x) < 30:  # 一致 → 加权融合
                green_x = 0.7 * template_x + 0.3 * color_x
            elif template_conf > 0.75:           # 模板强 → 信模板
                green_x = template_x
            else:                                # 颜色强 → 信颜色
                green_x = color_x
        elif template_ok: green_x = template_x
        elif color_ok:    green_x = color_x
        else:             green_x = None

    # ---- HSV 绿色检测（收窄范围 + 形态学 + 形状过滤） ----
    def _detect_green_color(self, bgr):
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        gmask = cv2.inRange(hsv,
            np.array([38, 70, 70]),      # S≥70, V≥70 拒绝暗背景
            np.array([95, 255, 255]))
        if cv2.countNonZero(gmask) < 5: return (None, 0, False, 0)

        # 形态学：小核只填补微间隙（CAP: 4px 高度，56%→15%）
        kw = max(2, int(w * 0.012)); kh = max(1, min(int(h * 0.15), 4))
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kw, kh))
        closed = cv2.morphologyEx(gmask, cv2.MORPH_CLOSE, kernel)

        # 遍历轮廓 → 过滤 → 评分 → 选最优（不是最大）
        for cnt in contours:
            if area < max(10, 50*scale²): continue
            if rw < 20*scale or rw > 180*scale: continue   # 宽度过滤
            if rw > w * 0.5: continue                      # >50% ROI → 丢弃
            if rw / rh < 2.0: continue                     # 横纵比
            score = area * min(aspect, 6.0) * center_weight  # 综合评分

    # ---- 模板匹配引擎（mask + edge + multi-scale + CLAHE + 亚像素） ----
    def _match(self, frame_bgr, template, threshold, mask=None,
               edge_tpl=None, multi_scale=False):
        # 预处理：CLAHE 灰度均衡化
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        gray_eq = self._clahe.apply(gray)
        frame_bgr_eq = cv2.cvtColor(gray_eq, cv2.COLOR_GRAY2BGR)
        tpl_eq = cv2.cvtColor(self._clahe.apply(tpl_gray), cv2.COLOR_GRAY2BGR)
        return self._match_core(frame_bgr_eq, tpl_eq, ...)

    def _match_single(self, frame, template, threshold, mask, fw, fh, tw):
        res = cv2.matchTemplate(frame, template, cv2.TM_CCOEFF_NORMED, mask=mask)
        res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)  # NaN 保护
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val < threshold: return (False, None, max_val)

        # 亚像素精调（全 NaN/Inf 保护）
        left = float(res[my, mx-1]); center = float(res[my, mx]); right = float(res[my, mx+1])
        if np.isfinite(left) and np.isfinite(center) and np.isfinite(right):
            denom = 2.0*center - left - right
            if np.isfinite(denom) and abs(denom) > 1e-6:
                delta = (left - right) / (2.0 * denom)
                if np.isfinite(delta) and abs(delta) <= 1.0:
                    sub_x = mx + delta
        return (True, sub_x + tw/2.0, max_val)

    # ---- 动态 EMA：小抖动平滑、大跳变快速响应 ----
    def _apply_smoothing(self, result):
        for side in ['green', 'cursor']:
            raw, source = result[f'{side}_x'], self._f'{side}_source'
            if source in ('detected', 'fused', 'color'):
                diff = abs(raw - smooth)
                alpha = FAST if diff > JUMP_THRESHOLD else SLOW
                smooth = alpha * raw + (1-alpha) * smooth  # 更新 EMA
            elif source == 'reused':
                result[f'{side}_x'] = smooth  # 不更新 EMA，直出平滑值


# ==================== fishing_bot.py 核心 (SliderGameState) ====================

class SliderGameState(FishingState):
    MIN_KEY_HOLD_S = 0.08  # 最小按键保持 80ms

    def on_enter(self):
        self._detector.reset()
        self._frame = 0
        base_dz = config.get("detection.slider_dead_zone", 20)  # baseline 20px
        self._dead_zone = max(1, int(base_dz * roi_width / 481.0))  # 按 ROI 缩放
        self._enter_zone = self._dead_zone       # 进入按键阈值
        self._exit_zone = self._dead_zone // 2   # 退出按键阈值 (滞回)
        self._current_ad_key = None

    def tick(self):
        self._frame += 1
        frame = self._capture.capture_roi(self._roi)
        det = self._detector.tick(frame)

        # ---- 等待滑块 UI 出现 (带校验) ----
        if not self._slider_appeared:
            green_w_ok = (20*scale <= det["green_w"] <= 180*scale
                          and det["green_w"] < roi_w * 0.5)
            cursor_conf_ok = det.get("cursor_conf", 0) >= 0.65
            if det["has_green"] and det["has_cursor"] and green_w_ok and cursor_conf_ok:
                self._confirm_frames += 1
                if self._confirm_frames >= 3:
                    self._slider_appeared = True  # 确认 UI 出现
            else:
                self._confirm_frames = max(0, self._confirm_frames - 1)

        # ---- 速度预测 + 控制 ----
        green_x, cursor_x = det["green_x"], det["cursor_x"]
        if cursor_x and green_x:
            # 速度估计
            cursor_v = cursor_x - self._last_cursor_x
            green_v = green_x - self._last_green_x
            # 预测位置 (光标 2 帧预测, 绿条 1 帧)
            pred_cursor = cursor_x + cursor_v * 2.0
            pred_green = green_x + green_v * 1.0
            offset = pred_cursor - pred_green

            # 低置信度 → 释放按键
            if det.get("cursor_conf", 0) < 0.65 or not det.get("green_source"):
                self._set_ad_key(None)
            else:
                new_key = None
                # 滞回控制
                if self._current_ad_key is None:
                    if offset > self._enter_zone:      new_key = "a"
                    elif offset < -self._enter_zone:   new_key = "d"
                else:
                    if abs(offset) <= self._exit_zone:  new_key = None
                    elif offset > self._enter_zone:     new_key = "a"
                    elif offset < -self._enter_zone:    new_key = "d"
                    # 在滞回带内保持当前键

                # 分段控制: 中等偏移 → 间歇按键 (1/3 帧)
                if new_key and abs(offset) < self._enter_zone * 2:
                    if self._frame % 3 != 0:
                        new_key = None

                # 最小按键保持 80ms (紧急情况例外: |offset| > 3× enter_zone)
                if (new_key and new_key != self._current_ad_key
                        and abs(offset) < self._enter_zone * 3):
                    if self.elapsed - self._last_key_change_time < 0.08:
                        new_key = self._current_ad_key

                self._set_ad_key(new_key)

        # 每 10 帧：放键 → F → 恢复
        if self._frame % 10 == 0:
            held = self._current_ad_key
            if held: self._input.key_up(held)
            self._input.press_key("f")
            if held: self._input.key_down(held)

    def _set_ad_key(self, key):
        """只在实际变化时发送 key_up/key_down (MaaNTE 模式)"""
        if self._current_ad_key == key: return
        if self._current_ad_key: self._input.key_up(self._current_ad_key)
        if key: self._input.key_down(key)
        self._current_ad_key = key
