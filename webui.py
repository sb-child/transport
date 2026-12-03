import base64
import datetime
import io
import os
import random
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from PIL import Image, ImageDraw, ImageFont, ImageOps
import qrcode

BASE_DIR = Path(__file__).resolve().parent
app = Flask(__name__, template_folder=str(BASE_DIR / "templates"))


def normalize_eth_addr(eth_input: str) -> tuple[str, bool]:
    """Normalize a 40/42-char hex address or generate a random one."""
    cleaned = (eth_input or "").strip()
    hex_chars = set("0123456789abcdefABCDEF")
    if (cleaned.startswith("0x") or cleaned.startswith("0X")) and len(cleaned) == 42 and all(c in hex_chars for c in cleaned[2:]):
        return "0x" + cleaned[2:].upper(), False
    if len(cleaned) == 40 and all(c in hex_chars for c in cleaned):
        return "0x" + cleaned.upper(), False
    random_addr = "0x" + "".join(random.choices("ABCDEF1234567890", k=40))
    return random_addr, True


def format_passport_date(date_str: str, fallback_today: bool = False) -> str:
    """Parse YYYY-MM-DD or YYYY.M.D into 'YYYY / MM MMM / DD'."""
    raw = (date_str or "").strip()
    if not raw and fallback_today:
        return datetime.datetime.now().strftime("%Y / %m %b / %d").upper()
    for fmt in ("%Y-%m-%d", "%Y.%m.%d", "%Y/%m/%d"):
        try:
            dt = datetime.datetime.strptime(raw, fmt)
            return dt.strftime("%Y / %m %b / %d").upper()
        except ValueError:
            continue
    return raw.upper()


def prepare_head_image(head_img: Image.Image, crop_mode: str) -> Image.Image:
    """Resize (and optionally center-crop) the avatar to 356x486 RGBA."""
    target_size = (356, 486)
    head_rgba = ImageOps.exif_transpose(head_img).convert("RGBA")
    if crop_mode == "crop":
        return ImageOps.fit(head_rgba, target_size, method=Image.Resampling.LANCZOS)
    return head_rgba.resize(target_size, Image.Resampling.LANCZOS)


def render_passport(
    name: str,
    eth_addr: str,
    pron: str,
    date_born: str,
    date_issue: str,
    place: str,
    head_img: Image.Image,
    crop_mode: str = "crop",
) -> tuple[bytes, dict]:
    """Render the passport PNG bytes and return metadata."""
    id_1 = "P<TGD" + name.replace(" ", "<")
    if len(id_1) < 44:
        id_1 += "<" * (44 - len(id_1))
    id_2 = eth_addr + "<<"

    qr = qrcode.QRCode(version=1, box_size=4, border=0)
    qr.add_data(eth_addr)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="transparent").convert("RGBA")

    f_number = ImageFont.truetype(str(BASE_DIR / "data-latin.ttf"), size=60)
    f_text = ImageFont.truetype(str(BASE_DIR / "SourceSansPro-Semibold.otf"), size=35)
    f_id = ImageFont.truetype(str(BASE_DIR / "JetBrainsMono-Regular.ttf"), size=50)

    im = Image.open(BASE_DIR / "background.png").convert("RGBA")
    mask = Image.open(BASE_DIR / "mask.png").convert("RGBA")
    head = prepare_head_image(head_img, crop_mode)

    imd = ImageDraw.ImageDraw(im)
    imd.text((1147, 175), eth_addr[2:6] + eth_addr[38:42], font=f_number, fill="#ff9ea8")
    imd.text((500, 292), name, font=f_text, fill="black")
    imd.text((1004, 292), pron, font=f_text, fill="black")
    imd.text((500, 510), date_born, font=f_text, fill="black")
    imd.text((1004, 510), place, font=f_text, fill="black")
    imd.text((500, 615), date_issue, font=f_text, fill="black")
    imd.text((88, 794), id_1, font=f_id, fill="black")
    imd.text((88, 874), id_2, font=f_id, fill="black")

    im.paste(qr_img, (1270, 20), mask=qr_img)
    im.alpha_composite(head, (105, 221))
    im.alpha_composite(mask)

    buf = io.BytesIO()
    im.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    # Also persist to out.png for CLI compatibility
    (BASE_DIR / "out.png").write_bytes(png_bytes)

    return png_bytes, {
        "eth_addr": eth_addr,
        "id_1": id_1,
        "id_2": id_2,
        "date_born": date_born,
        "date_issue": date_issue,
    }


@app.route("/")
def index():
    today = datetime.datetime.now().strftime("%Y-%m-%d")
    return render_template("index.html", today=today)


@app.route("/api/default-head")
def default_head():
    head_bytes = (BASE_DIR / "head.png").read_bytes()
    b64 = base64.b64encode(head_bytes).decode("ascii")
    return jsonify({"image": f"data:image/png;base64,{b64}"})


@app.route("/api/generate", methods=["POST"])
def api_generate():
    name = (request.form.get("name") or "").strip() or "TRANS CITIZEN"
    eth_input = request.form.get("eth_addr") or ""
    eth_addr, was_random = normalize_eth_addr(eth_input)

    pron = (request.form.get("pron") or "").strip() or "ILLA/she"
    date_born = format_passport_date(request.form.get("date_born") or "2022-01-01")
    date_issue = format_passport_date(request.form.get("date_issue") or "", fallback_today=True)
    place = (request.form.get("place") or "").strip() or "CYBERIA"
    crop_mode = request.form.get("crop_mode") or "crop"

    uploaded = request.files.get("head")
    if uploaded and uploaded.filename:
        try:
            head_img = Image.open(uploaded.stream)
            head_img.load()
        except Exception as exc:
            return jsonify({"error": f"无法读取上传的头像图片: {exc}"}), 400
    else:
        head_img = Image.open(BASE_DIR / "head.png")

    png_bytes, meta = render_passport(
        name=name,
        eth_addr=eth_addr,
        pron=pron,
        date_born=date_born,
        date_issue=date_issue,
        place=place,
        head_img=head_img,
        crop_mode=crop_mode,
    )
    meta["was_random_eth"] = was_random
    meta["image"] = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
    return jsonify(meta)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5050"))
    host = os.environ.get("HOST", "0.0.0.0")
    app.run(host=host, port=port, debug=False)
