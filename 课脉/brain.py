"""课脉 —— 检索 / 作答 / 概念关联（core 的后半部分）"""
import re
from collections import Counter, defaultdict
from core import (load_index, load_subjects, classify, grams, STOP, CN,
                  CONTRAST, DEFINE, add_history)
import llm


def _score(qg, text):
    tg = Counter(grams(text))
    if not tg:
        return 0.0, 0.0
    hit = sum(min(c, tg.get(g, 0)) for g, c in qg.items())
    distinct = sum(1 for g in qg if tg.get(g))
    cover = distinct / max(len(qg), 1)
    return hit / (len(text) ** 0.35 + 1), cover


def search(query, subject=None, topk=4, floor=0.12, min_cover=0.18):
    """只在该科目内检索。分数低或覆盖率低都判为不相关 —— 宁可说没有，不胡乱命中"""
    ix = load_index()
    if subject:
        ix = [c for c in ix if c["subject"] == subject]
    qg = Counter(g for g in grams(query) if g not in STOP)
    if not qg:
        return []
    scored = []
    for c in ix:
        s, cov = _score(qg, c["text"])
        distinct = sum(1 for g in qg if g in set(grams(c["text"])))
        if s >= floor and (cov >= min_cover or distinct >= 2):
            scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    out = []
    for s, c in scored[:topk]:
        d = dict(c)
        d["score"] = round(s, 3)
        out.append(d)
    return out


def anchor_label(c):
    a = c.get("anchor", {})
    tail = " · 识别" if a.get("ocr") else ""
    if a.get("sheet"):
        return f"工作表「{a['sheet']}」"
    if "page" in a:
        return f"第 {a['page']} 页{tail}"
    if "time" in a:
        return f"{a['time']}"
    if "para" in a:
        return f"第 {a['para']} 段{tail}"
    return "未定位"


def answer(query, subject=None, use_ai=True):
    """硬规则：没有材料就不作答，绝不凭空生成学科内容。
    AI 只做两件事：把口语提问拆成检索词；基于检索到的原文做解读。"""
    subjects = load_subjects()
    guessed, conf = None, 0.0
    ai = {"on": False}
    plan = None

    if use_ai and llm.ready():
        plan, aerr = llm.analyze(query, list(subjects.keys()))
        ai = {"on": True, "err": aerr}
        if plan:
            ai["intent"] = plan.get("intent", "")
            ai["keywords"] = plan.get("keywords", [])
            ai["type"] = plan.get("type", "")

    if not subject:
        guessed, conf, _ = classify(query, subjects)
        # AI 猜的科目只在本地认不出时才采纳，且必须是已存在的科目
        if not guessed and plan and plan.get("subject_hint") in subjects:
            guessed, conf = plan["subject_hint"], 0.5
            ai["subject_from_ai"] = True
        subject = guessed
    if not subject:
        return {"subject": None, "conf": 0, "status": "no_subject", "ai": ai,
                "msg": "还认不出这是哪一科。请在上方手动选一个科目。", "hits": []}

    hits = search(query, subject)
    # AI 给的关键词作为补充检索，去重后合并
    if plan and plan.get("keywords"):
        seen = {h["id"] for h in hits}
        for kw in plan["keywords"]:
            for h in search(kw, subject, topk=2):
                if h["id"] not in seen:
                    seen.add(h["id"])
                    h["via"] = kw
                    hits.append(h)
        hits = sorted(hits, key=lambda x: -x.get("score", 0))[:6]

    if not hits:
        other = []
        for name in subjects:
            if name != subject and search(query, name, topk=1):
                other.append(name)
        add_history(query, subject, 0)
        return {"subject": subject, "conf": conf, "status": "empty", "ai": ai,
                "msg": f"「{subject}」的库里没有相关材料。",
                "elsewhere": other[:2], "hits": []}
    warn = None
    for h in hits:
        if CONTRAST.search(h["text"]):
            warn = h
            break
    for h in hits:
        h["where"] = anchor_label(h)
    # AI 解读：只许基于上面检索到的原文
    if ai.get("on"):
        txt, eerr = llm.explain(query, hits)
        if txt:
            ai["explain"] = txt
        elif eerr:
            ai["err"] = eerr
    add_history(query, subject, len(hits))
    return {"subject": subject, "conf": conf, "status": "ok", "ai": ai,
            "summary": _stitch(hits), "hits": hits,
            "warn": warn, "concepts": key_terms(" ".join(h["text"] for h in hits), 5)}


def _stitch(hits):
    """≤30字串接说明，灰字呈现，不是答案本身"""
    kinds = sorted({h["kind"] for h in hits})
    return f"在你的{'、'.join(kinds)}里找到 {len(hits)} 处相关原文："


