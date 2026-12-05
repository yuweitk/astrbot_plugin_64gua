#!/usr/bin/env python3
"""用视觉模型把 64 张金钱卦图片转成结构化 JSON。

一次性离线运行，产物 gua_data.json 供插件直接读取，运行时不依赖 AI。
用法: python3 ocr_build.py [并发数]
"""
import base64
import json
import re
import sys
import io
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.request import Request, urlopen

CFG = "/root/AstrBot/data/cmd_config.json"
PLUGIN = Path("/root/AstrBot/data/plugins/astrbot_plugin_64gua")
IMAGE_DIR = PLUGIN / "64gua"
OUT = PLUGIN / "gua_data.json"
MODEL = "Qwen/Qwen3-VL-32B-Instruct"

PROMPT = """这是一张周易六十四卦的图片。请把图中文字准确转成 JSON，只输出 JSON 本体，不要 markdown 代码块，不要解释。

严格按此结构：
{"no":卦序号整数,"name":"卦名如坤为地","symbol":"卦符如坤卦","luck":"吉凶如上上卦",
"xiang":"象曰全文","career":"事业全文","business":"经商全文","fame":"求名全文",
"travel":"外出全文","marriage":"婚恋全文","decision":"决策全文"}

要求：原文完整照抄，不改写不总结不漏字；图中没有的项填 ""。"""


def load_api():
    with io.open(CFG, "r", encoding="utf-8-sig") as f:
        cfg = json.load(f)
    src = next(s for s in cfg["provider_sources"] if s["id"] == "siliconflow")
    return src["api_base"].rstrip("/"), src["key"][0]


def extract_json(text: str):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


def recognize(path: Path, base: str, key: str):
    b64 = base64.b64encode(path.read_bytes()).decode()
    body = {
        "model": MODEL,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": PROMPT},
                {"type": "image_url",
                 "image_url": {"url": "data:image/jpeg;base64," + b64}},
            ],
        }],
        "max_tokens": 1800,
        "temperature": 0.1,
    }
    req = Request(
        base + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + key},
    )
    resp = json.loads(urlopen(req, timeout=180).read())
    text = resp["choices"][0]["message"]["content"]
    return extract_json(text)


def main():
    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    base, key = load_api()

    images = sorted(
        [p for p in IMAGE_DIR.iterdir()
         if p.name.startswith("64gua_") and p.suffix.lower() == ".jpg"],
        key=lambda p: int(re.sub(r"\D", "", p.stem) or 0),
    )
    print(f"共 {len(images)} 张，并发 {workers}")

    result = {}
    if OUT.is_file():
        result = json.loads(OUT.read_text(encoding="utf-8"))
        print(f"已有 {len(result)} 条，跳过已完成项")

    todo = [(i, p) for i, p in enumerate(images, 1)
            if not (str(i) in result and result[str(i)].get("xiang"))]
    print(f"待处理 {len(todo)} 张\n")

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(recognize, p, base, key): (i, p) for i, p in todo}
        for fut in as_completed(futures):
            index, path = futures[fut]
            done += 1
            try:
                parsed = fut.result()
            except Exception as exc:
                print(f"[{done}/{len(todo)}] {path.name} 失败: {exc}")
                continue
            if not parsed:
                print(f"[{done}/{len(todo)}] {path.name} 解析失败")
                continue
            parsed.setdefault("no", index)
            result[str(index)] = parsed
            print(f"[{done}/{len(todo)}] {path.name} -> "
                  f"{parsed.get('name')} / {parsed.get('luck')}")
            OUT.write_text(
                json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
            )

    print(f"\n完成 {len(result)} 条 -> {OUT}")


if __name__ == "__main__":
    main()
