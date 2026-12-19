"""Conservative, read-only mojibake detection for filenames and text files.

A replacement character (U+FFFD) means original bytes were lost.  Such names
are never guessed from a vocabulary: restoration requires an exact forward
match to a unique candidate from bounded metadata. Word headings only
provide suggestions for manual confirmation, never automatic renames. A binary
container may be read for that evidence, but this module never writes files.
Metadata references and file associations are not rewritten.  Unusual names,
mixed encodings, and ambiguous conversions are deliberately left for review.
"""

from __future__ import annotations

import codecs
import hashlib
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional


TEXT_EXTENSIONS = {
    ".txt", ".csv", ".log", ".md", ".ini", ".json", ".xml", ".html",
    ".htm", ".py", ".bat", ".cfg", ".yml", ".yaml", ".sql", ".properties",
    ".prj", ".tfw", ".jgw", ".pgw", ".wld",
}
MAX_CONTENT_BYTES = 5 * 1024 * 1024
MAX_METADATA_BYTES = 2 * 1024 * 1024
MAX_CONTEXT_METADATA_FILES = 64
MAX_CONTEXT_DIRECTORY_ENTRIES = 4096
MAX_CONTEXT_ANCESTOR_LEVELS = 2
METADATA_EXTENSIONS = {".mxd", ".aux", ".rrd", ".xml"}
COMPOUND_SUFFIXES = tuple(sorted({
    image + sidecar
    for image in (".tif", ".tiff", ".jpg", ".jpeg", ".png", ".img", ".bmp")
    for sidecar in (".aux.xml", ".ovr", ".rrd")
} | {".shp.xml"}, key=len, reverse=True))

# A frequency prior is used only to compare reversible transformations.  It
# does not supply missing characters or construct names.
COMMON_HAN = set(
    "的一是不了在人有我他这为之大来以个中上们到说国和地也子时道出而要于就下得可你年生自会那后能对着事其里所去行过家十用发天如然作方成者多日都三小军二无同么经法当起与好看学进种将还分此心前面又定见只主没公从知全工己使情明性意动理些点开它因本但现想实文长常把表报更正四合外重间由问向体高每手很最关内应头水物西力总太月真政战相数力新得现设将两都气至等部度白门才及山此无通立感平系已目言次社片制先形间少结电入并代东导器位海口路品流眼术员达始信字场共名特运世命题长九容接第几件花每务原北实被空系口证处取采展许传精维强农收界参组式解难建市即打远越清回切利改代书千段群质认别它知科张音叫受权团保合史身发给区接识总论爱计克四画直党往段除化格况百放科指广再按类图斯测式投综统处原校网制管云端官感视频校整划园预修码治文视信据拼容请保留置正南东出示标称存文点线面量坐或影属采集分类编码字段报志心材计案例表第序大小有些文种示元参中文设光时与说说明言句标英数字句符汉常见测改址档续前首备题测个长界该次发后撤销验录日只读数据空间综合处理方法投影裁剪拼接提取测试内容文件名称恢复"
    "這為國學會對個來說後時發現與體無畫圖書數據編碼實習報規劃園體復檔案測試資料內處理"
)
BROKEN_MARKERS = ("锟斤拷", "烫烫烫", "鏂囦欢", "娴嬭瘯", "涓枃", "Ã", "Â", "â€", "ðŸ", "ï»¿")
REFERENCE_RE = re.compile(
    r"[\u3400-\u9fff][\u3400-\u9fffA-Za-z0-9 _()（）.\-]{0,120}"
    r"\.(?:tiff?|tfw|jpe?g|png|img|bmp|mxd|txt|csv|xls[x]?|shp)(?![A-Za-z])",
    re.I,
)
XML_DECLARATION = re.compile(r"(<\?xml\b[^>]*\bencoding\s*=\s*['\"])([^'\"]+)(['\"])", re.I)


def chinese_count(value: str) -> int:
    return sum("\u3400" <= c <= "\u9fff" for c in value)


def _bad_unicode(value: str) -> bool:
    return any(
        c == "\ufffd" or (unicodedata.category(c) in {"Cc", "Cs", "Co"} and c not in "\t\r\n")
        for c in value
    )