BAD_EDGE = "的了是在和与及对也就都还要会能可以这那个上下中把被从向并而其之所以如果因为但是用做看说讲由于对于以及一些某这个那个时候使令让给为将把当比更最很太再又已经可它他她我你们"
BAD_HEAD = "使令让给为将把当比更最很太再又提算脱带看说讲做用含指此其该"
# 四字以内的词若中间夹虚词，多半是跨词边界的切片（如"函数的积""化为有理"）
MID_BAD = set("的了是在和与及对也就都还要会能可以这那把被从向并而之为将当且或则若")
# 这些字可以合法地出现在术语开头（"有理函数""无穷小"），不当虚词过滤
OK_HEAD = set("有无不非半全多单双反正负")


def _is_word(w):
    """粗判一个切片是否像完整术语"""
    if len(w) < 2:
        return False
    if w[-1] in BAD_EDGE:
        return False
    if w[0] in BAD_EDGE and w[0] not in OK_HEAD:
        return False
    if w[0] in BAD_HEAD:
        return False
    # 中间夹虚词的短切片丢弃
    if len(w) <= 4 and any(ch in MID_BAD for ch in w[1:-1]):
        return False
    return True


def key_terms(text, n=8):
    cnt = Counter()
    for seg in re.findall(CN + "{2,}", text):
        for size in (2, 3, 4):
            for i in range(len(seg) - size + 1):
                w = seg[i:i + size]
                if w in STOP or not _is_word(w):
                    continue
                cnt[w] += 1
    for w in re.findall(r"[A-Za-z]{3,}", text):
        cnt[w.lower()] += 1
    best = []
    for w, c in cnt.most_common(150):
        if c < 2:
            continue
        if any(w in b and w != b for b in best):
            continue
        best = [b for b in best if not (b in w and b != w)]
        best.append(w)
        if len(best) >= n:
            break
    return best


def _overlap(a, b):
    """最长公共子串长度"""
    best = 0
    for i in range(len(a)):
        for j in range(i + best + 1, len(a) + 1):
            if a[i:j] in b:
                best = j - i
            else:
                break
    return best


def concepts(subject, limit=30):
    """该科目的概念列表：优先取定义句里的词，其次高频词"""
    ix = [c for c in load_index() if c["subject"] == subject]
    if not ix:
        return []
    defined = Counter()
    for c in ix:
        for m in DEFINE.finditer(c["text"]):
            seg = c["text"][max(0, m.start() - 14):m.start()]
            w = re.findall(CN + "{2,8}", seg)
            if w:
                defined[w[-1]] += 4
    freq = Counter(key_terms(" ".join(c["text"] for c in ix), 60))
    pool = Counter()
    for w, s in defined.items():
        pool[w] += s
    for w in freq:
        pool[w] += 1
    # 候选先过滤，统计每个词真正出现在多少段里
    raw = {}
    for w in pool:
        if not _is_word(w):
            continue
        hit = sum(1 for c in ix if w in c["text"])
        if hit >= 2:
            raw[w] = hit
    # 命中多的优先占位；同样多时取较长的写法（更完整的术语）
    order = sorted(raw, key=lambda w: (-raw[w], -len(w)))
    kept = []
    for w in order:
        # 与已选词重叠过半即视为同一个概念的不同切法，丢弃
        if any(_overlap(w, k) >= max(2, min(len(w), len(k)) - 1) for k in kept):
            continue
        kept.append(w)
    out = []
    for w in kept[:limit]:
        out.append({"term": w, "count": sum(1 for c in ix if w in c["text"])})
    return out


def concept_detail(term, subject):
    """一个概念在本科的所有出现位置 + 别搞混 + 跨科提示"""
    term = (term or "").strip()
    subject = (subject or "").strip()
    if not term or not subject:
        return {"term": term, "subject": subject, "occurrences": [],
                "confusables": [], "cross": [], "related": []}
    ix = load_index()
    mine = [c for c in ix if c["subject"] == subject and term in c["text"]]
    occ = [{"file": c["file"], "name": c["name"], "kind": c["kind"],
            "where": anchor_label(c), "text": c["text"][:160]} for c in mine]
    conf = [{"name": c["name"], "where": anchor_label(c), "text": c["text"][:200]}
            for c in mine if CONTRAST.search(c["text"])][:3]
    cross = []
    for c in ix:
        if c["subject"] != subject and term in c["text"]:
            cross.append({"subject": c["subject"], "name": c["name"],
                          "where": anchor_label(c)})
            break
    near = Counter()
    for c in mine:
        for w in key_terms(c["text"], 8):
            if w == term or term in w or w in term:
                continue
            if len(w) < 2 or w in STOP:
                continue
            # 过滤掉从句子中间切出来的无意义片段
            if re.match(r"^(和|或|的|了|是|这|那|在|与|及|对|也|就|都|还|要|会|能|个|上|下|中|看|说|讲|用|做|有)", w):
                continue
            near[w] += 1
    return {"term": term, "subject": subject, "occurrences": occ,
            "confusables": conf, "cross": cross,
            "related": [w for w, c in near.most_common(6) if c >= 2][:5]}
