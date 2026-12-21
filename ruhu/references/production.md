# 入弧 2.1 使用说明

## 先选素材

优先用已经拍好的照片和单镜视频。地标、文物和产品要核对同角度实景，保留真实结构。为每镜的 kind 填写“实拍”“生成”或“混合”，reference 记录原文件或来源链接，viewpoint 记录机位，features 至少列两项可见特征，rights 记录实际授权范围。资料不全就标待核，不把生成画面说成实拍。只有一张参考图位置时优先放实景照片，弧线由文字规定，生成后再叠红线。

在支持图片生成的应用里选择相同画幅，先生成一张构图基准。后续参考同一张基准，逐镜替换场景和前景，避免误差累积。原图与目标画幅不同时先按构图裁切，不要拉伸。静音预览相邻两镜，比较轮廓走向、视线落点和动作方向。三者不协调时先换景或换顺序。

以下命令在项目目录执行。变量 $p 为 Python 解释器，$s 为技能 scripts 目录的绝对路径。使用 [示例分镜](production.example.json) 时先准备对应图片和 music.wav，或将字段改成自己的文件名。

```powershell
& $p "$s/board.py" board.json
& $p "$s/align_shots.py" raw --out aligned --width 3840 --height 2160 --apex 0.5 --edge 0.65 --sheet check.jpg --overlay guide.png
```

board 生成图片提示词、动作提示词、素材清单和可渲染分镜。修改原始 board.json 后重跑。materials.generated.json 会随分镜刷新，手写核验记录请保存在 board.json 或另外的副本里。脚本不代替人工核实来源或权限。

## 沿弧质检

静帧校准使用等比缩放和平移，自动调整弧顶。透明红线只供对照，不会烧进成片。align_report.json 的 before 与 after 分别报告校准前后 101 个位置的竖直偏差，单位为当前画布像素，正值表示偏下。coverage 是有效采样比例，p95_px 是绝对偏差的第 95 百分位。覆盖不足 75% 或偏差超过画高的 0.5%（最少 2 像素）时标记 review。高纹理、遮挡、双重轮廓与低对比可能误检。两侧对不齐时换机位或重裁，不拉伸建筑。视频另查首、中、尾帧。

上例为横屏中弧的 4K 校准。3:2 中弧的双倍画布用 3240×2160、0.55 和 0.70。竖屏中弧用 2160×3840、0.50 和 0.65。自定义时与分镜保持一致。检查后把 src 改为选定的校准图，重跑 board。

## 卡点与字幕

```powershell
& $p "$s/render.py" --shots shots.json --reference reference.mp4 --language both --preview --out preview.mp4
```

没有参考片就省略 --reference。也可在 board.json 填 referenceVideo 相对路径。参考视频只提供节奏，音轨取自 music。硬切检测默认阈值 0.24，漏切时可调低 --scene-threshold，闪光误判时调高。片长按比例换算，镜数不同时按切点分布插值，再结合当前音乐重音选帧。检查 timing.json 中的参考时间、目标帧与最终切点。定稿后把 cutFrames 复制回 board.json 并重跑 board，手工切点优先级最高。未锁切点时，预览和导出要传同一参考片。

titleStyle 可选 arc 或 straight，默认沿用水平字幕。title 可写含 zh 和 en 的对象。--language both 开启双语，单语言用 zh 或 en。沿弧字幕默认在弧线内侧，ink 可用 auto、light 或 dark。自动色按单镜中间画面的字幕区域估算并锁定，避免逐帧闪烁。明暗混杂时手动选色。字幕过长时缩短文字或分镜。圆形镜头使用水平字幕。

## 可选的本地图生视频

已有视频可直接填 src。保留首帧时，在对应镜头填 clip 指向生成好的视频，start 为视频入点秒数。离线准备 H3 工作流时先用无字首帧作为 src，确认时间表后再执行以下命令。

```powershell
& $p "$s/render.py" --shots shots.json --dry-run
& $p "$s/comfy_export.py" board.json --workflow h3-api.json --ids 01 --out jobs-01 --source-fps 24 --width 768
```

先从本机 ComfyUI 导出可信的 API 格式工作流。模板需要单个 LoadImage 直连 MiniMaxH3ImageToVideo 的首帧端口，使用单个 SaveImage 输出序列。保留模板中的模型、采样和种子设置。导出目录必须是新目录。jobs.json 记录镜号、帧数与输出前缀。导出工具只生成本地副本，不启动服务、不上传、不排队。模板可能包含私有配置，不公开分发。

将导出的 input 内首帧复制到本地 ComfyUI 输入目录，按本机方式运行对应 API 工作流。核对模型所需分辨率和帧数限制。输出为连续 PNG 时可用以下命令合成单镜，按实际文件名、起始编号与帧率修改。

```powershell
New-Item -ItemType Directory -Force clips
ffmpeg -n -framerate 24 -start_number 1 -i "output/ruhu_001/ruhu_001_%05d_.png" -c:v libx264 -crf 15 -pix_fmt yuv420p "clips/ruhu_001.mp4"
```

先检查眼睛、手、主体轮廓和弧边，再将 clip 设为 clips/ruhu_001.mp4，重跑 board 与预览。其他工作流或视频工具可使用 prompts_video.json 手动生成后直接接入。flow 只负责镜内插帧，不能凭空生成角色动作。

## 导出

```powershell
& $p "$s/render.py" --shots shots.json --language both --uhd --fps 60 --out final.mp4
```

上例使用锁定的 60 帧时间表或自动卡点。--uhd 在双倍画布直接合成图像、弧边和字幕。横屏为 3840×2160，竖屏为 2160×3840，3:2 为 3240×2160。不要与 --preview 同用。低分辨率输入的真实细节仍受原素材限制。导出后核验分辨率、帧率、音轨、字幕安全区和切点。