def is_suspect(value: str) -> bool:
    if _bad_unicode(value) or any(marker in value for marker in BROKEN_MARKERS):
        return True
    # UTF-8 bytes read as Windows-1252 often contain punctuation instead of
    # the C1 controls produced by Latin-1 (for example æ–‡ for 文).
    if re.search(r"[äåæçèéð][^\x00-\x7f]{1,2}", value):
        return True
    high_latin = sum(0xC0 <= ord(c) <= 0xFF for c in value)
    non_ascii = sum(not c.isascii() for c in value)
    if len(value) >= 4 and non_ascii / len(value) >= 0.8 and high_latin / len(value) >= 0.5:
        return True
    odd = sum((0x370 <= ord(c) <= 0x530) for c in value)
    han = chinese_count(value)
    common = sum(c in COMMON_HAN for c in value)
    return odd >= 2 or (han >= 3 and common / han < 0.34)


def text_score(value: str) -> float:
    """Comparable quality per character, penalizing irreversible damage."""
    if not value:
        return 0.0
    total = 0.0
    for c in value:
        if c == "\ufffd":
            total -= 30
        elif unicodedata.category(c) in {"Cc", "Cs", "Co"} and c not in "\t\r\n":
            total -= 15
        elif c in COMMON_HAN:
            total += 5
        elif "\u3400" <= c <= "\u9fff":
            total += 0.3
        elif c.isascii() and c.isprintable():
            total += 1
        elif c.isspace() or unicodedata.category(c)[0] in {"P", "S"}:
            total += 0.5
        elif c.isalpha():
            total += 0.3
    for marker in BROKEN_MARKERS:
        total -= value.count(marker) * 12
    return total / len(value)


def repair_text_candidates(value: str, max_rounds: int = 2) -> list[tuple[str, str, float]]:
    """Enumerate only strict, round-trip-safe conversions; never fill U+FFFD."""
    if "\ufffd" in value:
        return [(value, "原文（含丢失字符）", text_score(value))]
    pairs = [("utf-8", wrong) for wrong in ("gbk", "gb18030", "latin1", "cp1252")]
    pairs += [(actual, wrong) for actual in ("gbk", "gb18030") for wrong in ("utf-8", "latin1", "cp1252")]
    found = {value: ("原文", text_score(value))}
    frontier = [(value, "")]
    for _ in range(max_rounds):
        following = []
        for current, chain in frontier:
            for actual, wrong in pairs:
                try:
                    raw = current.encode(wrong, "strict")
                    candidate = raw.decode(actual, "strict")
                    if candidate.encode(actual, "strict").decode(wrong, "strict") != current:
                        continue
                except UnicodeError:
                    continue
                if candidate in found or _bad_unicode(candidate):
                    continue
                pair = f"{actual} <- {wrong}"
                pair = f"{chain} / {pair}" if chain else pair
                score = text_score(candidate)
                found[candidate] = (pair, score)
                if score >= text_score(current):
                    following.append((candidate, pair))
        frontier = following
    return sorted(((candidate, pair, score) for candidate, (pair, score) in found.items()), key=lambda row: row[2], reverse=True)


def _choose_repair(value: str) -> Optional[tuple[str, str]]:
    if "\ufffd" in value or not is_suspect(value):
        return None
    before = text_score(value)
    good = []
    for candidate, pair, score in repair_text_candidates(value):
        if candidate == value or is_suspect(candidate) or score - before < 1.0:
            continue
        # A legacy decoding that turns Latin mojibake into rare Chinese glyphs
        # has no useful evidence even when every code point is valid.
        han = chinese_count(candidate)
        if han and sum(c in COMMON_HAN for c in candidate) / han < 0.5:
            continue
        good.append((candidate, pair, score))
    if not good:
        return None
    if len(good) > 1 and good[0][2] - good[1][2] < 0.25:
        return None
    return good[0][0], good[0][1]


def split_filename(name: str) -> tuple[str, str]:
    lower = name.lower()
    for suffix in COMPOUND_SUFFIXES:
        if lower.endswith(suffix):
            return name[:-len(suffix)], name[-len(suffix):]
    suffix = Path(name).suffix
    return (name[:-len(suffix)], suffix) if suffix else (name, "")


