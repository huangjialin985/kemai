"""课脉 core —— 分类 / 解析 / 索引 / 检索 / 概念关联

设计原则（对应 SPEC）：
- 所有数据落盘在 data/ 下，关掉软件再打开仍然记得（JSON + 真实文件夹）
- 任何分片必须带锚点 {file, page|time}，无锚点不入库
- 不调用任何外部模型；无模型时产品以"检索 + 原文摘引"完整可用
"""
import json, re, shutil, base64, time
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SUBJ_FILE = DATA / "subjects.json"
INDEX_FILE = DATA / "index.json"
HIST_FILE = DATA / "history.json"
KINDS = ["课件", "课堂记录", "笔记", "导入"]

DEFAULT_SUBJECTS = {
    "高等数学": "导数 积分 极限 微分 收敛 级数 矩阵 向量 函数 连续 可导 泰勒 拉格朗日 洛必达 定积分 偏导 梯度 微分方程",
    "经济学": "需求 供给 弹性 边际 效用 成本 均衡 价格 收益 市场 垄断 消费者 生产者 GDP 通胀 机会成本 无差异曲线",
    "组织行为学": "组织 激励 领导 团队 沟通 绩效 文化 决策 冲突 压力 人格 态度 群体 授权 变革",
    "数据结构": "链表 栈 队列 二叉树 哈希 排序 复杂度 递归 图 遍历 堆 指针 算法 时间复杂度 空间复杂度",
}

CN = r"[\u4e00-\u9fa5]"
STOP = set("的了是在和与及对为我你他她它这那有不也就都很还要会能可以什么怎么因为所以但是而且如果一个我们他们可能需要通过以及一些这个那个时候问题方面情况进行实现表示作为其中由于一般通常比如例如同时另外首先其次最后上面下面")
CONTRAST = re.compile(r"(区别|不同于|别和|别跟|不要混|容易混|注意区分|区分开|不是一回事|搞混|混淆)")
DEFINE = re.compile(r"(是指|称为|定义为|叫做|指的是)")


# ---------- 落盘 ----------
def _load(p, default):
    try:
        return json.loads(p.read_text("utf-8"))
    except Exception:
        return default


def _save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), "utf-8")


def load_subjects():
    s = _load(SUBJ_FILE, None)
    if not s:
        s = {k: {"keywords": v.split(), "learned": []} for k, v in DEFAULT_SUBJECTS.items()}
        _save(SUBJ_FILE, s)
    return s


def save_subjects(s):
    _save(SUBJ_FILE, s)


def load_index():
    return _load(INDEX_FILE, [])


def save_index(ix):
    _save(INDEX_FILE, ix)


def load_history():
    return _load(HIST_FILE, [])


def add_history(q, subject, hit):
    h = load_history()
    h.insert(0, {"q": q, "subject": subject, "hit": hit, "ts": int(time.time())})
    _save(HIST_FILE, h[:200])


def subject_dir(name):
    d = DATA / "科目" / name
    for k in KINDS:
        (d / k).mkdir(parents=True, exist_ok=True)
    return d


# ---------- 分词（中文用双字组 + 英文单词）----------
def grams(text):
    out = []
    for w in re.findall(r"[a-zA-Z]{2,}", text.lower()):
        out.append(w)
    cn = re.findall(CN + "+", text)
    for seg in cn:
        for n in (2, 3):
            for i in range(len(seg) - n + 1):
                out.append(seg[i:i + n])
    return out


# ---------- 分类器：问题与文件共用同一函数 ----------
def classify(text, subjects=None):
    subjects = subjects or load_subjects()
    t = (text or "")[:4000]
    scores = {}
    for name, cfg in subjects.items():
        sc = 0.0
        for kw in cfg.get("keywords", []):
            if kw and kw in t:
                sc += 2.0
        for kw in cfg.get("learned", []):
            if kw and kw in t:
                sc += 3.0
        if name in t:
            sc += 6.0
        scores[name] = sc
    # 关键词全不命中时，回退到"你已有的材料"——库越用越准，这本身就是记忆
    if max(scores.values(), default=0) <= 0:
        for c in load_index():
            ov = len(set(grams(t)) & set(grams(c["text"])))
            if ov:
                scores[c["subject"]] = scores.get(c["subject"], 0) + ov * 0.25
    if not scores:
        return None, 0.0, {}
    ranked = sorted(scores.items(), key=lambda x: -x[1])
    best, bs = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    if bs <= 0:
        return None, 0.0, scores
    conf = min(1.0, (bs - second) / max(bs, 1.0) * 0.6 + min(bs / 10.0, 1.0) * 0.4)
    return best, round(conf, 2), scores


