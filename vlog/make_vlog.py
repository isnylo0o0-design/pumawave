#!/usr/bin/env python3
"""台中野餐日 30 秒 IG vlog 產生器

用法:
  python3 make_vlog.py 影片1.mp4 影片2.mov ... [-o out.mp4] [--music bgm.mp3]

流程: 每支影片取中段精華 -> 1080x1920 直式 -> 交叉轉場串接 (0~27s)
      -> Python 逐格產生透明文字動效層 -> 疊合 -> 片尾 3 秒 logo 卡。
"""
import argparse, json, math, os, random, subprocess, sys, tempfile
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1080, 1920, 30
TOTAL = 30.0
END = 3.0                 # 片尾 logo 卡長度
BODY = TOTAL - END        # 影片段落長度
XF = 0.4                  # 轉場長度
HERE = os.path.dirname(os.path.abspath(__file__))
FONT = "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"
LOGO = os.path.join(HERE, "assets", "logo.png")

TITLE = "台中野餐日"
SUBTITLE = "TAICHUNG PICNIC DAY"
BRAND = "媽媽制器"
BRAND_SUB = "logo by 小小畫家"
# 每段影片的字卡 (會依影片數量循環使用)
CAPTIONS = [
    ("陽光剛剛好", "SUNNY DAY"),
    ("野餐墊鋪起來", "LET'S PICNIC"),
    ("今日點心", "SNACK TIME"),
    ("草地上奔跑", "RUN RUN RUN"),
    ("一起吹泡泡", "BUBBLES"),
    ("笑到停不下來", "HAHAHA"),
    ("午後微風", "CHILL"),
    ("滿滿的回憶", "MEMORIES"),
]
PALETTE = [(255, 214, 10), (255, 122, 89), (120, 200, 255), (140, 230, 160), (255, 160, 210)]
INK = (24, 24, 24)


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"指令失敗: {' '.join(cmd)}\n{r.stderr[-2000:]}")
    return r.stdout


def probe(path):
    j = json.loads(run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]))
    dur = float(j["format"].get("duration", 0))
    has_audio = any(s["codec_type"] == "audio" for s in j["streams"])
    return dur, has_audio


# ---------------- easing ----------------
def clamp(x, a=0.0, b=1.0): return max(a, min(b, x))
def ease_out_cubic(t): t = clamp(t); return 1 - (1 - t) ** 3
def ease_in_cubic(t): t = clamp(t); return t ** 3
def ease_out_back(t, s=1.9):
    t = clamp(t) - 1
    return t * t * ((s + 1) * t + s) + 1
def ease_out_elastic(t):
    t = clamp(t)
    if t in (0, 1): return t
    return 2 ** (-10 * t) * math.sin((t * 10 - 0.75) * (2 * math.pi) / 3) + 1


_fonts = {}
def font(size):
    if size not in _fonts: _fonts[size] = ImageFont.truetype(FONT, size)
    return _fonts[size]


def text_sprite(txt, size, fill, stroke=0, stroke_fill=INK, shadow=True):
    f = font(size)
    l, t, r, b = f.getbbox(txt, stroke_width=stroke)
    pad = 30
    im = Image.new("RGBA", (r - l + pad * 2, b - t + pad * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if shadow:
        sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).text((pad - l + 6, pad - t + 8), txt, font=f, fill=(0, 0, 0, 150),
                                stroke_width=stroke, stroke_fill=(0, 0, 0, 150))
        im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(5)))
    d.text((pad - l, pad - t), txt, font=f, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)
    return im


def paste(canvas, sprite, cx, cy, scale=1.0, alpha=1.0, rot=0.0):
    if scale <= 0.01 or alpha <= 0.01: return
    s = sprite
    if scale != 1.0:
        s = s.resize((max(1, int(s.width * scale)), max(1, int(s.height * scale))), Image.BICUBIC)
    if rot: s = s.rotate(rot, Image.BICUBIC, expand=True)
    if alpha < 1.0:
        a = s.getchannel("A").point(lambda v: int(v * alpha)); s = s.copy(); s.putalpha(a)
    canvas.alpha_composite(s, (int(cx - s.width / 2), int(cy - s.height / 2)))


def star(d, cx, cy, r, color, rot=0):
    pts = []
    for i in range(8):
        rr = r if i % 2 == 0 else r * 0.32
        a = rot + i * math.pi / 4
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    d.polygon(pts, fill=color)