def recover_name_prefix(name: str) -> str:
    """Suggest only the surviving Chinese prefix before the first U+FFFD.

    This is conditional on the common GBK-as-UTF-8 corruption model, not proof
    of the original name.  It is suitable for a manual-completion suggestion,
    never an automatic rename.  A strict incremental GBK decoder may buffer
    one incomplete trailing byte; invalid bytes anywhere else reject the
    whole suggestion.  Nothing at or after the first lost character is used.
    """
    if "\ufffd" not in name:
        return ""
    surviving = name.partition("\ufffd")[0]
    if not surviving or _bad_unicode(surviving):
        return ""
    # A readable Chinese prefix already carries useful information directly.
    readable_prefix = all(c.isascii() or "\u3400" <= c <= "\u9fff" or unicodedata.category(c)[0] in {"P", "S"} for c in surviving)
    if readable_prefix and chinese_count(surviving) and not is_suspect(surviving):
        return surviving if _valid_basename(surviving) else ""
    try:
        decoder = codecs.getincrementaldecoder("gbk")("strict")
        decoded = decoder.decode(surviving.encode("utf-8", "strict"), final=False)
    except UnicodeError:
        return ""
    if not chinese_count(decoded) or not _valid_basename(decoded) or any(marker in decoded for marker in BROKEN_MARKERS):
        return ""
    return decoded


def _valid_basename(name: str) -> bool:
    return bool(name) and name not in {".", ".."} and not _bad_unicode(name) and not any(c in '<>:"/\\|?*' for c in name) and not name.endswith((" ", "."))


def _word_heading(path: Path) -> str:
    """Read only the first paragraph of a contiguous Unicode Word 97+ text run."""
    try:
        with path.open("rb") as stream:
            data = stream.read(65536)
    except OSError:
        return ""
    if not data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        return ""
    shift = int.from_bytes(data[30:32], "little")
    if shift not in (9, 12):
        return ""
    sector = 1 << shift
    # WordDocument starts on a compound-file sector boundary. Its FIB gives
    # a stream-relative text offset. Restrict this fast path to simple layouts.
    for base in range(sector, len(data) - 32, sector):
        if data[base:base + 2] != b"\xec\xa5":
            continue
        flags = int.from_bytes(data[base + 10:base + 12], "little")
        if flags & 0x8100:  # encrypted or obfuscated
            return ""
        start = int.from_bytes(data[base + 24:base + 28], "little")
        end = int.from_bytes(data[base + 28:base + 32], "little")
        if start < 32 or start >= end:
            return ""
        chunk = data[base + start:base + min(end, start + 512)]
        line, sep, _ = chunk.decode("utf-16-le", "replace").lstrip(" \t\r\n").partition("\r")
        return line.strip() if sep else ""
    return ""


def _word_name(path: Path, stem: str) -> Optional[str]:
    """Use the document's own heading, preserving the filename's ASCII spacing."""
    if not any(ord(c) > 127 and c != "\ufffd" for c in stem):
        return None
    heading = _word_heading(path)
    if not 2 <= len(heading) <= 120 or not _valid_basename(heading) or chinese_count(heading) < 2:
        return None
    # Try the literal heading first. If only spacing around numbers differs,
    # preserve the exact spaces still visible in the damaged filename.
    candidate = heading
    if re.findall(r" *[0-9]+ *", stem) != re.findall(r" *[0-9]+ *", heading):
        parts = re.split(r"( *[0-9]+ *)", stem)
        words = re.split(r"( *[0-9]+ *)", heading)
        if len(parts) != len(words):
            return None
        for i in range(1, len(parts), 2):
            if parts[i].strip() != words[i].strip():
                return None
            words[i] = parts[i]
        candidate = "".join(words)
    try:
        damaged = candidate.encode("gbk").decode("utf-8", "replace")
    except UnicodeError:
        return None
    return candidate if damaged == stem and _valid_basename(candidate) else None


def _cancelled(cancel) -> bool:
    return bool(cancel and (cancel.is_set() if hasattr(cancel, "is_set") else cancel()))


def _check_cancel(cancel) -> None:
    if _cancelled(cancel):
        raise InterruptedError("检测已取消")


@dataclass
class RepairItem:
    kind: str
    path: str
    new_path: str
    pair: str
    reason: str = ""
    selected: bool = True
    content_encoding: str = ""
    repaired_text: Optional[str] = None
    source_hash: str = ""