def learn(subject, text, subjects=None):
    """用户纠正科目后，把文本里的高频词记进该科，下次更准（这也是一种记忆）"""
    subjects = subjects or load_subjects()
    if subject not in subjects:
        return subjects
    cnt = Counter(g for g in grams(text) if len(g) >= 2 and g not in STOP)
    picked = [w for w, c in cnt.most_common(8) if c >= 2 and re.match(CN, w)]
    lrn = subjects[subject].setdefault("learned", [])
    for w in picked:
        if w not in lrn:
            lrn.append(w)
    subjects[subject]["learned"] = lrn[-60:]
    save_subjects(subjects)
    return subjects


# ---------- 解析：文件 → 带锚点的分片 ----------
def _split(text, limit=160):
    """按句切分；换行强制断开，保证锚点粒度足够细"""
    text = re.sub(r"[ \t\r]+", " ", text or "").strip()
    if not text:
        return []
    parts = []
    for line in text.split("\n"):
        buf = ""
        for sent in re.split(r"(?<=[。！？；.!?])", line):
            if len(buf) + len(sent) > limit and buf:
                parts.append(buf.strip())
                buf = sent
            else:
                buf += sent
        if buf.strip():
            parts.append(buf.strip())
    return [p for p in parts if len(p) > 6]


def _split_titles(text):
    """标题类短行（如 h1、章节名）单独放行，不受长度门槛限制"""
    out = []
    for line in (text or "").split("\n"):
        s = line.strip()
        if 2 <= len(s) <= 160:
            out.append(s)
    return out


def parse_file(path):
    """返回 [(text, anchor_dict)]，anchor 必含 page / para / time"""
    p = Path(path)
    ext = p.suffix.lower()
    out = []
    if ext == ".pdf":
        import pdfplumber
        with pdfplumber.open(str(p)) as pdf_doc:
            for i, pg in enumerate(pdf_doc.pages, 1):
                for chunk in _split(pg.extract_text() or ""):
                    out.append((chunk, {"page": i}))
                # 表格单独抽，否则整页表格会被漏掉
                try:
                    for tb in (pg.extract_tables() or []):
                        for row in tb:
                            line = " ｜ ".join(x.strip() for x in row if x and x.strip())
                            if len(line) > 6:
                                out.append((line, {"page": i}))
                except Exception:
                    pass
        # 没有文字层 → 扫描件，转交 OCR
        if not out:
            import ocr
            for txt, pno in ocr.pdf(p):
                for chunk in _split(txt):
                    out.append((chunk, {"page": pno, "ocr": True}))
    elif ext in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"):
        import ocr
        txt = ocr.image(p)
        if txt:
            for i, chunk in enumerate(_split(txt), 1):
                out.append((chunk, {"para": i, "ocr": True}))
    elif ext == ".pptx":
        from pptx import Presentation
        prs = Presentation(str(p))
        for i, slide in enumerate(prs.slides, 1):
            buf = []
            for sh in slide.shapes:
                if getattr(sh, "has_text_frame", False):
                    buf.append(sh.text)
                if getattr(sh, "has_table", False):
                    for row in sh.table.rows:
                        buf.append(" ｜ ".join(cl.text.strip() for cl in row.cells if cl.text.strip()))
            # 演讲者备注常含老师补充说明，一并收录
            try:
                if slide.has_notes_slide:
                    nt = slide.notes_slide.notes_text_frame.text
                    if nt.strip():
                        buf.append(nt)
            except Exception:
                pass
            for chunk in _split("\n".join(buf)):
                out.append((chunk, {"page": i}))
    elif ext in (".docx", ".doc"):
        if ext == ".doc":
            raise ValueError("旧版 .doc 读不了，请用 Word 另存为 .docx 再导入")
        import docx
        d = docx.Document(str(p))
        buf = [par.text for par in d.paragraphs]
        for tb in d.tables:                      # ← 表格内容
            for row in tb.rows:
                line = " ｜ ".join(cl.text.strip() for cl in row.cells if cl.text.strip())
                if line:
                    buf.append(line)
        for sec in d.sections:                   # ← 页眉页脚常写章节名
            for part in (sec.header, sec.footer):
                try:
                    for par in part.paragraphs:
                        if par.text.strip():
                            buf.append(par.text)
                except Exception:
                    pass
        for i, chunk in enumerate(_split("\n".join(buf)), 1):
            out.append((chunk, {"para": i}))
    elif ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(str(p), data_only=True, read_only=True)
        for si, ws in enumerate(wb.worksheets, 1):
            for row in ws.iter_rows(values_only=True):
                line = " ｜ ".join(str(v).strip() for v in row if v is not None and str(v).strip())
                if len(line) > 6:
                    out.append((line, {"sheet": ws.title, "page": si}))
        wb.close()
    elif ext in (".csv", ".tsv"):
        import csv, io
        raw = _read_text(p)
        dl = "\t" if ext == ".tsv" else ","
        for i, row in enumerate(csv.reader(io.StringIO(raw), delimiter=dl), 1):
            line = " ｜ ".join(x.strip() for x in row if x.strip())
            if len(line) > 6:
                out.append((line, {"para": i}))
    elif ext in (".html", ".htm"):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(_read_text(p), "html.parser")
        for tag in soup(["script", "style", "nav", "footer"]):
            tag.decompose()
        buf = []
        for el in soup.find_all(["h1", "h2", "h3", "h4", "p", "li", "td", "th", "div"]):
            s = el.get_text(" ", strip=True)
            if s and (not buf or s != buf[-1]) and len(s) < 2000:
                buf.append(s)
        text = "\n".join(buf) if buf else soup.get_text("\n")
        for i, chunk in enumerate(_split_titles(text), 1):
            out.append((chunk, {"para": i}))
    elif ext in (".txt", ".md", ".srt", ".vtt", ".json", ""):
        raw = _read_text(p)
        # 形如 [12:34] / 00:12:34,000 的时间戳 → 作为课堂记录锚点
        if re.search(r"\d{1,2}:\d{2}(:\d{2})?", raw):
            cur = None
            for line in raw.splitlines():
                s = line.strip()
                if not s or s.isdigit() or s.upper() == "WEBVTT":
                    continue
                m = re.search(r"(\d{1,2}:\d{2}(?::\d{2})?)", s)
                # 纯时间轴行（srt/vtt 的 00:00:01,000 --> 00:00:05,000）只取时间，不入库
                if m and re.fullmatch(r"[\d:,.\s>\-]+", s):
                    cur = m.group(1)
                    continue
                if m:
                    cur = m.group(1)
                body = re.sub(r"\[?\d{1,2}:\d{2}(?::\d{2})?[,.]?\d*\]?", "", s)
                body = body.replace("-->", "").strip(" ,.-\t")
                for chunk in _split(body):
                    out.append((chunk, {"time": cur} if cur else {"para": 1}))
        else:
            for i, chunk in enumerate(_split(raw), 1):
                out.append((chunk, {"para": i}))
    else:
        raise ValueError(f"课脉还读不了 {ext} 文件。目前支持 PDF、Word、PPT、Excel、"
                         "CSV、TXT、Markdown、网页和图片。")
    return [(t, a) for t, a in out if a]


