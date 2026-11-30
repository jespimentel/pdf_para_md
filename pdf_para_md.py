from dataclasses import dataclass
from pathlib import Path
import io
import os
import re
import shutil
import subprocess
from typing import Callable, Optional

import pymupdf
from PIL import Image
import pytesseract

try:
    import tiktoken  # type: ignore
except ImportError:
    tiktoken = None


# =====================================================================
# CONFIGURAÇÃO LOCAL (ALTERE AQUI CONFORME SUA PASTA)
# =====================================================================
INPUT_DIR = r"C:\Users\jepim\Downloads"
SUBFOLDER_NAME = "md_saida"
DEFAULT_THRESHOLD = 600
DEFAULT_CLEAN_WHITESPACE = True
DEFAULT_JOIN_BROKEN_LINES = True
OCR_LANGUAGE = "por"
OCR_PSM = 3
RENDER_DPI = 300
# =====================================================================

_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*•+]|\d+[.)])\s+")
_MARKER_OR_SEP_RE = re.compile(r"^(?:|---)\s*$")
_END_PUNCTUATION = (".", "!", "?", ":", ";")


@dataclass
class TextMetrics:
    chars: int
    words: int
    estimated_tokens: int
    token_method: str


@dataclass
class FileReport:
    pdf_name: str
    md_name: str
    pdf_size_bytes: int
    md_size_bytes: int
    threshold: int
    clean_whitespace: bool
    join_broken_lines: bool
    total_pages: int
    processed_pages: int
    native_pages: int
    ocr_pages: int
    pending_pages: int
    metrics: TextMetrics
    skipped: bool = False
    cancelled: bool = False
    error: Optional[str] = None


def format_file_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    kb = num_bytes / 1024
    if kb < 1024:
        return f"{kb:.1f} KB"
    mb = kb / 1024
    return f"{mb:.2f} MB"


