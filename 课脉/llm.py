"""课脉 联网 AI 模块

设计原则：
- 可选：没配 API Key 时，全部功能照常用（退回纯本地检索），绝不报错
- 兼容：任何 OpenAI 格式的接口都能填（智谱 / 硅基流动 / DeepSeek / 自建）
- 守规矩：解读只能基于检索到的本地材料，提示词里写死"不准补充外部知识"
"""
import json, re, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CFG_FILE = ROOT / "data" / "config.json"

PRESETS = {
    "zhipu": {"label": "智谱 GLM（免费 glm-4-flash）",
              "base": "https://open.bigmodel.cn/api/paas/v4",
              "model": "glm-4-flash",
              "apply": "https://open.bigmodel.cn/"},
    "siliconflow": {"label": "硅基流动（送免费额度）",
                    "base": "https://api.siliconflow.cn/v1",
                    "model": "Qwen/Qwen2.5-7B-Instruct",
                    "apply": "https://cloud.siliconflow.cn/"},
    "custom": {"label": "自定义（任何 OpenAI 格式接口）",
               "base": "", "model": "", "apply": ""},
}

DEFAULT = {"enabled": False, "provider": "zhipu", "base": "", "model": "", "key": "", "timeout": 25}


def load_cfg():
    try:
        c = json.loads(CFG_FILE.read_text("utf-8"))
    except Exception:
        c = {}
    cfg = dict(DEFAULT)
    cfg.update(c)
    p = PRESETS.get(cfg.get("provider"), PRESETS["zhipu"])
    if not cfg.get("base"):
        cfg["base"] = p["base"]
    if not cfg.get("model"):
        cfg["model"] = p["model"]
    return cfg


def save_cfg(d):
    cur = load_cfg()
    for k in ("enabled", "provider", "base", "model", "timeout"):
        if k in d:
            cur[k] = d[k]
    # key 为空字符串表示"不修改"，用 __clear__ 表示清空
    k = d.get("key")
    if k == "__clear__":
        cur["key"] = ""
    elif k:
        cur["key"] = k.strip()
    CFG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CFG_FILE.write_text(json.dumps(cur, ensure_ascii=False, indent=1), "utf-8")
    return cur


def masked():
    """给前端看的状态，绝不回显完整 Key"""
    c = load_cfg()
    k = c.get("key") or ""
    return {"enabled": bool(c["enabled"] and k), "provider": c["provider"],
            "base": c["base"], "model": c["model"],
            "key_set": bool(k), "key_hint": (k[:4] + "****" + k[-4:]) if len(k) > 10 else ("****" if k else ""),
            "presets": PRESETS}


def ready():
    c = load_cfg()
    return bool(c.get("enabled") and c.get("key") and c.get("base") and c.get("model"))


def chat(messages, temperature=0.3, max_tokens=700, cfg=None):
    """返回 (文本, 错误)。任何异常都不抛出，交由调用方降级"""
    c = cfg or load_cfg()
    if not (c.get("key") and c.get("base") and c.get("model")):
        return None, "未配置"
    url = c["base"].rstrip("/") + "/chat/completions"
    body = json.dumps({"model": c["model"], "messages": messages,
                       "temperature": temperature, "max_tokens": max_tokens,
                       "stream": False}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, body, {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + c["key"]})
    try:
        with urllib.request.urlopen(req, timeout=int(c.get("timeout") or 25)) as r:
            d = json.loads(r.read())
        return d["choices"][0]["message"]["content"].strip(), None
    except urllib.error.HTTPError as e:
        code = e.code
        hint = {401: "API Key 无效", 403: "没有权限或模型不可用",
                404: "接口地址或模型名不对", 429: "调用太频繁（免费额度限流），等几秒再试"}.get(code)
        return None, hint or f"接口返回 HTTP {code}"
    except urllib.error.URLError as e:
        return None, f"连不上网络：{e.reason}"
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def test():
    t, err = chat([{"role": "user", "content": "回复两个字：可用"}], max_tokens=16)
    return {"ok": bool(t), "reply": t, "msg": err}


# ---------- 用途一：分析提问 ----------
ANALYZE_SYS = """你是检索助手。把学生的口语化提问拆解成便于本地全文检索的要素。
只输出 JSON，不要任何解释文字，格式：
{"intent":"一句话重述学生真正想问什么（20字内）",
 "keywords":["用于检索的核心术语，3-6个，必须是学科名词，不要动词和疑问词"],
 "type":"概念/计算/对比/应用 四选一",
 "subject_hint":"你推测的学科名，不确定填空字符串"}"""


def analyze(question, subjects):
    txt, err = chat([
        {"role": "system", "content": ANALYZE_SYS},
        {"role": "user", "content": f"已有科目：{'、'.join(subjects)}\n学生提问：{question}"}
    ], temperature=0.1, max_tokens=300)
    if not txt:
        return None, err
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        return None, "返回格式异常"
    try:
        d = json.loads(m.group())
    except Exception:
        return None, "返回格式异常"
    d["keywords"] = [str(k) for k in (d.get("keywords") or [])][:6]
    return d, None


# ---------- 用途二：基于本地材料解读 ----------
EXPLAIN_SYS = """你是学生的课程助教。严格遵守下面三条，违反即为错误回答：
1. 只能使用【材料】里的内容作答，绝对不许补充材料之外的知识、公式、例子或数据。
2. 材料不足以回答时，直接说"材料里只讲到这些"，不要自行补全。
3. 不写开场白，不复述问题。先用2-4句话讲清楚，再用一行指出最该注意的点。
总字数控制在160字以内，用中文。"""


def explain(question, hits):
    if not hits:
        return None, "无材料"
    mat = "\n".join(f"[{i}] 来自《{h['name']}》{h.get('where','')}：{h['text']}"
                    for i, h in enumerate(hits, 1))
    txt, err = chat([
        {"role": "system", "content": EXPLAIN_SYS},
        {"role": "user", "content": f"【材料】\n{mat}\n\n【学生的问题】{question}"}
    ], temperature=0.2, max_tokens=500)
    return txt, err
