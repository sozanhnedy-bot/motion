#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
نظام الموشن جرافيك — render.py
يقرأ spec.txt + images/ وينتج out/vertical.mp4 و out/horizontal.mp4 بنفس الستايل دايماً.

    python3 render.py                 # الاتنين
    python3 render.py --only vertical
    python3 render.py --frames        # يحفظ فريمات للمراجعة في build/frames/
"""
import argparse, os, re, shutil, subprocess, sys, unicodedata
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = Path(__file__).resolve().parent
SPEC = ROOT / "spec.txt"
BUILD = ROOT / "build"
OUT = ROOT / "out"

# ---------------------------------------------------------------- الستايل الثابت
ACCENT = (232, 195, 106)        # ذهبي
TEXT = (255, 255, 255)
CREDIT_C = (185, 194, 204)
FOOTER_C = (138, 148, 160)
BG_A = (14, 18, 22)
BG_B = (28, 40, 52)

LAYOUTS = {
    "vertical": dict(w=1080, h=1920, margin=96, safe_top=200, safe_bottom=280,
                     kicker=36, title=68, body=54, credit=33, footer=28, lh=1.52),
    "horizontal": dict(w=1920, h=1080, margin=150, safe_top=90, safe_bottom=140,
                       kicker=32, title=64, body=52, credit=32, footer=26, lh=1.5),
}

KEYS = {
    "image": "image", "صورة": "image",
    "duration": "duration", "مدة": "duration",
    "title": "title", "عنوان": "title",
    "body": "body", "نص": "body",
    "credit": "credit", "مصدر": "credit",
    "kicker": "kicker", "شارة": "kicker",
    "footer": "footer", "توقيع": "footer",
    "cover": "cover", "غلاف": "cover",
    "cover_duration": "cover_duration", "مدة_الغلاف": "cover_duration",
    "crossfade": "crossfade", "انتقال": "crossfade",
    "fps": "fps", "معدل": "fps",
    "name": "name", "اسم": "name",
    "number": "number", "رقم": "number",
    "unit": "unit", "وحدة": "unit",
    "number_from": "number_from", "رقم_من": "number_from",
}

AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def textdir(s):
    """اتجاه السطر: عربي لو فيه حروف عربي، وإلا لاتيني."""
    return "rtl" if re.search(r"[\u0600-\u06FF]", s or "") else "ltr"


def ar(n):
    return str(n).translate(AR_DIGITS)


def die(msg):
    print("خطأ: " + msg, file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- قراءة spec.txt
def parse_spec(path):
    if not path.exists():
        die("مش لاقي الملف spec.txt جنب render.py")
    raw = path.read_text(encoding="utf-8-sig").splitlines()
    blocks, cur = [], []
    for line in raw:
        if line.strip() in ("---", "***"):
            blocks.append(cur); cur = []
        else:
            cur.append(line)
    blocks.append(cur)

    def read_block(lines):
        data, key = {}, None
        for line in lines:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            m = re.match(r"^([^\s:：]{1,20})\s*[:：]\s*(.*)$", s)
            if m and m.group(1).strip().lower() in KEYS or (m and m.group(1).strip() in KEYS):
                key = KEYS.get(m.group(1).strip().lower(), KEYS.get(m.group(1).strip()))
                data.setdefault(key, "")
                data[key] = (data[key] + " " + m.group(2)).strip() if data[key] else m.group(2).strip()
            elif key:
                data[key] = (data[key] + " " + s).strip()
            else:
                die("سطر مش مفهوم في spec.txt: " + s[:60])
        return data

    settings = read_block(blocks[0])
    cards = []
    for b in blocks[1:]:
        c = read_block(b)
        if any(v for k, v in c.items() if k != "name"):
            cards.append(c)
    if not cards:
        die("spec.txt مفيهوش ولا كارت. كل كارت بينفصل عن اللي بعده بسطر فيه ---")
    return settings, cards


def num(d, k, default, cast=float):
    v = d.get(k)
    if v in (None, ""):
        return default
    try:
        return cast(v)
    except ValueError:
        die("القيمة بتاعة %s لازم تكون رقم، لقيت: %s" % (k, v))


# ---------------------------------------------------------------- الخط + الحروف
def load_font(size, weight="Regular"):
    for p in (ROOT / "fonts" / "NotoSansArabic.ttf",
              Path("/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf")):
        if p.exists():
            f = ImageFont.truetype(str(p), size)
            try:
                f.set_variation_by_name(weight)
            except Exception:
                pass
            return f
    die("مش لاقي خط Noto Sans Arabic في fonts/ — نزّله من الرابط اللي في README")


_notdef_cache = {}


def _mask(font, ch):
    img = Image.new("L", (font.size * 3, font.size * 3), 0)
    ImageDraw.Draw(img).text((font.size, font.size), ch, font=font, fill=255)
    return img.tobytes()


def check_glyphs(text, font):
    """مافيش مربعات فاضية: أي حرف مش موجود في الخط بيوقف البناء برسالة واضحة."""
    key = font.size
    if key not in _notdef_cache:
        _notdef_cache[key] = _mask(font, "\U0010FFFD")
    missing = []
    for ch in set(text):
        if ch.isspace():
            continue
        if unicodedata.category(ch) in ("Cc", "Cf"):
            continue
        if _mask(font, ch) == _notdef_cache[key]:
            missing.append(ch)
    if missing:
        die("الحروف دي مش موجودة في الخط وهتطلع مربعات: " +
            " ".join("%s (U+%04X)" % (c, ord(c)) for c in sorted(missing)))


def wrap(text, font, maxw):
    d = ImageDraw.Draw(Image.new("L", (8, 8)))
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if d.textlength(trial, font=font, direction="rtl", language="ar") <= maxw or not cur:
            cur = trial
        else:
            lines.append(cur); cur = w
    if cur:
        lines.append(cur)
    return lines


# ---------------------------------------------------------------- الخلفية
def cover_crop(img, w, h):
    s = max(w / img.width, h / img.height)
    img = img.resize((max(w, int(img.width * s + 0.5)), max(h, int(img.height * s + 0.5))), Image.LANCZOS)
    x = (img.width - w) // 2
    y = (img.height - h) // 2
    return img.crop((x, y, x + w, y + h))


def background(spec_img, w, h, scrim_from=None):
    if spec_img and Path(spec_img).exists():
        bg = cover_crop(Image.open(spec_img).convert("RGB"), w, h)
        bg = Image.blend(bg, Image.new("RGB", (w, h), (0, 0, 0)), 0.12)
    else:
        bg = Image.new("RGB", (w, h), BG_A)
        d = ImageDraw.Draw(bg)
        for y in range(h):
            t = y / max(1, h - 1)
            d.line([(0, y), (w, y)], fill=tuple(int(BG_A[i] + (BG_B[i] - BG_A[i]) * t) for i in range(3)))
    # سكرم سفلي: النص يبان على أي صورة، حتى لو بيضاء
    top = scrim_from if scrim_from is not None else int(h * 0.55)
    ramp = max(120, int(h * 0.16))
    scrim = Image.new("L", (1, h), 0)
    px = scrim.load()
    for y in range(h):
        if y <= top - ramp:
            a = 0
        elif y < top:
            a = int(200 * ((y - (top - ramp)) / ramp) ** 1.3)
        else:
            a = min(248, int(200 + 48 * min(1.0, (y - top) / (h * 0.10))))
        px[0, y] = a
    scrim = scrim.resize((w, h))
    bg = Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), bg, scrim)
    # سكرم علوي خفيف للشارة
    top = Image.new("L", (1, h), 0)
    px = top.load()
    for y in range(int(h * 0.34)):
        px[0, y] = int(105 * (1 - y / (h * 0.34)))
    bg = Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), bg, top.resize((w, h)))
    return bg


# ---------------------------------------------------------------- رسم كارت
def draw_card(spec, idx, total, L, out_png, cover=False, cfg=None):
    w, h = L["w"], L["h"]
    m = L["margin"]
    bg = None
    fg = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(fg)
    maxw = w - 2 * m
    bottom = h - L["safe_bottom"]

    if cover:
        bg = background(spec.get("image"), w, h)
        title = cfg.get("title") or spec.get("title") or ""
        ft = load_font(L["title"] + 14, "Bold")
        check_glyphs(title, ft)
        lines = wrap(title, ft, maxw)
        lh = int(ft.size * 1.4)
        y = h // 2 - (len(lines) * lh) // 2
        for ln in lines:
            d.text((w - m, y), ln, font=ft, fill=TEXT, anchor="ra", direction="rtl", language="ar")
            y += lh
        d.rectangle([w - m - 130, y + 26, w - m, y + 34], fill=ACCENT)
        if cfg.get("footer"):
            ff = load_font(L["footer"], "Medium")
            check_glyphs(cfg["footer"], ff)
            d.text((w - m, h - L["safe_bottom"] + 56), cfg["footer"], font=ff, fill=FOOTER_C,
                   anchor="ra", direction=textdir(cfg["footer"]), language="ar")
        bg.convert("RGB").save(out_png[0])
        fg.save(out_png[1])
        return

    kicker = spec.get("kicker", "")
    title = spec.get("title", "")
    body = spec.get("body", "")
    credit = spec.get("credit", "")
    number = spec.get("number", "")
    unit = spec.get("unit", "")

    fk = load_font(L["kicker"], "Medium")
    fb = load_font(L["body"], "Regular")
    fc = load_font(L["credit"], "Regular")

    # النص لازم يدخل فوق التوقيع. لو طويل، حجم الخط يصغر لحد ما يدخل.
    size = L["body"]
    while True:
        fb = load_font(size, "Regular")
        body_lines = wrap(body, fb, maxw) if body else []
        title_lines = []
        ft = load_font(L["title"], "Bold")
        if title:
            title_lines = wrap(title, ft, maxw)
        need = (len(body_lines) * int(size * L["lh"]) + len(title_lines) * int(ft.size * 1.42) +
                (60 if title_lines else 0) + 92 + (46 if kicker else 0))
        if need <= (bottom - L["safe_top"] - 40) or size <= 26:
            break
        size -= 2

    for t, f in ((kicker, fk), (title, ft), (body, fb), (credit, fc)):
        if t:
            check_glyphs(t, f)

    nsize = int(L["title"] * 1.85)
    fnum = load_font(nsize, "Bold") if number else None
    funit = load_font(int(L["title"] * 0.52), "Medium") if unit else None
    if number:
        check_glyphs(ar(int(float(number))), fnum)
    if unit:
        check_glyphs(unit, funit)
    num_h = ((int(nsize * 0.95) + 44) if number else 0) + (int(funit.size * 1.7) if unit else 0)

    block_h = (int(fc.size * 2.7) if credit else 0) + len(body_lines) * int(size * L["lh"])
    block_h += num_h
    if title_lines:
        block_h += 26 + len(title_lines) * int(ft.size * 1.42) + 18
    if kicker:
        block_h += int(fk.size * 1.5)
    bg = background(spec.get("image"), w, h, scrim_from=bottom - block_h)

    y = bottom
    if credit:
        d.text((w - m, y), credit, font=fc, fill=CREDIT_C, anchor="rd", direction="rtl", language="ar")
        y -= int(fc.size * 2.7)
    for ln in reversed(body_lines):
        y -= int(size * L["lh"])
        d.text((w - m, y + int(size * 0.18)), ln, font=fb, fill=TEXT, anchor="ra",
               direction="rtl", language="ar")
    if title_lines:
        y -= 26
        for ln in reversed(title_lines):
            y -= int(ft.size * 1.42)
            d.text((w - m, y + int(ft.size * 0.2)), ln, font=ft, fill=TEXT, anchor="ra",
                   direction="rtl", language="ar")
        y -= 18
    if kicker:
        y -= int(fk.size * 1.5)
        d.text((w - m, y), kicker, font=fk, fill=ACCENT, anchor="ra", direction="rtl", language="ar")

    # الرقم المتحرك: المكان هنا، والقيمة بتترسم فريم فريم في render()
    num_y = None
    if number:
        y -= 44
        if unit:
            y -= int(funit.size * 1.7)
            d.text((w - m, y), unit, font=funit, fill=ACCENT,
                   anchor="ra", direction="rtl", language="ar")
        num_y = y - int(nsize * 0.95)

    # توقيع + عدّاد
    ff = load_font(L["footer"], "Medium")
    if cfg.get("footer"):
        check_glyphs(cfg["footer"], ff)
        d.text((w - m, h - L["safe_bottom"] + 60), cfg["footer"], font=ff, fill=FOOTER_C,
               anchor="ra", direction=textdir(cfg["footer"]), language="ar")
    seg_w, gap, seg_h = 30, 8, 6
    x = m
    yb = h - L["safe_bottom"] + 56
    for i in range(total):
        col = ACCENT if i == idx else (255, 255, 255, 70)
        d.rectangle([x, yb, x + seg_w, yb + seg_h], fill=col)
        x += seg_w + gap
    fn = load_font(L["footer"], "Regular")
    d.text((m + total * (seg_w + gap) + 14, yb - 12), ar(idx + 1) + " / " + ar(total),
           font=fn, fill=FOOTER_C, anchor="la", direction="ltr")

    bg.convert("RGB").save(out_png[0], quality=95)
    fg.save(out_png[1])
    if number:
        return dict(value=float(number), start=float(spec.get("number_from") or 0),
                    size=nsize, y=num_y, baseline=num_y + int(nsize * 0.80), margin=m, w=w)


# ---------------------------------------------------------------- ffmpeg
def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        die("ffmpeg فشل:\n" + (r.stderr or "")[-1500:])


def clip(bg, fg, dur, L, fps, out):
    w, h = L["w"], L["h"]
    w2, h2 = w * 2, h * 2
    z = "min(1.0+%.6f*on,1.06)" % (0.06 / max(1.0, dur * fps))
    run(["ffmpeg", "-y", "-loop", "1", "-framerate", str(fps), "-t", "%.3f" % dur, "-i", str(bg),
         "-loop", "1", "-framerate", str(fps), "-t", "%.3f" % dur, "-i", str(fg),
         "-filter_complex",
         "[0:v]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
         "zoompan=z='%s':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=%dx%d:fps=%d,"
         "setsar=1[b];[b][1:v]overlay=0:0:format=auto,format=yuv420p[v]" % (w2, h2, w2, h2, z, w, h, fps),
         "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-pix_fmt", "yuv420p", "-r", str(fps), str(out)])


def clip_number(bg, pattern, dur, L, fps, out):
    """زي clip() لكن الطبقة العلوية سلسلة فريمات، وآخر فريم بيثبت لآخر الكارت."""
    w, h = L["w"], L["h"]
    w2, h2 = w * 2, h * 2
    z = "min(1.0+%.6f*on,1.06)" % (0.06 / max(1.0, dur * fps))
    run(["ffmpeg", "-y", "-loop", "1", "-framerate", str(fps), "-t", "%.3f" % dur, "-i", str(bg),
         "-framerate", str(fps), "-i", str(pattern),
         "-filter_complex",
         "[0:v]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
         "zoompan=z='%s':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=%dx%d:fps=%d,"
         "setsar=1[b];[b][1:v]overlay=0:0:format=auto:eof_action=repeat,format=yuv420p[v]" % (w2, h2, w2, h2, z, w, h, fps),
         "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-pix_fmt", "yuv420p", "-r", str(fps), str(out)])


def paste_number(img, text, font, x_right, y_baseline):
    """يلزق الرقم محاذي لليمين وبقاعدة واحدة، بالحبر نفسه مش بصندوق الخط."""
    tmp = Image.new("RGBA", (font.size * (len(text) + 2), font.size * 3), (0, 0, 0, 0))
    ImageDraw.Draw(tmp).text((font.size, font.size), text, font=font, fill=TEXT,
                             anchor="la", direction="ltr")
    bb = tmp.getbbox()
    if not bb:
        return
    tmp = tmp.crop(bb)
    img.alpha_composite(tmp, (int(x_right - tmp.width), int(y_baseline - tmp.height)))


def number_frames(fg_png, meta, dur, fps, wd, prefix):
    """يولّد فريمات الطبقة العلوية والرقم بيعدّ من الصفر للقيمة."""
    fg = Image.open(fg_png).convert("RGBA")
    font = load_font(meta["size"], "Bold")
    n = max(2, min(int(round(1.15 * fps)), int(dur * fps)))
    lead = int(round(0.45 * fps))          # ثبات قصير الأول، عشان العدّ ما يقعش تحت الانتقال
    for i in range(lead + n):
        t = 0.0 if i < lead else (i - lead + 1) / n
        e = 1 - (1 - t) ** 2.2
        v = int(round(meta["start"] + (meta["value"] - meta["start"]) * e))
        img = fg.copy()
        paste_number(img, ar(v), font, meta["w"] - meta["margin"], meta["baseline"])
        img.save(wd / ("%s%03d.png" % (prefix, i)))
    return wd / (prefix + "%03d.png"), lead + n


def concat(clips, durs, xf, out):
    args, flt = ["ffmpeg", "-y"], []
    for c in clips:
        args += ["-i", str(c)]
    for i, c in enumerate(clips):
        flt.append("[%d:v]settb=AVTB,fps=30[v%d]" % (i, i))
    prev, off = "v0", 0.0
    for i in range(1, len(clips)):
        off += durs[i - 1] - xf
        lab = "x%d" % i
        flt.append("[%s][v%d]xfade=transition=fade:duration=%.3f:offset=%.3f[%s]" % (prev, i, xf, off, lab))
        prev = lab
    args += ["-filter_complex", ";".join(flt), "-map", "[" + prev + "]", "-an",
             "-c:v", "libx264", "-preset", "medium", "-crf", "23", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", str(out)]
    run(args)


# ---------------------------------------------------------------- main
def render(aspect, settings, cards):
    L = LAYOUTS[aspect]
    fps = int(num(settings, "fps", 30))
    xf = num(settings, "crossfade", 0.5)
    wd = BUILD / aspect
    wd.mkdir(parents=True, exist_ok=True)
    seq, durs = [], []

    if str(settings.get("cover", "on")).lower() not in ("off", "no", "0", "لأ", "لا"):
        bg, fg = wd / "cover_bg.png", wd / "cover_fg.png"
        draw_card(settings, 0, len(cards), L, (bg, fg), cover=True, cfg=settings)
        d = num(settings, "cover_duration", 3.0)
        c = wd / "cover.mp4"
        clip(bg, fg, d, L, fps, c); seq.append(c); durs.append(d)

    for i, card in enumerate(cards):
        if not card.get("credit") and card.get("body"):
            die("الكارت %d مفيهوش سطر مصدر. كل كارت لازم يكون معاه مصدره (credit:)." % (i + 1))
        img = card.get("image")
        if img:
            ip = Path(img) if Path(img).is_absolute() else (ROOT / img)
            if not ip.exists():
                die("الكارت %d بيشاور على صورة مش موجودة: %s" % (i + 1, img))
            img = str(ip)
        bg, fg = wd / ("c%02d_bg.png" % i), wd / ("c%02d_fg.png" % i)
        meta = draw_card({**card, "image": img}, i, len(cards), L, (bg, fg), cfg=settings)
        d = num(card, "duration", 6.0)
        c = wd / ("c%02d.mp4" % i)
        if meta:
            pat, nfr = number_frames(fg, meta, d, fps, wd, "c%02d_n" % i)
            print("  رقم %s: %d فريم" % (ar(int(meta["value"])), nfr))
            clip_number(bg, pat, d, L, fps, c)
        else:
            clip(bg, fg, d, L, fps, c)
        seq.append(c); durs.append(d)

    out = OUT / ("%s.mp4" % aspect)
    concat(seq, durs, xf, out)
    print("تم: %s  (%.1f ثانية)" % (out, sum(durs) - xf * (len(durs) - 1)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["vertical", "horizontal"])
    ap.add_argument("--frames", action="store_true", help="حفظ فريمات للمراجعة")
    a = ap.parse_args()
    if not shutil.which("ffmpeg"):
        die("ffmpeg مش متسطب")
    OUT.mkdir(exist_ok=True)
    settings, cards = parse_spec(SPEC)
    for aspect in ([a.only] if a.only else ["vertical", "horizontal"]):
        render(aspect, settings, cards)


if __name__ == "__main__":
    main()