def validate_threshold(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(
            "O limiar de texto nativo deve ser um número inteiro positivo maior que zero."
        )
    return value


def estimate_tokens(text: str, encoding_name: str = "o200k_base") -> tuple[int, str]:
    if not text:
        return 0, "estimativa (chars/3.5)"

    if tiktoken is not None:
        try:
            enc = tiktoken.get_encoding(encoding_name)
            return len(enc.encode(text)), f"tiktoken ({encoding_name})"
        except Exception:
            pass

    words = len(re.findall(r"\S+", text))
    by_chars = len(text) / 3.5
    by_words = words * 1.35
    est = max(1, int(round((by_chars + by_words) / 2)))
    return est, "estimativa local (chars/3.5 e palavras*1.35)"


def compute_metrics(text: str, encoding_name: str = "o200k_base") -> TextMetrics:
    chars = len(text)
    words = len(re.findall(r"\S+", text))
    tokens, method = estimate_tokens(text, encoding_name=encoding_name)
    return TextMetrics(
        chars=chars,
        words=words,
        estimated_tokens=tokens,
        token_method=method,
    )


def join_mid_sentence_lines(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if len(lines) <= 1:
        return normalized

    merged: list[str] = []
    for line in lines:
        if not merged:
            merged.append(line)
            continue

        prev = merged[-1]
        prev_stripped = prev.rstrip()
        curr_stripped = line.lstrip()

        can_merge = (
            bool(prev_stripped)
            and bool(curr_stripped)
            and not _MARKER_OR_SEP_RE.match(prev_stripped)
            and not _MARKER_OR_SEP_RE.match(curr_stripped)
            and not _LIST_ITEM_RE.match(curr_stripped)
            and not prev_stripped.endswith(_END_PUNCTUATION)
            and curr_stripped[0].islower()
        )

        if can_merge:
            if prev_stripped.endswith("-") and not prev_stripped.endswith("--"):
                merged[-1] = prev_stripped[:-1] + curr_stripped
            else:
                merged[-1] = prev_stripped + " " + curr_stripped
        else:
            merged.append(line)

    return "\n".join(merged)


def normalize_whitespace_for_llm(
    text: str,
    join_broken_lines: bool = DEFAULT_JOIN_BROKEN_LINES,
) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[ \t]+(\n)", r"\1", cleaned)
    cleaned = re.sub(r"(\n)[ \t]+", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = cleaned.strip()

    if join_broken_lines:
        cleaned = join_mid_sentence_lines(cleaned)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        cleaned = cleaned.strip()

    return cleaned


def find_tesseract_cmd() -> Optional[str]:
    """Localiza o executável do Tesseract.

    Ordem: variável de ambiente TESSERACT_CMD, PATH e, por fim, as pastas
    padrão de instalação (por usuário, sem admin, e para todos os usuários).
    """
    env_cmd = os.environ.get("TESSERACT_CMD")
    if env_cmd and Path(env_cmd).is_file():
        return env_cmd

    path_cmd = shutil.which("tesseract")
    if path_cmd:
        return path_cmd

    candidates = []
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        candidates.append(
            Path(local_appdata) / "Programs" / "Tesseract-OCR" / "tesseract.exe"
        )
    candidates.append(Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def ensure_tesseract_available(lang: str = OCR_LANGUAGE) -> None:
    tesseract_cmd = find_tesseract_cmd()
    if not tesseract_cmd:
        raise RuntimeError(
            "Tesseract não encontrado (PATH, TESSERACT_CMD ou pastas padrão). "
            "Veja a seção 'Instalar o Tesseract' do README.md."
        )
    pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    try:
        proc = subprocess.run(
            [tesseract_cmd, "--list-langs"],
            capture_output=True,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"Falha ao consultar idiomas do Tesseract: {exc}") from exc

    installed_langs = {
        line.strip()
        for line in proc.stdout.splitlines()[1:]
        if line.strip()
    }
    if lang not in installed_langs:
        raise RuntimeError(
            f"Pacote de idioma '{lang}' não encontrado no Tesseract. "
            f"Idiomas disponíveis: {sorted(installed_langs)}"
        )


def render_page_rgb_png_bytes(page: pymupdf.Page, dpi: int = RENDER_DPI) -> bytes:
    zoom = dpi / 72.0
    matrix = pymupdf.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=matrix, colorspace=pymupdf.csRGB, alpha=False)
    return pix.tobytes("png")


def run_ocr_on_png_bytes(
    png_bytes: bytes,
    lang: str = OCR_LANGUAGE,
    psm: int = OCR_PSM,
) -> tuple[bool, str]:
    try:
        with Image.open(io.BytesIO(png_bytes)) as img:
            rgb_img = img.convert("RGB")
            config = f"--psm {psm}"
            text = pytesseract.image_to_string(rgb_img, lang=lang, config=config)
        cleaned = text.strip()
        if not cleaned:
            return False, ""
        return True, text
    except Exception:
        return False, ""


def format_page_markdown(
    page_number: int,
    source: str,
    body: str,
    clean_whitespace: bool = DEFAULT_CLEAN_WHITESPACE,
    join_broken_lines: bool = DEFAULT_JOIN_BROKEN_LINES,
) -> str:
    header = f"<!-- página {page_number} | fonte: {source} -->"
    if clean_whitespace:
        content_body = normalize_whitespace_for_llm(
            body, join_broken_lines=join_broken_lines
        )
    elif join_broken_lines:
        content_body = join_mid_sentence_lines(body)
    else:
        content_body = body

    if source == "pendente":
        native_part = content_body.strip()
        if native_part:
            return f"{header}\n\n{native_part}\n\n> **OCR PENDENTE**"
        return f"{header}\n\n> **OCR PENDENTE**"
    return f"{header}\n\n{content_body}"


def _build_markdown_from_blocks(page_blocks: list[str]) -> str:
    content = "\n\n---\n\n".join(page_blocks)
    if page_blocks:
        content += "\n"
    return content


def process_pdf_bytes(
    pdf_bytes: bytes,
    pdf_filename: str,
    output_dir: Path,
    threshold: int = DEFAULT_THRESHOLD,
    clean_whitespace: bool = DEFAULT_CLEAN_WHITESPACE,
    join_broken_lines: bool = DEFAULT_JOIN_BROKEN_LINES,
    should_cancel: Optional[Callable[[int, int], bool]] = None,
    on_progress: Optional[Callable[[str, int, int, str], None]] = None,
) -> tuple[Path, FileReport]:
    threshold = validate_threshold(threshold)
    output_dir.mkdir(parents=True, exist_ok=True)

    pdf_size_bytes = len(pdf_bytes)
    md_path = output_dir / f"{Path(pdf_filename).stem}.md"
    final_blocks: list[str] = []

    native_count = 0
    ocr_count = 0
    pending_count = 0
    processed_count = 0
    cancelled = False

    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        total_pages = len(doc)
        for index in range(total_pages):
            page_num = index + 1

            if should_cancel and should_cancel(page_num, total_pages):
                cancelled = True
                break

            page = doc[index]
            native_text = page.get_text("text")
            native_len = len(native_text.strip())

            if native_len >= threshold:
                source = "texto nativo"
                final_body = native_text
                native_count += 1
            else:
                png_bytes = render_page_rgb_png_bytes(page, dpi=RENDER_DPI)
                ocr_ok, ocr_text = run_ocr_on_png_bytes(
                    png_bytes, lang=OCR_LANGUAGE, psm=OCR_PSM
                )
                if ocr_ok:
                    source = "Tesseract"
                    final_body = ocr_text
                    ocr_count += 1
                else:
                    source = "pendente"
                    final_body = native_text
                    pending_count += 1

            final_blocks.append(
                format_page_markdown(
                    page_number=page_num,
                    source=source,
                    body=final_body,
                    clean_whitespace=clean_whitespace,
                    join_broken_lines=join_broken_lines,
                )
            )
            processed_count += 1

            if on_progress:
                on_progress(pdf_filename, page_num, total_pages, source)
    finally:
        doc.close()

    final_md = _build_markdown_from_blocks(final_blocks)
    md_path.write_text(final_md, encoding="utf-8")
    md_size_bytes = (
        md_path.stat().st_size if md_path.exists() else len(final_md.encode("utf-8"))
    )

    metrics = compute_metrics(final_md)

    report = FileReport(
        pdf_name=pdf_filename,
        md_name=md_path.name,
        pdf_size_bytes=pdf_size_bytes,
        md_size_bytes=md_size_bytes,
        threshold=threshold,
        clean_whitespace=clean_whitespace,
        join_broken_lines=join_broken_lines,
        total_pages=total_pages,
        processed_pages=processed_count,
        native_pages=native_count,
        ocr_pages=ocr_count,
        pending_pages=pending_count,
        metrics=metrics,
        cancelled=cancelled,
    )
    return md_path, report


def print_final_report(
    reports: list[FileReport],
    threshold: int,
    clean_whitespace: bool,
    join_broken_lines: bool,
) -> None:
    print("\n" + "=" * 66)
    print("RELATÓRIO FINAL DE CONVERSÃO (PDF -> MARKDOWN)")
    print("=" * 66)
    print(f"Limiar de texto nativo utilizado : {threshold} caracteres")
    print(
        "Limpeza de espaços/quebras     : "
        f"{'Ativada' if clean_whitespace else 'Desativada'}"
    )
    print(
        "União de linhas no meio de frase: "
        f"{'Ativada' if join_broken_lines else 'Desativada'}"
    )
    print(f"Arquivos processados           : {len(reports)}")
    print("-" * 66)

    total_pdf_bytes = 0
    total_md_bytes = 0
    total_tokens = 0

    for rep in reports:
        total_pdf_bytes += rep.pdf_size_bytes
        total_md_bytes += rep.md_size_bytes
        total_tokens += rep.metrics.estimated_tokens

        size_ratio = (
            (rep.md_size_bytes / rep.pdf_size_bytes) * 100
            if rep.pdf_size_bytes > 0
            else 0.0
        )

        print(f"Arquivo PDF : {rep.pdf_name}")
        print(f"Arquivo MD  : {rep.md_name}")
        print(
            f"Tamanho     : PDF {format_file_size(rep.pdf_size_bytes)} -> "
            f"MD {format_file_size(rep.md_size_bytes)} ({size_ratio:.1f}% do PDF)"
        )
        print(f"Limiar      : {rep.threshold} caracteres")
        print(f"Páginas     : {rep.processed_pages}/{rep.total_pages}")
        print(
            f"Origens     : texto nativo={rep.native_pages} | "
            f"Tesseract={rep.ocr_pages} | pendente={rep.pending_pages}"
        )
        print(
            f"Tokens (est.): ~{rep.metrics.estimated_tokens:,} "
            f"[{rep.metrics.token_method}]".replace(",", ".")
        )
        if rep.cancelled:
            print("Status      : Cancelado entre páginas")
        elif rep.error:
            print(f"Status      : Erro ({rep.error})")
        else:
            print("Status      : Concluído")
        print("-" * 66)

    if len(reports) > 1:
        print(
            f"TOTAL GERAL : PDF {format_file_size(total_pdf_bytes)} -> "
            f"MD {format_file_size(total_md_bytes)} | "
            f"Estimativa total: ~{total_tokens:,} tokens".replace(",", ".")
        )
        print("=" * 66)


def _describe_pdf_open_error(pdf_path: Path, size_bytes: int, exc: Exception) -> str:
    if size_bytes == 0:
        reason = "arquivo vazio (0 bytes)"
    else:
        reason = (
            "PDF corrompido/incompleto, protegido por senha ou arquivo que não é um PDF válido"
        )
    return f"{exc} [{reason} | tamanho: {format_file_size(size_bytes)} | caminho: {pdf_path}]"


def run_folder_pdf_to_md(
    input_dir: str | Path,
    subfolder_name: str = SUBFOLDER_NAME,
    threshold: int = DEFAULT_THRESHOLD,
    clean_whitespace: bool = DEFAULT_CLEAN_WHITESPACE,
    join_broken_lines: bool = DEFAULT_JOIN_BROKEN_LINES,
) -> list[FileReport]:
    threshold = validate_threshold(threshold)
    ensure_tesseract_available(OCR_LANGUAGE)

    src_dir = Path(input_dir)
    if not src_dir.exists() or not src_dir.is_dir():
        raise FileNotFoundError(
            f"Pasta de entrada não encontrada ou inválida: '{src_dir}'"
        )

    out_dir = src_dir / subfolder_name
    out_dir.mkdir(parents=True, exist_ok=True)

    pdf_files = sorted(
        p for p in src_dir.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"
    )

    print(f"Pasta de origem                : {src_dir.resolve()}")
    print(f"Subpasta de saída (.md)        : {out_dir.resolve()}")
    print(f"Limiar configurado             : {threshold} caracteres")
    print(
        "Limpeza de espaços/quebras     : "
        f"{'Ativada' if clean_whitespace else 'Desativada'}"
    )
    print(
        "União de linhas no meio de frase: "
        f"{'Ativada' if join_broken_lines else 'Desativada'}"
    )

    if not pdf_files:
        print("Nenhum arquivo PDF encontrado na pasta.")
        return []

    reports: list[FileReport] = []
    skipped_count = 0
    error_count = 0

    def handle_progress(
        pdf_name: str, page_num: int, total_pages: int, source: str
    ) -> None:
        print(
            f"[{pdf_name}] Página {page_num}/{total_pages} -> {source}",
            flush=True,
        )

    for pdf_path in pdf_files:
        md_path = out_dir / f"{pdf_path.stem}.md"
        if md_path.exists():
            print(
                f"Ignorando '{pdf_path.name}' (já processado em '{md_path.name}')."
            )
            skipped_count += 1
            continue

        pdf_size_bytes = 0
        try:
            pdf_bytes = pdf_path.read_bytes()
            pdf_size_bytes = len(pdf_bytes)
            _, report = process_pdf_bytes(
                pdf_bytes=pdf_bytes,
                pdf_filename=pdf_path.name,
                output_dir=out_dir,
                threshold=threshold,
                clean_whitespace=clean_whitespace,
                join_broken_lines=join_broken_lines,
                on_progress=handle_progress,
            )
            reports.append(report)
        except Exception as exc:
            error_count += 1
            detailed_error = _describe_pdf_open_error(pdf_path, pdf_size_bytes, exc)
            print(
                f"\n[ERRO NO ARQUIVO] '{pdf_path.name}' -> {detailed_error}",
                flush=True,
            )
            reports.append(
                FileReport(
                    pdf_name=pdf_path.name,
                    md_name=md_path.name,
                    pdf_size_bytes=pdf_size_bytes,
                    md_size_bytes=0,
                    threshold=threshold,
                    clean_whitespace=clean_whitespace,
                    join_broken_lines=join_broken_lines,
                    total_pages=0,
                    processed_pages=0,
                    native_pages=0,
                    ocr_pages=0,
                    pending_pages=0,
                    metrics=compute_metrics(""),
                    error=detailed_error,
                )
            )

    success_count = len(reports) - error_count
    print(
        f"\nResumo da pasta: {len(pdf_files)} PDF(s) encontrados | "
        f"{success_count} processado(s) com sucesso | "
        f"{error_count} com erro | {skipped_count} já existente(s)."
    )

    if reports:
        print_final_report(
            reports,
            threshold=threshold,
            clean_whitespace=clean_whitespace,
            join_broken_lines=join_broken_lines,
        )
    else:
        print("Nenhum PDF novo para processar.")

    return reports


def main() -> None:
    try:
        run_folder_pdf_to_md(
            input_dir=INPUT_DIR,
            subfolder_name=SUBFOLDER_NAME,
            threshold=DEFAULT_THRESHOLD,
            clean_whitespace=DEFAULT_CLEAN_WHITESPACE,
            join_broken_lines=DEFAULT_JOIN_BROKEN_LINES,
        )
    except Exception as exc:
        print(f"\nErro crítico durante a execução: {exc}")
    finally:
        input("\nPressione Enter para sair...")


if __name__ == "__main__":
    main()