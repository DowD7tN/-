=== 溜鱼检测诊断数据包 ===

已提供文件：

1. slider.png              — 光标模板 (3x12)
2. valid_region_left.png   — 绿条左边界模板 (5x10)
3. valid_region_right.png  — 绿条右边界模板 (5x9)
4. settings.json           — 完整配置文件
5. slider_tracker.py       — 检测器完整代码
6. fishing_bot.py          — 控制层完整代码

仍需要的现场数据（请在溜槽界面运行时收集）：

7. full_screen_slider.png  — 2560x1440 完整游戏截图（溜槽界面，绿标+光标都可见）
8. slider_roi.png          — ROI区域截图 (802,78,962,48) 从完整截图中裁出

如何生成 debug 图：
在 SliderGameState.tick() 中，找到方向控制之后的代码段，加一行：
    if self._frame % 10 == 0:
        path = self.save_slider_debug(frame, det)
        if path: logger.info(f"Debug image saved: {path}")

然后运行一次，debug 图会保存到 ./debug_screenshots/ 目录。

关键配置（settings.json）：
- slider_area ROI: (401,39) 481x24 (1280 baseline) → 映射为 (802,78) 962x48
- slider_dead_zone: 20px (baseline) → 实际 40px
- slider_threshold: 0.70 (光标), leftright_threshold: 0.62 (边界)
- slider_mode: active
