"""课脉 OCR —— 扫描版 PDF / 图片的文字识别

用 Windows 自带的 OCR 引擎（Windows.Media.Ocr），零安装、零联网、不耗 token。
PDF 用 pypdfium2 渲染成图（已随运行时提供），再逐页识别。
任何一步不可用都安全返回 None，调用方照常降级，不影响软件其他功能。
"""
import re, subprocess, tempfile, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PS1 = ROOT / "ocr.ps1"
CN = r"\u4e00-\u9fa5"
SCALE = 3.4          # PDF 渲染倍率，实测 3.4 ≈ 290dpi 时中文边缘字也能认全
MAX_PAGES = 60       # 单个文件最多识别页数，避免卡死
# OCR 噪声行：几乎不含中文/字母，且全是符号数字的短行
NOISE = re.compile(r"^[^\u4e00-\u9fa5A-Za-z]{0,12}$")
# Windows OCR 常见的「左右结构被拆开」误识，按出现频率收录
FIX = {
    "另刂": "别", "矢口": "知", "白勺": "的", "亻象": "像", "彳艮": "很",
    "纟吉": "结", "讠果": "课", "讠兑": "说", "讠式": "试", "讠已": "记",
    "扌旨": "指", "扌是": "提", "日寸": "时", "丬丬": "", "目艮": "眼",
    "彳亍": "行", "贝才": "财", "纟户": "维", "亻直": "值", "丬犬": "状",
}
FIX_RE = re.compile("|".join(map(re.escape, FIX))) if FIX else None


def available():
    """OCR 是否可用（Windows + 存在脚本）"""
    import sys
    return sys.platform == "win32" and PS1.exists()


def clean(text):
    """Windows OCR 会在每个汉字之间插空格，这里还原"""
    out = []
    for line in (text or "").splitlines():
        t = line
        t = re.sub(rf"(?<=[{CN}])\s+(?=[{CN}])", "", t)
        t = re.sub(rf"(?<=[{CN}])\s+(?=[A-Za-z0-9])", "", t)
        t = re.sub(rf"(?<=[A-Za-z0-9])\s+(?=[{CN}])", "", t)
        t = re.sub(r"\s+(?=[，。、；：？！）】」』%])", "", t)
        t = re.sub(rf"(?<=[（【「『])\s+", "", t)
        t = re.sub(r"\s{2,}", " ", t).strip()
        if FIX_RE:
            t = FIX_RE.sub(lambda m: FIX[m.group()], t)
        if not t or NOISE.match(t):
            continue
        out.append(t)
    return "\n".join(out)


def image(path, timeout=120):
    """识别一张图片，返回文字或 None"""
    if not available():
        return None
    tmp = Path(tempfile.mkdtemp(prefix="kemai_ocr_"))
    try:
        out = tmp / "o.txt"
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", str(PS1), "-Path", str(Path(path).resolve()), "-Out", str(out)],
            capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0 or not out.exists():
            return None
        return clean(out.read_text("utf-8", errors="ignore")) or None
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def pdf(path, progress=None):
    """扫描版 PDF 逐页 OCR，返回 [(text, {"page": n, "ocr": True})]"""
    if not available():
        return []
    try:
        import pypdfium2 as pdfium
    except Exception:
        return []
    out = []
    tmp = Path(tempfile.mkdtemp(prefix="kemai_pdf_"))
    try:
        doc = pdfium.PdfDocument(str(path))
        total = min(len(doc), MAX_PAGES)
        for i in range(total):
            if progress:
                progress(i + 1, total)
            img_path = tmp / f"p{i}.png"
            try:
                page = doc[i]
                page.render(scale=SCALE).to_pil().save(img_path)
                page.close()
            except Exception:
                continue
            txt = image(img_path)
            try:
                img_path.unlink()
            except Exception:
                pass
            if txt:
                out.append((txt, i + 1))
        doc.close()
    except Exception:
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def engine_name():
    """给界面显示用"""
    if not available():
        return None
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "[Windows.Media.Ocr.OcrEngine,Windows.Media,ContentType=WindowsRuntime]|Out-Null;"
             "$e=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages();"
             "if($e){$e.RecognizerLanguage.LanguageTag}"],
            capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        t = (r.stdout or "").strip()
        return t or None
    except Exception:
        return None
