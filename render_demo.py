"""Create an edited video from actual recorded demo results (not a screen capture)."""
from pathlib import Path
import json
import subprocess
import textwrap
import sys
from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg

ROOT = Path(__file__).parent
data = json.loads((ROOT / "demo-run.json").read_text(encoding="utf-8"))
FONT_ROOT = Path("C:/Windows/Fonts")
regular = ImageFont.truetype(str(FONT_ROOT / "segoeui.ttf"), 27)
small = ImageFont.truetype(str(FONT_ROOT / "segoeui.ttf"), 21)
title_font = ImageFont.truetype(str(FONT_ROOT / "segoeuib.ttf"), 43)
mono = ImageFont.truetype(str(FONT_ROOT / "consola.ttf"), 23)


def frame(title, explanation, lines, index):
    im = Image.new("RGB", (1280, 720), "#101B2C")
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 1280, 8), fill="#31D6B5")
    d.text((54, 33), "FLAG RECEIPT  /  TOGGLE WARS 2026", font=small, fill="#31D6B5")
    d.text((54, 89), title, font=title_font, fill="white")
    y = 159
    for line in textwrap.wrap(explanation, width=82):
        d.text((54, y), line, font=regular, fill="#DCE7F5")
        y += 38
    d.rounded_rectangle((54, 268, 1226, 603), radius=14, fill="#192B42", outline="#365170", width=2)
    y = 292
    for line in lines:
        for wrapped in textwrap.wrap(line, width=86, replace_whitespace=False) or [""]:
            d.text((78, y), wrapped, font=mono, fill="#EAF3FD")
            y += 33
    d.text((54, 634), "Official CLI v2.0.0 + synthetic loopback API fixture", font=small, fill="#31D6B5")
    d.text((54, 666), "Edited recorded results. No live cloud or production traffic.", font=small, fill="#B5C8DE")
    d.text((1178, 666), f"{index}/9", font=small, fill="#B5C8DE")
    return im


frames = [frame("Review. Change. Verify. Restore.",
    "One flag toggle should leave enough evidence to undo it without erasing someone else's work.",
    ["Agent Skill + Python helper", "No Python runtime dependencies", "Explicit target, short-lived plan, retained write intent", "Demonstration: actual CLI commands; synthetic approvals", "18 automated integration tests passed"], 1)]
for i, scene in enumerate(data["scenes"], 2):
    out = scene["output"]
    lines = ["$ receipt.py " + scene["command"][0], f"Exit code: {scene['exit_code']}  |  actual PATCH total: {scene['patches_total']}"]
    if "error" in out:
        lines += ["", out["error"]]
    else:
        result = out["result"]
        if "sha256" in result:
            p = result["plan"]
            lines += [f"Project: {p['context']['project']}  |  feature: {p['context']['feature']}",
                      f"Feature ID: {p['before']['feature_id']}  |  TTL: 900 seconds",
                      f"Enabled: {p['before']['enabled']} -> {p['after']['enabled']}",
                      "Reviewed SHA-256 prefix: " + result["sha256"][:24]]
        else:
            lines += ["Status: " + result["status"], "Observed enabled: " + str(result["observed"]["enabled"]),
                      "Value retained: " + result["observed"]["value"]]
        lines += [f"CLI calls: {out['cli_calls']}  |  stdout bytes: {out['cli_stdout_bytes']}"]
    frames.append(frame(scene["title"], scene["explanation"], lines, i))
frames.append(frame("Small output. Explicit limits.",
    "The skill coordinates the complete job, with a review point and evidence after every write.",
    ["Commands: environment get / api + --jq / flag update", "Unknown overrides are refused, not treated as zero.",
     "No compare-and-set: concurrent writes remain a risk.", "No cloud deployment or fresh-agent evaluation claimed.",
     "CLI bytes are measured; model token usage is unavailable.", "Source, tests, raw demo output and skill: MIT licensed."], 9))

out = ROOT / "flag-receipt-demo.mp4"
proc = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
    "-s", "1280x720", "-pix_fmt", "rgb24", "-r", "10", "-i", "-", "-an", "-c:v", "libx264",
    "-pix_fmt", "yuv420p", "-crf", "19", "-movflags", "+faststart", str(out)],
    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
for im in frames:
    for _ in range(100):
        proc.stdin.write(im.tobytes())
proc.stdin.close()
err = proc.stderr.read()
if proc.wait() != 0:
    raise RuntimeError(err.decode(errors="replace"))
frames[0].save(ROOT / "demo-preview.png")
frames[4].save(ROOT / "demo-drift-frame.png")
print(json.dumps({"video": str(out), "seconds": 90, "bytes": out.stat().st_size}))