@dataclass
class PartialName:
    path: str
    prefix: str
    suggested_name: str
    reason: str
    from_heading: bool = False


def _decode_text(data: bytes) -> tuple[Optional[str], str, str]:
    """Respect Unicode BOM/declarations before considering legacy bytes."""
    signatures = ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF32_LE, "utf-32"),
                  (codecs.BOM_UTF32_BE, "utf-32"), (codecs.BOM_UTF16_LE, "utf-16"),
                  (codecs.BOM_UTF16_BE, "utf-16"))
    for signature, encoding in signatures:
        if data.startswith(signature):
            try:
                return data.decode(encoding, "strict"), encoding, ""
            except UnicodeError:
                return None, encoding, "BOM 指定的编码无法严格解码"
    if data.startswith((b"<\x00", b"\x00<")):
        encoding = "utf-16-le" if data.startswith(b"<\x00") else "utf-16-be"
        try:
            return data.decode(encoding, "strict"), encoding, ""
        except UnicodeError:
            return None, encoding, "UTF-16 XML 无法严格解码"
    # An explicit XML encoding is authoritative for non-Unicode declarations.
    declaration = re.search(br"<\?xml\b[^>]*\bencoding\s*=\s*['\"]([^'\"]+)['\"]", data[:512], re.I)
    if declaration:
        try:
            encoding = codecs.lookup(declaration.group(1).decode("ascii")).name
            return data.decode(encoding, "strict"), encoding, ""
        except (LookupError, UnicodeError):
            return None, "", "XML 声明的编码无效或无法严格解码"
    # Strict UTF-8 must win over GB18030 even when both accept the bytes.
    try:
        return data.decode("utf-8", "strict"), "utf-8", ""
    except UnicodeError:
        pass
    if b"\0" in data:
        return None, "", "包含 NUL，疑似二进制或缺少 UTF-16 编码标识"
    possible = []
    for encoding in ("gbk", "gb18030", "big5"):
        try:
            text = data.decode(encoding, "strict")
        except UnicodeError:
            continue
        if not _bad_unicode(text) and chinese_count(text):
            possible.append((text_score(text), text, encoding))
    if not possible:
        return None, "", "未匹配到可确认的文本编码"
    possible.sort(reverse=True, key=lambda row: row[0])
    _, text, encoding = possible[0]
    if text_score(text) < 1.5:
        return None, "", "编码候选质量不足，需人工确认"
    return text, encoding, ""


