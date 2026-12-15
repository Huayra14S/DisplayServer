import json
import os

from PIL import Image, ImageEnhance, ImageFilter, ImageOps, ImageSequence

# ==========================
# CONFIGURATION / RAMPS
# ==========================

RAMPS = {
    "classic": " .:-=+*#%@",
    "shaded": " ░▒▓█",
    "bold": " .:+*#@",
    "blocks": " .oO0#",
    "binary": " #",
    "detailed": " .'`^\",:;Il!i><~+_-?][}{1)(|\\/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$",
}

DEFAULT_OPTIONS = {
    "width": 160,
    "contrast": 0.8,
    "brightness": 1.0,
    "black_threshold": 45,
    "char_ratio": 0.45,
    "invert": False,
    "edge_mode": False,
    "ramp": "classic",
    "ramp_shift": 0,
}


def normalize_options(opts=None):
    opts = opts or {}
    ramp_key = str(opts.get("ramp", DEFAULT_OPTIONS["ramp"]))
    if ramp_key not in RAMPS:
        ramp_key = "classic"

    return {
        "width": max(20, min(1000, int(opts.get("width", DEFAULT_OPTIONS["width"])))),
        "contrast": max(0.1, min(4.0, float(opts.get("contrast", DEFAULT_OPTIONS["contrast"])))),
        "brightness": max(0.1, min(3.0, float(opts.get("brightness", DEFAULT_OPTIONS["brightness"])))),
        "black_threshold": max(0, min(240, int(opts.get("black_threshold", DEFAULT_OPTIONS["black_threshold"])))),
        "char_ratio": max(0.2, min(1.0, float(opts.get("char_ratio", DEFAULT_OPTIONS["char_ratio"])))),
        "invert": bool(opts.get("invert", DEFAULT_OPTIONS["invert"])),
        "edge_mode": bool(opts.get("edge_mode", DEFAULT_OPTIONS["edge_mode"])),
        "ramp": ramp_key,
        "ramp_shift": max(-20, min(20, int(opts.get("ramp_shift", DEFAULT_OPTIONS["ramp_shift"])))),
    }


# ==========================
# PIXELS -> ASCII
# ==========================

def image_to_ascii_lines(
    image,
    width=160,
    contrast=0.8,
    brightness=1.0,
    black_threshold=45,
    char_ratio=0.45,
    invert=False,
    edge_mode=False,
    ramp="classic",
    ramp_shift=0,
):
    if image.mode == "RGBA":
        background = Image.new("RGBA", image.size, (0, 0, 0, 255))
        background.alpha_composite(image)
        image = background.convert("RGB")
    else:
        image = image.convert("RGB")

    ratio = image.height / max(1, image.width)
    height = max(1, int(width * ratio * char_ratio))

    image = image.resize((width, height), Image.Resampling.LANCZOS)

    if edge_mode:
        image = image.convert("L").filter(ImageFilter.FIND_EDGES).convert("RGB")

    if invert:
        image = ImageOps.invert(image)

    image = ImageEnhance.Contrast(image).enhance(contrast)
    image = ImageEnhance.Brightness(image).enhance(brightness)

    ascii_chars = RAMPS.get(ramp, RAMPS["classic"])
    ramp_len = len(ascii_chars) - 1
    has_leading_space = ascii_chars.startswith(" ")
    pixels = image.getdata()

    ascii_image = []
    for r, g, b in pixels:
        if r < black_threshold and g < black_threshold and b < black_threshold:
            ascii_image.append(" ")
            continue

        gray = int(0.299 * r + 0.587 * g + 0.114 * b)
        if has_leading_space and ramp_len > 1:
            index = 1 + int(gray * (ramp_len - 1) / 255)
        else:
            index = int(gray * ramp_len / 255)

        # Apply exact character ramp shift
        index = max(0, min(ramp_len, index + ramp_shift))
        ascii_image.append(ascii_chars[index])

    joined = "".join(ascii_image)
    lines = [joined[i : i + width] for i in range(0, len(joined), width)]

    while lines and not lines[0].strip():
        lines.pop(0)

    while lines and not lines[-1].strip():
        lines.pop()

    max_length = 0
    for line in lines:
        length = len(line.rstrip())
        if length > max_length:
            max_length = length

    return [line[:max_length] for line in lines]


# ==========================
# FAST SINGLE-FRAME PREVIEW
# ==========================