def friendly_error(e, path=None):
    """把技术异常翻译成用户能看懂、能照做的话"""
    t = type(e).__name__
    s = str(e)
    ext = Path(path).suffix.lower() if path else ""

    # 没有文件上下文 = 程序内部出错，不要说成"文件有问题"
    if not path:
        if isinstance(e, ModuleNotFoundError):
            return "程序有个组件没装好，可能是文件夹不完整。建议重新解压一份「课脉」文件夹。"
        return "刚才这一步没能完成。可以重试一次；如果一直这样，重启一下软件（关掉黑窗口再双击启动）。"

    name = Path(path).name

    # 编码错误本身是 ValueError 的子类，必须先判
    if isinstance(e, (UnicodeDecodeError, UnicodeError)):
        return f"{name} 的文字编码读不出来。用记事本打开后「另存为 → 编码选 UTF-8」，再导入。"

    # 程序主动抛出的提示（如 .doc 不支持）直接用原话
    if isinstance(e, ValueError) and not s.startswith(("invalid", "Invalid")):
        return s

    if isinstance(e, ModuleNotFoundError) or t == "ModuleNotFoundError":
        need = {".pdf": "PDF", ".docx": "Word", ".pptx": "PPT",
                ".xlsx": "Excel", ".xlsm": "Excel",
                ".html": "网页", ".htm": "网页"}.get(ext, "这种")
        return (f"读不了 {name}：本机缺少处理 {need} 文件所需的组件。"
                "可能是程序文件不完整，建议重新解压一份「课脉」文件夹；"
                "其他格式仍可正常导入。")
    if isinstance(e, (FileNotFoundError,)):
        return f"找不到 {name}，可能已被移动或删除，请重新选择文件。"
    if isinstance(e, PermissionError):
        return f"{name} 打不开，可能正被 WPS / Word 等程序占用。请先关掉那个程序再试。"
    if isinstance(e, MemoryError):
        return f"{name} 太大了，内存不够。建议拆成几份小文件分开导入。"
    if isinstance(e, (TimeoutError,)):
        return f"{name} 处理超时了，可能页数太多。建议拆分后再导入。"

    low = s.lower()
    if "password" in low or "encrypt" in low or "加密" in s:
        return f"{name} 有密码保护，读不了。请先去掉密码，或另存一份不加密的再导入。"
    if "damaged" in low or "corrupt" in low or "not a" in low or "invalid" in low:
        return f"{name} 可能已损坏或不是真正的 {ext or '该'} 格式。试试用 WPS / Word 打开后重新另存一份。"
    if "zip" in low or "bad magic" in low:
        return f"{name} 的内部结构有问题，多半是下载不完整。请重新下载这个文件。"

    # 兜底：仍然不暴露类名
    return f"读不了 {name}，这个文件可能已损坏或格式特殊。可以换一份试试，其他文件不受影响。"