class Scanner:
    def __init__(self, root: Path, recursive: bool = False, full: bool = True,
                 allow_existing_content: bool = False, scan_names: bool = True):
        # Keep the selected path separate from the base used to display
        # relative paths and to place outputs.  A selected file never turns
        # its siblings into scan/apply candidates.
        self.target = Path(root).resolve()
        self.single_file = self.target.is_file()
        self.root = self.target.parent if self.single_file else self.target
        self.recursive = recursive
        self.full = full
        # ``scan_names`` is independent from ``full`` so callers can request
        # content-only previews without first creating name repair proposals.
        # Keep it at the end of the signature to preserve older positional
        # callers (including ``allow_existing_content``).
        self.scan_names = scan_names
        # Kept for callers of older versions; content now targets the source
        # path and never creates/replaces a separate .fixed output.
        self.allow_existing_content = allow_existing_content
        self.fixable: list[RepairItem] = []
        self.partial: list[PartialName] = []
        self.unrecognized: list[tuple[str, str]] = []
        self.files: list[Path] = []
        self.metadata_names: dict[str, dict[str, str]] = {}

    def _collect(self, cancel) -> None:
        _check_cancel(cancel)
        if not self.target.exists():
            raise FileNotFoundError(f"文件或文件夹不存在：{self.target}")
        self.single_file = self.target.is_file()
        self.root = self.target.parent if self.single_file else self.target
        if self.single_file:
            self.files.append(self.target)
            return
        if not self.target.is_dir():
            raise ValueError(f"不是可检测的普通文件或文件夹：{self.target}")
        def onerror(error):
            self.unrecognized.append((str(error.filename), f"无法读取目录：{error}"))
        for directory, dirs, names in os.walk(self.root, onerror=onerror, followlinks=False):
            _check_cancel(cancel)
            dirs.sort()
            for name in sorted(names):
                path = Path(directory) / name
                if path.is_file() and not path.is_symlink():
                    self.files.append(path)
            if not self.recursive:
                break

    def _metadata_candidates(self, cancel) -> list[Path]:
        _check_cancel(cancel)
        selected = [p for p in self.files if p.suffix.lower() in METADATA_EXTENSIONS]
        # GIS projects often keep an MXD above their output directories rather
        # than beside every raster sidecar.  Use the same bounded context for a
        # selected file and a selected subdirectory.  These evidence files are
        # never added to ``files`` and can never become repair candidates.
        directories = [self.root] if self.single_file else []
        parent = self.root
        for _ in range(MAX_CONTEXT_ANCESTOR_LEVELS):
            parent = parent.parent
            if parent == Path(parent.anchor):
                break  # Never inspect a volume root or continue above it.
            directories.append(parent)
        seen = set(selected)
        context_files = inspected_entries = 0
        for directory in directories:
            _check_cancel(cancel)
            try:
                with os.scandir(directory) as entries:
                    for entry in entries:
                        _check_cancel(cancel)
                        if inspected_entries >= MAX_CONTEXT_DIRECTORY_ENTRIES or context_files >= MAX_CONTEXT_METADATA_FILES:
                            return selected
                        inspected_entries += 1
                        if Path(entry.name).suffix.lower() not in METADATA_EXTENSIONS or not entry.is_file(follow_symlinks=False):
                            continue
                        path = Path(entry.path)
                        if path not in seen:
                            selected.append(path)
                            seen.add(path)
                            context_files += 1
            except OSError:
                pass  # Missing context must not prevent scanning the input.
        return selected

    def _metadata(self, progress, cancel) -> None:
        damaged = {split_filename(path.name)[0] for path in self.files if "\ufffd" in path.name}
        if not damaged:
            return
        interesting = self._metadata_candidates(cancel)
        for index, path in enumerate(interesting):
            _check_cancel(cancel)
            if progress:
                progress(0, len(self.files), f"读取原名证据：{path.name}")
            try:
                with path.open("rb") as handle:
                    data = handle.read(MAX_METADATA_BYTES)
            except OSError:
                continue
            references = set()
            for encoding, offset in (("utf-8", 0), ("gbk", 0), ("utf-16-le", 0), ("utf-16-le", 1)):
                text = data[offset:].decode(encoding, errors="ignore")
                for candidate in REFERENCE_RE.findall(text):
                    stem, _ = split_filename(candidate)
                    if not _valid_basename(stem) or is_suspect(stem):
                        continue
                    references.add(stem)
            for stem in references:
                for actual, wrong in (("gbk", "utf-8"), ("utf-8", "gbk"), ("utf-8", "cp1252")):
                    try:
                        corrupt = stem.encode(actual, "strict").decode(wrong, "replace")
                    except UnicodeError:
                        continue
                    if corrupt in damaged:
                        self.metadata_names.setdefault(corrupt, {}).setdefault(stem, str(path))

    def _name(self, path: Path) -> tuple[Optional[str], str, str]:
        stem, suffix = split_filename(path.name)
        if "\ufffd" in stem:
            evidence = self.metadata_names.get(stem, {})
            if len(evidence) == 1:
                original, source = next(iter(evidence.items()))
                return original + suffix, "元数据原名（前向乱码匹配）", f"原名证据：{source}"
            if evidence:
                return None, "", "字符已经丢失，匹配到多个元数据原名，需人工确认"
            return None, "", "含 �：原始字节已丢失，未找到唯一元数据原名，请手动指定"
        repaired = _choose_repair(stem)
        if repaired and _valid_basename(repaired[0]):
            return repaired[0] + suffix, repaired[1], "严格可逆编码还原"
        if is_suspect(stem):
            return None, "", "疑似乱码，但未找到可确认的严格可逆编码对"
        return None, "", ""

    def _content(self, path: Path, destination_base: Path) -> tuple[Optional[RepairItem], str]:
        if path.suffix.lower() not in TEXT_EXTENSIONS:
            return None, ""
        try:
            if path.stat().st_size > MAX_CONTENT_BYTES:
                return None, "超出 5 MB 内容检测上限"
            with path.open("rb") as handle:
                data = handle.read(MAX_CONTENT_BYTES + 1)
            if len(data) > MAX_CONTENT_BYTES:
                return None, "文件在检测时变大，已超出 5 MB 上限"
        except OSError as error:
            return None, f"读取失败：{error}"
        if not data or (data.isascii() and not data.startswith((b"<\x00", b"\x00<"))):
            if b"\0" in data.rstrip(b"\0"):
                return None, "包含 NUL，疑似二进制文件"
            return None, ""
        text, encoding, error = _decode_text(data)
        if error or text is None:
            return None, error
        if "\ufffd" in text:
            return None, "文本含 �：原始字节已丢失，无法无损还原"
        repair = _choose_repair(text)
        if _bad_unicode(text) and not repair:
            return None, "解码后含控制字符或非法字符，需人工确认"
        unicode_encoding = encoding.startswith(("utf-8", "utf-16", "utf-32"))
        if repair:
            repaired_text, pair = repair
        elif unicode_encoding:
            return (None, "内容疑似乱码，未找到可信编码对") if is_suspect(text) else (None, "")
        elif is_suspect(text):
            return None, "解码后仍疑似乱码，需人工确认"
        else:
            repaired_text, pair = text, f"{encoding} -> utf-8"
        if path.suffix.lower() == ".xml":
            repaired_text = XML_DECLARATION.sub(lambda m: m.group(1) + "UTF-8" + m.group(3), repaired_text, count=1)
        return RepairItem("content", str(path), str(destination_base), pair, "内容修复后覆盖原文件；原件移入回收站", True, encoding,
                          repaired_text, hashlib.sha256(data).hexdigest()), ""

    def scan(self, progress: Optional[Callable] = None, cancel=None) -> "Scanner":
        self.fixable.clear()
        self.partial.clear()
        self.unrecognized.clear()
        self.files.clear()
        self.metadata_names.clear()
        self._collect(cancel)
        if self.scan_names:
            self._metadata(progress, cancel)
        # A name repair and a content repair for the same source intentionally
        # share one destination.  Different sources may never share a target.
        planned: dict[str, str] = {}
        total = len(self.files)
        for index, path in enumerate(self.files, 1):
            _check_cancel(cancel)
            if progress:
                progress(index - 1, total, str(path))
            source_key = os.path.normcase(str(path))
            destination = path
            if self.scan_names:
                stem, suffix = split_filename(path.name)
                if suffix.lower() == ".doc" and "\ufffd" in stem:
                    if path.name.startswith("~$"):
                        continue
                    heading = _word_name(path, stem)
                    if heading:
                        # A matching loss pattern cannot prove the original name.
                        # Binary Word files have no text conversion to schedule.
                        self.partial.append(PartialName(
                            str(path), recover_name_prefix(stem), heading + suffix,
                            "据 Word 首行推测，原名不确定，请核对", from_heading=True,
                        ))
                        if progress:
                            progress(index, total, str(path))
                        continue
                new_name, pair, reason = self._name(path)
                if new_name:
                    proposal = path.with_name(new_name)
                    key = os.path.normcase(str(proposal))
                    if proposal.exists() or key in planned:
                        self.unrecognized.append((str(path), "修复后的文件名已存在或存在重复目标"))
                    else:
                        self.fixable.append(RepairItem("name", str(path), str(proposal), pair, reason))
                        planned[key] = source_key
                        destination = proposal
                elif reason:
                    prefix = recover_name_prefix(path.name)
                    if prefix:
                        _, suffix = split_filename(path.name)
                        self.partial.append(PartialName(
                            str(path), prefix, f"{prefix}[乱码部分]{suffix}",
                            f"{reason}；可恢复前缀：{prefix}（前缀建议，需手动补全并确认）",
                        ))
                    else:
                        self.unrecognized.append((str(path), reason))
            if self.full:
                item, error = self._content(path, destination)
                if item:
                    key = os.path.normcase(item.new_path)
                    if key in planned and planned[key] != source_key:
                        self.unrecognized.append((str(path), "内容修复目标与其他文件的修复项冲突"))
                    else:
                        self.fixable.append(item)
                        planned[key] = source_key
                elif error:
                    self.unrecognized.append((str(path), error))
            if progress:
                progress(index, total, str(path))
        _check_cancel(cancel)
        return self