# ---------------- 文字動效 ----------------
class Overlay:
    def __init__(self, seg_starts, seg_len):
        self.segs = seg_starts
        self.seg_len = seg_len
        self.title_chars = [text_sprite(c, 190, (255, 255, 255), 10) for c in TITLE]
        self.sub = text_sprite(SUBTITLE, 46, INK, shadow=False)
        self.caps = []
        for i, _ in enumerate(seg_starts):
            zh, en = CAPTIONS[i % len(CAPTIONS)]
            col = PALETTE[i % len(PALETTE)]
            self.caps.append((text_sprite(zh, 112, (255, 255, 255), 8), en, col,
                              [text_sprite(ch, 112, (255, 255, 255), 8) for ch in zh]))
        logo = Image.open(LOGO).convert("RGBA")
        k = 620 / logo.height
        self.logo = logo.resize((int(logo.width * k), 620), Image.LANCZOS)
        self.brand = text_sprite(BRAND, 120, INK, shadow=False)
        self.brand_sub = text_sprite(BRAND_SUB, 44, (110, 110, 110), shadow=False)
        rnd = random.Random(7)
        self.confetti = [(rnd.uniform(0, W), rnd.uniform(-H, 0), rnd.uniform(8, 20),
                          rnd.choice(PALETTE), rnd.uniform(0, 6.28), rnd.uniform(250, 520))
                         for _ in range(70)]

    def frame(self, t):
        c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if t >= BODY - 0.5:
            self.end_card(c, t - (BODY - 0.5))
            return c
        self.progress(c, t)
        if t < 3.2:
            self.opening(c, t)
        for i, s in enumerate(self.segs):
            d0 = 3.1 if i == 0 else 0.3            # 第一段讓片頭先演完
            lt = t - s - d0
            if 0 <= lt < self.seg_len - 0.3:
                self.caption(c, i, lt, self.seg_len - d0 - 0.3)
        return c

    def progress(self, c, t):
        d = ImageDraw.Draw(c)
        w = int((W - 80) * t / BODY)
        d.rounded_rectangle((40, 60, W - 40, 70), 5, fill=(255, 255, 255, 90))
        d.rounded_rectangle((40, 60, 40 + max(10, w), 70), 5, fill=(255, 214, 10, 255))

    def opening(self, c, t):
        out = ease_in_cubic((t - 2.7) / 0.5)          # 2.7~3.2 退場
        d = ImageDraw.Draw(c)
        # 黃色色塊從左刷入
        bar = ease_out_cubic(t / 0.45)
        y0 = 760
        d.rounded_rectangle((W / 2 - 470 * bar, y0 - 150, W / 2 + 470 * bar - 940 * out, y0 + 150),
                            40, fill=(255, 214, 10, int(235 * (1 - out))))
        # 逐字彈跳落下
        n = len(self.title_chars); gap = 172
        for i, s in enumerate(self.title_chars):
            lt = (t - 0.25 - i * 0.09) / 0.55
            if lt <= 0: continue
            y = y0 - 300 * (1 - ease_out_back(lt)) - 260 * out
            rot = (1 - ease_out_elastic(lt)) * (18 if i % 2 else -18)
            paste(c, s, W / 2 + (i - (n - 1) / 2) * gap, y, 0.6 + 0.4 * ease_out_back(lt),
                  clamp(lt * 3) * (1 - out), rot)
        # 英文副標 打字機
        k = int(len(SUBTITLE) * clamp((t - 1.0) / 0.8))
        if k:
            sub = text_sprite(SUBTITLE[:k], 46, INK, shadow=False)
            pill_w = self.sub.width + 30
            a = 1 - out
            d.rounded_rectangle((W / 2 - pill_w / 2, y0 + 190, W / 2 + pill_w / 2, y0 + 270), 40,
                                fill=(255, 255, 255, int(240 * a)))
            paste(c, sub, W / 2 - pill_w / 2 + 15 + sub.width / 2, y0 + 230, alpha=a)
        # 閃光星星
        d = ImageDraw.Draw(c)
        for j, (x, y, r) in enumerate([(170, 560, 46), (930, 600, 36), (880, 1000, 54), (210, 1010, 30)]):
            lt = clamp((t - 0.6 - j * 0.15) / 0.4)
            pulse = 1 + 0.25 * math.sin(t * 9 + j)
            if lt > 0 and out < 1:
                star(d, x, y, r * ease_out_back(lt) * pulse * (1 - out), (255, 255, 255, 255), t * 2 + j)

    def caption(self, c, i, lt, dur):
        sprite, en, col, chars = self.caps[i]
        out = ease_in_cubic((lt - (dur - 0.35)) / 0.35)
        style = i % 3
        d = ImageDraw.Draw(c)
        if style == 0:      # 下方: 色塊刷入 + 字由下滑上
            y = 1500
            bw = ease_out_cubic(lt / 0.4)
            x0 = 90; x1 = x0 + (sprite.width + 40) * bw
            d.rounded_rectangle((x0 + (x1 - x0) * out, y - 85, x1, y + 85), 28, fill=col + (230,))
            yy = y + 120 * (1 - ease_out_back((lt - 0.15) / 0.5))
            paste(c, sprite, x0 + 20 + sprite.width / 2, yy, alpha=clamp((lt - 0.15) * 4) * (1 - out))
            self.tag(c, en, x0 + 10, y + 115, lt - 0.45, out, col)
        elif style == 1:    # 上方: 逐字彈出 + 歪斜貼紙
            y = 420; gap = 118; n = len(chars)
            d.rounded_rectangle((W / 2 - n * gap / 2 - 40, y - 90, W / 2 + n * gap / 2 + 40, y + 90), 50,
                                fill=col + (int(220 * clamp(lt / 0.25) * (1 - out)),))
            for k, s in enumerate(chars):
                p = (lt - k * 0.07) / 0.45
                if p <= 0: continue
                paste(c, s, W / 2 + (k - (n - 1) / 2) * gap, y - 40 * out,
                      ease_out_back(p) * (1 - out * 0.6), clamp(p * 3) * (1 - out),
                      math.sin(lt * 6 + k) * 4)
            self.tag(c, en, W / 2 - 120, y + 140, lt - 0.4, out, (255, 255, 255))
        else:               # 中下: 放大彈入 + 旋轉 + 星星爆開
            y = 1360
            s = ease_out_elastic(lt / 0.8)
            paste(c, sprite, W / 2, y, s * (1 + 0.03 * math.sin(lt * 5)) * (1 - out),
                  clamp(lt * 4) * (1 - out), -6 * (1 - s) - 4)
            burst = ease_out_cubic(lt / 0.7)
            if burst < 1 and out == 0:
                for k in range(10):
                    a = k * math.pi / 5
                    r = 120 + 330 * burst
                    star(d, W / 2 + r * math.cos(a), y + r * 0.6 * math.sin(a), 22 * (1 - burst),
                         PALETTE[k % len(PALETTE)] + (255,), a)
            self.tag(c, en, W / 2 - 110, y + 130, lt - 0.5, out, col)

    def tag(self, c, en, x, y, lt, out, col):
        if lt <= 0: return
        k = int(len(en) * clamp(lt / 0.5))
        if not k: return
        s = text_sprite(en[:k] + ("|" if k < len(en) else ""), 40, INK, shadow=False)
        d = ImageDraw.Draw(c)
        a = 1 - out
        d.rounded_rectangle((x, y - 34, x + s.width - 20, y + 34), 34, fill=(255, 255, 255, int(235 * a)))
        paste(c, s, x + s.width / 2 - 10, y, alpha=a)

    def end_card(self, c, lt):
        d = ImageDraw.Draw(c)
        # 白色圓形擴散轉場
        r = ease_in_cubic(lt / 0.6) * 1300
        d.ellipse((W / 2 - r, H / 2 - r, W / 2 + r, H / 2 + r), fill=(255, 250, 238, 255))
        if lt < 0.45: return
        e = lt - 0.45
        # 彩色紙片
        for x, y, sz, col, ph, sp in self.confetti:
            yy = y + sp * e * 1.6 + H * 0.55
            if 0 < yy < H:
                xx = x + 40 * math.sin(e * 3 + ph)
                w = sz * abs(math.cos(e * 5 + ph))
                d.rectangle((xx - w / 2, yy - sz / 2, xx + w / 2, yy + sz / 2), fill=col + (255,))
        # logo 彈入 + 微微搖擺
        p = ease_out_elastic(e / 1.0)
        paste(c, self.logo, W / 2, 800 - 30 * math.sin(e * 3), p, clamp(e * 4), math.sin(e * 4) * 5 * clamp(e))
        # 品牌名逐字浮現 + 底線
        q = ease_out_back((e - 0.5) / 0.5)
        paste(c, self.brand, W / 2, 1260 + 60 * (1 - q), clamp((e - 0.5) * 3), clamp((e - 0.5) * 3))
        ul = ease_out_cubic((e - 0.85) / 0.4)
        if ul > 0:
            d.rounded_rectangle((W / 2 - 260 * ul, 1340, W / 2 + 260 * ul, 1356), 8, fill=(255, 214, 10, 255))
        paste(c, self.brand_sub, W / 2, 1420, alpha=clamp((e - 1.1) * 3))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("videos", nargs="+")
    ap.add_argument("-o", "--out", default="taichung_picnic_vlog.mp4")
    ap.add_argument("--music", help="背景音樂 (選用)")
    ap.add_argument("--fill", choices=["crop", "blur"], default="crop", help="橫式影片處理方式")
    a = ap.parse_args()

    vids = a.videos[:10]
    n = len(vids)
    seg = (BODY + XF * (n - 1)) / n          # 每段長度 (含轉場重疊)
    tmp = tempfile.mkdtemp(prefix="vlog_")
    parts = []
    for i, v in enumerate(vids):
        dur, has_a = probe(v)
        take = min(seg, dur)
        start = max(0.0, (dur - take) / 2)    # 取中段
        speed = take / seg                     # 太短的影片放慢補足
        if a.fill == "crop":
            vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
        else:
            vf = (f"split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=40[bg];"
                  f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2")
        # 輕微 Ken Burns 推近 + 調色
        vf += (f",setpts=(PTS-STARTPTS)/{speed:.4f},fps={FPS},"
               f"scale=w='{W}*(1+0.06*t/{seg:.2f})':h=-2:eval=frame,crop={W}:{H},"
               f"eq=saturation=1.18:contrast=1.04:brightness=0.02,format=yuv420p")
        out = os.path.join(tmp, f"p{i}.mp4")
        cmd = ["ffmpeg", "-y", "-ss", f"{start:.3f}", "-t", f"{take:.3f}", "-i", v]
        if not has_a:
            cmd += ["-f", "lavfi", "-t", f"{seg:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        af = f"atempo={max(0.5, speed):.4f}," if speed < 0.999 else ""
        cmd += ["-filter_complex", f"[0:v]{vf}[v];" + (f"[0:a]{af}aresample=48000,apad[a]" if has_a else "[1:a]anull[a]"),
                "-map", "[v]", "-map", "[a]", "-t", f"{seg:.3f}", "-r", str(FPS),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", "-ar", "48000", "-ac", "2", out]
        print(f"[{i+1}/{n}] 剪輯 {os.path.basename(v)}  ({start:.1f}s 起取 {take:.1f}s)")
        run(cmd)
        parts.append(out)

    # 串接 + 轉場
    trans = ["slideleft", "circleopen", "smoothup", "wiperight", "radial", "slideup", "fadewhite", "zoomin", "diagtl"]
    inputs = sum([["-i", p] for p in parts], [])
    fc, lv, la = [], "[0:v]", "[0:a]"
    starts = [0.0]
    for i in range(1, n):
        off = i * (seg - XF)
        starts.append(off)
        fc.append(f"{lv}[{i}:v]xfade=transition={trans[(i-1) % len(trans)]}:duration={XF}:offset={off:.3f}[v{i}]")
        fc.append(f"{la}[{i}:a]acrossfade=d={XF}[a{i}]")
        lv, la = f"[v{i}]", f"[a{i}]"
    # 片尾: 補 3 秒畫面 (定格) 給 logo 卡
    fc.append(f"{lv}tpad=stop_mode=clone:stop_duration={END}[vb]")
    fc.append(f"{la}apad,atrim=0:{TOTAL},afade=t=out:st={TOTAL-1.5}:d=1.5[ab]")
    base = os.path.join(tmp, "base.mp4")
    print("串接 + 轉場…")
    run(["ffmpeg", "-y", *inputs, "-filter_complex", ";".join(fc), "-map", "[vb]", "-map", "[ab]",
         "-t", str(TOTAL), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", base])

    # 文字動效層 (逐格 PNG -> pipe)
    print("產生文字動效層…")
    ov = Overlay(starts, seg)
    ovf = os.path.join(tmp, "overlay.mov")
    p = subprocess.Popen(["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", str(FPS),
                          "-i", "-", "-c:v", "qtrle", ovf], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    for f in range(int(TOTAL * FPS)):
        p.stdin.write(ov.frame(f / FPS).tobytes())
        if f % 150 == 0: print(f"  {f/FPS:.0f}s")
    p.stdin.close(); p.wait()

    # 合成
    print("合成輸出…")
    cmd = ["ffmpeg", "-y", "-i", base, "-i", ovf]
    if a.music:
        cmd += ["-stream_loop", "-1", "-i", a.music]
        audio = (f";[0:a]volume=0.35[o];[2:a]atrim=0:{TOTAL},volume=0.9[m];"
                 f"[o][m]amix=inputs=2:duration=first,afade=t=in:d=0.5,afade=t=out:st={TOTAL-2}:d=2[aout]")
    else:
        audio = ";[0:a]anull[aout]"
    cmd += ["-filter_complex", "[0:v][1:v]overlay=format=auto,format=yuv420p[vout]" + audio,
            "-map", "[vout]", "-map", "[aout]", "-t", str(TOTAL), "-r", str(FPS),
            "-c:v", "libx264", "-profile:v", "high", "-preset", "slow", "-crf", "19", "-maxrate", "12M",
            "-bufsize", "24M", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", a.out]
    run(cmd)
    print("完成 →", a.out)


if __name__ == "__main__":
    main()