def _read_text(p):
    """中文文件常见 UTF-8 / GBK / UTF-16，逐个试，不让用户手动转码"""
    raw = Path(p).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16", "big5"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="ignore")


def name_hint(p):
    return Path(p).stem


def import_file(src, subject=None, kind=None, filename=None):
    """解析 → 判科 → 归档到真实文件夹 → 入库"""
    src = Path(src)
    try:
        chunks = parse_file(src)
    except Exception as e:
        return {"ok": False, "msg": friendly_error(e, src)}
    if not chunks:
        import ocr as _ocr
        if src.suffix.lower() == ".pdf":
            if not _ocr.available():
                return {"ok": False, "msg": "这份 PDF 没有文字层（扫描件/图片版），"
                                            "而本机的文字识别不可用。请先用 WPS 或在线 OCR 转成可复制文字的 PDF。"}
            return {"ok": False, "msg": "这份 PDF 是扫描件，文字识别也没认出内容。"
                                        "可能是图片太模糊、倾斜或是手写体，建议换一份清晰的电子版。"}
        if src.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"):
            return {"ok": False, "msg": "这张图片没认出文字。建议拍得正一点、清楚一点，或改用电子版文件。"}
        if src.stat().st_size == 0:
            return {"ok": False, "msg": f"{src.name} 是空文件，里面什么都没有。"}
        return {"ok": False, "msg": f"{src.name} 里没找到可用的文字。"
                                    "如果它有密码保护，请先去掉密码；如果是空文档，换一份再试。"}
    sample = " ".join(t for t, _ in chunks[:30])
    subjects = load_subjects()
    guess, conf, _ = classify(sample, subjects)
    subject = subject or guess or next(iter(subjects))
    if not kind:
        nm = name_hint(src)
        if any("time" in a for _, a in chunks):
            kind = "课堂记录"
        elif any(k in nm for k in ("笔记", "note", "整理", "总结", "摘要")):
            kind = "笔记"
        elif src.suffix.lower() in (".pdf", ".pptx") or any(
                k in nm for k in ("课件", "讲义", "slides", "ppt", "lecture", "chapter")):
            kind = "课件"
        else:
            kind = "导入"
    name = filename or src.name
    dest = subject_dir(subject) / kind / name
    i = 1
    while dest.exists():
        dest = dest.with_name(f"{Path(name).stem}({i}){Path(name).suffix}")
        i += 1
    shutil.copy2(src, dest)
    rel = str(dest.relative_to(DATA)).replace("\\", "/")
    ix = load_index()
    base = max([c["id"] for c in ix], default=0)
    ocr_used = any(a.get("ocr") for _, a in chunks)
    for n, (t, a) in enumerate(chunks, 1):
        ix.append({"id": base + n, "subject": subject, "file": rel, "name": dest.name,
                   "kind": kind, "anchor": a, "text": t})
    save_index(ix)
    return {"ok": True, "subject": subject, "guess": guess, "conf": conf,
            "kind": kind, "file": rel, "chunks": len(chunks), "ocr": ocr_used}


def reclassify(rel, subject):
    """改科目：真实移动文件 + 更新索引 + 让分类器学会"""
    ix = load_index()
    mine = [c for c in ix if c["file"] == rel]
    if not mine:
        return {"ok": False, "msg": "找不到这个文件"}
    old = DATA / rel
    kind = mine[0]["kind"]
    dest = subject_dir(subject) / kind / mine[0]["name"]
    if old.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old), str(dest))
    new_rel = str(dest.relative_to(DATA)).replace("\\", "/")
    for c in ix:
        if c["file"] == rel:
            c["subject"], c["file"] = subject, new_rel
    save_index(ix)
    learn(subject, " ".join(c["text"] for c in mine[:30]))
    return {"ok": True, "file": new_rel, "subject": subject}
