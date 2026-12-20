#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""圆弧城市宣传片 · 分镜表 → 四类提示词生成器

用法:
    python3 build_prompts.py shotlist.json -o prompts.json
    python3 build_prompts.py shotlist.json --tone DAYLIGHT --duration 4
    python3 build_prompts.py shotlist.json --check        # 只校验分镜表

零依赖（纯标准库）。锁定块与 references/prompt-recipes.md 逐字一致，请勿在别处手改。
退出码 0 = 通过，1 = 分镜表或生成结果不合格。
"""
import argparse
import json
import sys

# ---------------------------------------------------------------- 锁定块（勿改）
GRID = (
    "ONE single 16:9 landscape photographic contact print made of EXACTLY FOUR "
    "equal edge-to-edge 16:9 photos in a precise 2 by 2 grid with no gap, no margin, "
    "no divider, no border, full bleed; each cell is an independent photograph of a "
    "different real subject."
)
GEOM_SHEET = (
    "In EVERY cell the upper 48% of the frame is quiet, clean, low-detail empty "
    "background reserved for future titles; nothing may enter it. In EVERY cell a "
    "monumental oversized shallow CONVEX round edge fills the lower half like a "
    "planetary horizon: the crest of the arc sits exactly at x=50%, y=50% of the "
    "frame, and the arc descends symmetrically to y=65% at the left and right edges; "
    "the form is cropped by the left, right and bottom edges so only its upper arc is "
    "visible, never a full circle; the curve is shallow, never a semicircle."
)
GEOM_SINGLE = (
    "In the frame the upper 48% is quiet, clean, low-detail empty background reserved "
    "for future titles; nothing may enter it. A monumental oversized shallow CONVEX "
    "round edge fills the lower half like a planetary horizon: the crest of the arc "
    "sits exactly at x=50%, y=50% of the frame, and the arc descends symmetrically to "
    "y=65% at the left and right edges; the form is cropped by the left, right and "
    "bottom edges so only its upper arc is visible, never a full circle; the curve is "
    "shallow, never a semicircle."
)
CAM = (
    "Camera locked: frontal, level, perpendicular to the subject axis, 85 to 105mm "
    "equivalent lens, zero tilt, zero distortion, subject centered, the arc spans the "
    "full width of the frame."
)
SURF = (
    "Material: exquisite tactile surface detail inside the arc, real material texture "
    "and one small imperfect real-world detail, raking sidelight, subtle depth, fine "
    "natural grain."
)
NEG = (
    "No letters, no words, no Chinese characters, no numbers, no watermark, no logo, "
    "no signature, no frame, no border, no divider line, no gap, no caption. No "
    "semicircle, no full circle, no deep arch, no tilted or diagonal arc, no subject "
    "entering the upper 48% empty area. No painting, no illustration, no 3D render, no "
    "plastic glossy CGI, no HDR, no teal-and-orange grade, no fake bokeh, no fantasy or "
    "sci-fi architecture, no duplicated subjects between cells, no camera tilt, no "
    "wide-angle distortion. Full bleed edge to edge."
)
TONES = {
    "DUSK": (
        "Tone: quiet Chinese arthouse documentary, low-key dusk. Deep slate-blue to "
        "near-black sky fading into a thin warm amber band near the horizon; deep "
        "blacks, soft film halation, muted neutral colors, rich print contrast, fine "
        "natural grain."
    ),
    "DAYLIGHT": (
        "Tone: honest documentary field photography, ordinary overcast or after-rain "
        "daylight, neutral white balance, modest tonal range, real surface texture and "
        "small imperfections, fine natural grain. Not glossy tourism advertising."
    ),
    "NIGHT": (
        "Tone: cobalt-blue night sky with warm amber practical lights, deep clean "
        "shadows, natural film grain, restrained color, real city light reflections."
    ),
}
REVISION_LEAD = (
    "Use case: photorealistic-natural. A single high resolution 16:9 landscape "
    "photographic contact print composed of FOUR edge-to-edge equal documentary photos "
    "in a precise 2 by 2 grid with no gap, no border, no lettering or captions; each "
    "cell is an independent 16:9 landscape photograph.\n"
    "These must look like unedited local pictures taken in real conditions, a local "
    "newspaper photographer's field archive. Concrete specificity, very fine natural "
    "detail, honest neutral white balance, ordinary daylight and a modest tonal range. "
    "No spectacular lighting, no orange-and-teal look, no HDR, no oversharpening, no "
    "painted or rendered shapes, no haze added in post, no fake tilt-shift, no mist "
    "swirls, no dramatic sunset, no magical glow, no glossy tourism advertising, no "
    "perfect symmetry. Each scene visibly different."
)
# 验收必须出现的锁定短语（防止被模型/人悄悄改写）
REQUIRED_PHRASES = [
    "upper 48%",
    "x=50%, y=50%",
    "y=65%",
    "85 to 105mm",
    "No letters, no words",
]
# 容易把画面拉向塑料感 / 破坏统一的禁用词（出现在 SUBJECT 里就报警）
RISKY_SUBJECT_WORDS = [
    "golden hour", "8k", "hyperrealistic", "cinematic", "bokeh", "hdr",
    "teal and orange", "neon", "epic", "ultra detailed", "glossy ad",
]
CELL_ORDER = [("TL", "TOP LEFT"), ("TR", "TOP RIGHT"), ("BL", "BOTTOM LEFT"), ("BR", "BOTTOM RIGHT")]


def clean(text):
    return " ".join(str(text).split()).rstrip(" .;")


def video_prompt(motion, duration, fps, width, height):
    return (
        "Static locked-off camera on a tripod, zero camera movement: no pan, no tilt, "
        "no zoom, no dolly, no orbit, no parallax, no reframing. Preserve the exact "
        "framing, the arc position (crest at x=50%, y=50%) and the clean empty upper "
        "48% from the first frame. Only local ambient motion: {motion}. Duration "
        "{dur} seconds, {fps} fps, {w}x{h}, 16:9. No text appears, no logo, no new "
        "objects enter the frame, no camera shake, no morphing of the arc silhouette, "
        "no lighting change beyond a gentle natural flicker."
    ).format(motion=clean(motion), dur=duration, fps=fps, w=width, h=height)


def single_prompt(subject, tone_text):
    return (
        "Use case: photorealistic-natural. ONE single 16:9 landscape photograph for a "
        "city promotional film. {geom} {cam} {tone} {surf}\nSUBJECT: {subject}\n{neg}"
    ).format(geom=GEOM_SINGLE, cam=CAM, tone=tone_text, surf=SURF,
             subject=clean(subject), neg=NEG)


def sheet_prompt(cells, tone_text):
    lines = []
    for (code, label), subject in cells:
        lines.append("{label}: {subject}".format(label=label, subject=clean(subject)))
    return (
        "Use case: photorealistic-natural. {grid} {geom} {cam} {tone} {surf}\n{lines}\n{neg}"
    ).format(grid=GRID, geom=GEOM_SHEET, cam=CAM, tone=tone_text, surf=SURF,
             lines="\n".join(lines), neg=NEG)


def revision_prompt(cells):
    lines = []
    for (code, label), subject in cells:
        lines.append("{label}: {subject}".format(label=label, subject=clean(subject)))
    return "{lead} {geom} {cam}\n{lines}\n{neg}".format(
        lead=REVISION_LEAD, geom=GEOM_SHEET, cam=CAM, lines="\n".join(lines), neg=NEG)


def validate(shotlist, tone):
    errors, warnings = [], []
    if tone not in TONES:
        errors.append("tone 必须是 {} 之一，收到 {}".format("/".join(TONES), tone))
    shots = shotlist.get("shots")
    if not isinstance(shots, list) or not shots:
        return ["shotlist 缺少非空的 shots 数组"], warnings
    seen = set()
    for i, shot in enumerate(shots):
        sid = str(shot.get("id") or "").strip()
        if not sid:
            errors.append("第 {} 个镜头缺少 id".format(i + 1))
            continue
        if sid in seen:
            errors.append("镜头 id 重复: {}".format(sid))
        seen.add(sid)
        subject = clean(shot.get("subject") or "")
        if len(subject) < 12:
            errors.append("{} 的 subject 太短（至少一句具体的英文主体描述）".format(sid))
        low = subject.lower()
        for w in RISKY_SUBJECT_WORDS:
            if w in low:
                warnings.append("{} 的 subject 含风险词 '{}'，可能拉偏影调".format(sid, w))
        if not shot.get("motion"):
            warnings.append("{} 缺少 motion，视频提示词将无法生成".format(sid))
        if not shot.get("name"):
            warnings.append("{} 缺少中文 name（账本可读性会变差）".format(sid))
    return errors, warnings


def build(shotlist, tone, duration, fps, width, height, single_ids=None):
    shots = shotlist["shots"]
    tone_text = TONES[tone]
    # 按 group 分组；没有 group 的按声明顺序每 4 个一组
    groups = {}
    order = []
    auto_idx = 0
    for shot in shots:
        g = shot.get("group")
        if g and str(g).lower() != "hero":
            gid = str(g)
            if gid not in groups:
                groups[gid] = []
                order.append(gid)
            groups[gid].append(shot)
        elif not g:
            auto_idx += 1
            gid = "set{:02d}".format((auto_idx - 1) // 4 + 1)
            if gid not in groups:
                groups[gid] = []
                order.append(gid)
            groups[gid].append(shot)

    sheets, singles, videos, revisions, by_id = [], [], [], [], {}
    for shot in shots:
        by_id[shot["id"]] = shot

    for gid in order:
        members = groups[gid]
        cells = []
        for idx, shot in enumerate(members):
            code, label = CELL_ORDER[min(idx, 3)]
            cells.append(((code, label), shot["subject"], shot))
        if len(cells) < 4:
            # 不足 4 格：不足部分用同组主体做单帧，不硬凑重复格
            print("[warn] 组 {} 只有 {} 个镜头（不足 4 格），该组改按单帧处理；建议补足 4 镜成组".format(
                gid, len(cells)), file=sys.stderr)
            for code, label, shot in cells:
                singles.append({"id": shot["id"], "name": shot.get("name", ""),
                                "prompt": single_prompt(shot["subject"], tone_text)})
            continue
        sheet_cells = [((c, l), s) for (c, l), s, _ in cells[:4]]
        sheets.append({
            "group": gid,
            "cells": [{"cell": c, "id": s["id"], "name": s.get("name", "")} for (c, _), _, s in cells[:4]],
            "prompt": sheet_prompt(sheet_cells, tone_text),
        })
        revisions.append({
            "group": gid,
            "cells": [s["id"] for _, _, s in cells[:4]],
            "prompt": revision_prompt(sheet_cells),
        })

    for shot in shots:
        videos.append({
            "id": shot["id"],
            "name": shot.get("name", ""),
            "first_frame": "{}.png".format(shot["id"]),
            "prompt": video_prompt(shot.get("motion", "subtle ambient movement"),
                                   duration, fps, width, height),
        })

    want_single = set(single_ids or [])
    for shot in shots:
        if str(shot.get("group", "")).lower() == "hero":
            want_single.add(shot["id"])
        if shot["id"] in want_single and not any(x["id"] == shot["id"] for x in singles):
            singles.append({"id": shot["id"], "name": shot.get("name", ""),
                            "prompt": single_prompt(shot["subject"], tone_text)})

    return {
        "meta": {
            "city": shotlist.get("city", ""),
            "tone": tone,
            "fps": fps,
            "resolution": "{}x{}".format(width, height),
            "video_duration_s": duration,
            "shot_count": len(shots),
        },
        "sheets": sheets,
        "singles": singles,
        "videos": videos,
        "revisions": revisions,
    }


def self_check(result):
    problems = []
    for section in ("sheets", "singles", "revisions"):
        for item in result[section]:
            prompt = item["prompt"]
            for phrase in REQUIRED_PHRASES:
                if phrase not in prompt:
                    problems.append("{} 缺少锁定短语: {}".format(section, phrase))
    for item in result["videos"]:
        for phrase in ("Static locked-off camera", "x=50%, y=50%", "upper 48%"):
            if phrase not in item["prompt"]:
                problems.append("video {} 缺少锁定短语: {}".format(item["id"], phrase))
    return problems


def main():
    ap = argparse.ArgumentParser(description="分镜表 → 四类提示词")
    ap.add_argument("shotlist", help="分镜表 JSON 路径")
    ap.add_argument("-o", "--output", help="输出 prompts.json 路径（不填则打印到标准输出）")
    ap.add_argument("--tone", default=None, help="DUSK / DAYLIGHT / NIGHT（默认读分镜表 tone，再默认 DUSK）")
    ap.add_argument("--duration", type=int, default=None, help="单镜视频时长秒（默认读分镜表，再默认 4）")
    ap.add_argument("--single", action="append", default=[], help="额外生成单帧补拍提示词的镜头 id，可重复")
    ap.add_argument("--check", action="store_true", help="只校验分镜表，不生成")
    args = ap.parse_args()

    with open(args.shotlist, "r", encoding="utf-8") as f:
        shotlist = json.load(f)

    tone = args.tone or shotlist.get("tone") or "DUSK"
    errors, warnings = validate(shotlist, tone)
    for w in warnings:
        print("[warn] " + w, file=sys.stderr)
    if errors:
        for e in errors:
            print("[error] " + e, file=sys.stderr)
        sys.exit(1)
    print("[ok] 分镜表校验通过：{} 镜，影调 {}".format(len(shotlist["shots"]), tone), file=sys.stderr)
    if args.check:
        sys.exit(0)

    duration = args.duration or shotlist.get("duration") or 4
    fps = shotlist.get("fps") or 25
    width = shotlist.get("width") or 1920
    height = shotlist.get("height") or 1080
    result = build(shotlist, tone, duration, fps, width, height, args.single)
    problems = self_check(result)
    if problems:
        for p in problems:
            print("[error] " + p, file=sys.stderr)
        sys.exit(1)
    print("[ok] 生成四宫格 {} 组 · 单帧 {} 条 · 视频 {} 条 · 返修 {} 组".format(
        len(result["sheets"]), len(result["singles"]), len(result["videos"]),
        len(result["revisions"])), file=sys.stderr)

    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("[ok] 已写入 {}".format(args.output), file=sys.stderr)
    else:
        print(text)


if __name__ == "__main__":
    main()

