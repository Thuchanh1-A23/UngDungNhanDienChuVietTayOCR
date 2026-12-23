"""Máy chủ thử nghiệm: giao diện + API thật, nhưng engine OCR được thay bằng bản giả (không cần model)."""
import os
import sys
import time
from unittest import mock

import helpers
from helpers import fake_result

import ai_review
import app as appmod
import input_advisor
import ocr_engine

PROCESSED = helpers.png_bytes()
import base64
PROCESSED = "data:image/png;base64," + base64.b64encode(PROCESSED).decode()
AI_MODE = {"down": False}


AI_STATE = {"calls": 0}


def fake_ai_call(prompt, deadline, images=None):
    """AI giả: trả phán quyết cho MỌI dòng trong khối check. E2E_AI_FAIL=1: lần gọi đầu tiên lỗi (để thử nút thử lại)."""
    import json
    AI_STATE["calls"] += 1
    if os.environ.get("E2E_AI_FAIL") == "1" and AI_STATE["calls"] == 1:
        raise ai_review.AIError("quá tải (giả lập)")
    body = prompt.split("<check>\n")[1].split("\n</check>")[0]
    out = []
    for row in body.splitlines():
        i, _, _, text = row.split("|", 3)
        if text == "Dòng chắc chắn":
            out.append({"i": int(i), "s": "fix", "t": "Dòng chắc chắn.", "k": "punctuation", "r": "thiếu dấu chấm cuối câu", "c": "low"})
        elif text == "Dòng cuối":
            out.append({"i": int(i), "s": "fix", "t": "Dòng cuối cùng", "k": "missing_text", "r": "thiếu chữ", "c": "medium"})
        elif text == "Dòng trùng" and int(i) == 2:
            out.append({"i": int(i), "s": "review", "k": "char_confusion", "r": "có thể nhầm chữ o/0", "c": "low"})
        else:
            out.append({"i": int(i), "s": "ok", "k": "none", "r": "", "c": "high"})
    return json.dumps({"lines": out}, ensure_ascii=False), "STOP", "giả"


CALLS = []


def fake_run_ocr(image, **kw):
    CALLS.append(kw)
    time.sleep(0.7)  # đủ lâu để thử nút "Dừng"
    lines = [("Dòng chắc chắn", 98.0, "green", []), ("Dòng trùng", 80.0, "yellow", []),
             ("Dòng trùng", 60.0, "red", ["tr0ng"]), ("Dòng cuối", 95.0, "green", [])]
    q = {"level": "yellow", "score": 85, "issues": [{"level": "yellow", "label": "Độ tương phản", "message": "Chữ nhạt.", "code": "contrast",
                                                       "suggestion": "Có thể tăng tương phản trước khi nhận diện."}], "metrics": {"width": 900, "height": 700}}
    r = fake_result("\n".join(t for t, *_ in lines), processed_preview=PROCESSED, quality=q,
                    input_advice=input_advisor.build(q, kw.get("enhance", "auto"), True, True), notes=["Đã tăng độ tương phản cục bộ."])
    r["lines"] = [{"id": i, "text": t, "raw": t, "conf": c, "level": lv, "bad": b, "refined": False, "box": [40.0, 30.0 + 60 * i, 400.0, 70.0 + 60 * i],
                   "script": "handwriting" if i == 2 else "printed", "engine": "printed"}
                  for i, (t, c, lv, b) in enumerate(lines)]
    r["script_summary"] = {"printed": 3, "handwriting": 1, "unknown": 0}
    r["handwriting_model"] = False
    r["preprocess_choice"] = {"used": "auto", "compared": False}
    r["image_size"] = [900, 700]
    r["quality_after"] = {"level": "green", "score": 100}
    r["confidence"], r["level"] = 83.2, "yellow"
    return r


if __name__ == "__main__":
    mock.patch.object(ocr_engine, "run_ocr", fake_run_ocr).start()
    import os
    if os.environ.get("E2E_AI") == "on":
        os.environ["GEMINI_API_KEY"] = "fake"
        mock.patch.object(ai_review, "_call", fake_ai_call).start()
    else:
        os.environ.pop("GEMINI_API_KEY", None)
    appmod.app.run(host="127.0.0.1", port=int(sys.argv[1]), threaded=True)