def preview_ascii_frame(path, options=None):
    opts = normalize_options(options)
    with Image.open(path) as img:
        img.seek(0)
        frame = img.convert("RGBA")
        lines = image_to_ascii_lines(
            frame,
            width=opts["width"],
            contrast=opts["contrast"],
            brightness=opts["brightness"],
            black_threshold=opts["black_threshold"],
            char_ratio=opts["char_ratio"],
            invert=opts["invert"],
            edge_mode=opts["edge_mode"],
            ramp=opts["ramp"],
            ramp_shift=opts["ramp_shift"],
        )
    return {
        "width": opts["width"],
        "height": len(lines),
        "ascii": lines,
        "options": opts,
    }


# ==========================
# STATIC IMAGE
# ==========================

def compile_image(path, width=160, options=None):
    opts = normalize_options({"width": width, **(options or {})})
    with Image.open(path) as img:
        lines = image_to_ascii_lines(
            img,
            width=opts["width"],
            contrast=opts["contrast"],
            brightness=opts["brightness"],
            black_threshold=opts["black_threshold"],
            char_ratio=opts["char_ratio"],
            invert=opts["invert"],
            edge_mode=opts["edge_mode"],
            ramp=opts["ramp"],
            ramp_shift=opts["ramp_shift"],
        )

    return {
        "type": "image",
        "width": opts["width"],
        "height": len(lines),
        "ascii": lines,
        "options": opts,
    }


# ==========================
# GIF
# ==========================

def compile_gif(path, width=160, options=None):
    opts = normalize_options({"width": width, **(options or {})})
    with Image.open(path) as gif:
        fps = 10
        if "duration" in gif.info:
            duration = gif.info["duration"]
            if duration > 0:
                fps = round(1000 / duration)

        frames = []
        for frame in ImageSequence.Iterator(gif):
            frame = frame.convert("RGBA")
            lines = image_to_ascii_lines(
                frame,
                width=opts["width"],
                contrast=opts["contrast"],
                brightness=opts["brightness"],
                black_threshold=opts["black_threshold"],
                char_ratio=opts["char_ratio"],
                invert=opts["invert"],
                edge_mode=opts["edge_mode"],
                ramp=opts["ramp"],
                ramp_shift=opts["ramp_shift"],
            )
            frames.append(lines)

    return {
        "type": "gif",
        "width": opts["width"],
        "height": len(frames[0]) if frames else 0,
        "fps": fps,
        "frames": frames,
        "options": opts,
    }


# ==========================
# CACHE / SAVE / LOAD
# ==========================

def save_ascii(media_path, output_folder="ascii", width=160, options=None):
    os.makedirs(output_folder, exist_ok=True)
    filename = os.path.basename(media_path)
    name, ext = os.path.splitext(filename)
    ext = ext.lower()

    temp_output = os.path.join(output_folder, name + ".tmp")
    final_output = os.path.join(output_folder, name + ".json")

    if ext == ".gif":
        data = compile_gif(media_path, width=width, options=options)
    elif ext in [".png", ".jpg", ".jpeg", ".bmp", ".webp"]:
        data = compile_image(media_path, width=width, options=options)
    else:
        raise ValueError(f"Unsupported file: {ext}")

    with open(temp_output, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)

    os.replace(temp_output, final_output)
    return data


def load_ascii(name, folder="ascii"):
    path = os.path.join(folder, name + ".json")
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def delete_ascii(name, folder="ascii"):
    path = os.path.join(folder, name + ".json")
    if os.path.exists(path):
        os.remove(path)


def rebuild_cache(media_folder="media", ascii_folder="ascii", width=160):
    os.makedirs(ascii_folder, exist_ok=True)
    playlist = []

    for file in sorted(os.listdir(media_folder)):
        path = os.path.join(media_folder, file)
        if not os.path.isfile(path):
            continue
        name, _ = os.path.splitext(file)
        json_file = os.path.join(ascii_folder, name + ".json")
        if os.path.exists(json_file):
            playlist.append(name)

    with open(os.path.join(ascii_folder, "playlist.json"), "w", encoding="utf-8") as f:
        json.dump(playlist, f, ensure_ascii=False, indent=4)

    return playlist


def load_playlist(folder="ascii"):
    path = os.path.join(folder, "playlist.json")
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    rebuild_cache()
    print("ASCII cache rebuilt.")