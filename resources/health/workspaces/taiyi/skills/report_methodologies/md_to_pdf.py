"""Markdown → PDF converter for Taiyi diagnostic reports.

Uses Python markdown + WeasyPrint. Designed for Chinese-heavy content
with tables, code blocks, and emoji.
"""

from __future__ import annotations

import argparse
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

import markdown
from weasyprint import HTML


# ── CSS for Chinese diagnostic reports ─────────────────────────

CSS_STYLE = """
@page {
  size: A4;
  margin: 2cm 2.2cm 2cm 2.2cm;
  @bottom-center {
    content: "— " counter(page) " —";
    font-family: 'WenQuanYi Zen Hei', 'Droid Sans Fallback', sans-serif;
    font-size: 9pt;
    color: #999;
  }
}

body {
  font-family: 'WenQuanYi Zen Hei', 'Droid Sans Fallback', sans-serif;
  font-size: 11pt;
  line-height: 1.7;
  color: #222;
}

h1 { font-size: 18pt; margin-top: 1.2em; margin-bottom: 0.5em; color: #1a1a2e; border-bottom: 2px solid #e0e0e0; padding-bottom: 4px; }
h2 { font-size: 15pt; margin-top: 1.1em; margin-bottom: 0.4em; color: #16213e; border-bottom: 1px solid #e8e8e8; padding-bottom: 3px; }
h3 { font-size: 13pt; margin-top: 1em; margin-bottom: 0.3em; color: #0f3460; }
h4 { font-size: 12pt; margin-top: 0.8em; margin-bottom: 0.2em; color: #333; }

p { margin: 0.4em 0; }

table {
  border-collapse: collapse;
  width: 100%;
  margin: 0.6em 0 1em 0;
  font-size: 10pt;
  page-break-inside: auto;
}

thead { display: table-header-group; }
tr { page-break-inside: avoid; page-break-after: auto; }

th {
  background-color: #f0f4f8;
  font-weight: 600;
  text-align: center;
  padding: 6px 8px;
  border: 1px solid #ccc;
}

td {
  padding: 5px 8px;
  border: 1px solid #ddd;
  vertical-align: top;
}

tr:nth-child(even) { background-color: #fafbfc; }

code {
  background-color: #f5f5f5;
  padding: 1px 4px;
  border-radius: 3px;
  font-family: 'DejaVu Sans Mono', 'WenQuanYi Zen Hei Mono', monospace;
  font-size: 9.5pt;
}

pre {
  background-color: #f5f5f5;
  border: 1px solid #e0e0e0;
  border-radius: 4px;
  padding: 10px 14px;
  overflow-x: auto;
  font-size: 9.5pt;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-all;
}

pre code {
  background: none;
  padding: 0;
  border-radius: 0;
}

blockquote {
  border-left: 4px solid #ffa726;
  margin: 0.6em 0;
  padding: 6px 14px;
  background-color: #fff8e1;
  color: #555;
}

strong { color: #1a1a2e; }

ul, ol { margin: 0.3em 0; padding-left: 1.8em; }
li { margin: 0.15em 0; }

hr { border: none; border-top: 1px solid #e0e0e0; margin: 1em 0; }

a { color: #1565c0; text-decoration: none; }

img { max-width: 100%; height: auto; }
"""


def _strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences."""
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _fix_markdown_tables(md_text: str) -> str:
    """Ensure table alignment markers have sufficient dashes for markdown parser."""
    lines = md_text.split("\n")
    fixed = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            # Check if it's a separator line (only |, :, -, space)
            inner = stripped[1:-1]
            if re.match(r"^[\s\-:|]+$", inner):
                # Normalize: ensure each column has at least 3 dashes
                cols = [c.strip() for c in inner.split("|")]
                # Some legacy reports accidentally emitted more separator
                # cells than their header.  Markdown then renders the entire
                # table as literal pipes.  The header is authoritative.
                if fixed:
                    previous = fixed[-1].strip()
                    if previous.startswith("|") and previous.endswith("|"):
                        header_count = len(previous[1:-1].split("|"))
                        if len(cols) > header_count:
                            cols = cols[:header_count]
                        elif len(cols) < header_count:
                            cols.extend(["---"] * (header_count - len(cols)))
                fixed_cols = []
                for c in cols:
                    c = c.replace(" ", "")
                    if ":" in c:
                        # Alignment markers like :---: or :---
                        left = ":" if c.startswith(":") else ""
                        right = ":" if c.endswith(":") else ""
                        dash_count = max(len(c.replace(":", "")), 3)
                        fixed_cols.append(f"{left}{'-' * dash_count}{right}")
                    else:
                        dash_count = max(len(c), 3)
                        fixed_cols.append("-" * dash_count)
                fixed.append("|" + "|".join(fixed_cols) + "|")
                continue
        fixed.append(line)
    return "\n".join(fixed)


def convert_md_to_pdf(
    md_path: str | Path,
    pdf_path: str | Path | None = None,
    *,
    css_extra: str = "",
) -> Path:
    """Convert a Markdown report to PDF.

    Args:
        md_path: Path to the Markdown report file.
        pdf_path: Output PDF path. If None, auto-generate from md_path
                  with timestamp suffix.
        css_extra: Additional CSS to append to the default stylesheet.

    Returns:
        Path to the generated PDF file.

    Raises:
        FileNotFoundError: If md_path does not exist.
        RuntimeError: If conversion fails.
    """
    md_file = Path(md_path).resolve()
    if not md_file.is_file():
        raise FileNotFoundError(f"Markdown 文件不存在: {md_file}")

    # Read and preprocess
    raw = md_file.read_text(encoding="utf-8")
    raw = _strip_ansi(raw)
    raw = _fix_markdown_tables(raw)

    # Convert MD → HTML
    md_parser = markdown.Markdown(
        extensions=[
            "tables",
            "fenced_code",
            "codehilite",
            "toc",
            "nl2br",
        ]
    )
    html_body = md_parser.convert(raw)

    # Build full HTML document
    full_css = CSS_STYLE + "\n" + css_extra
    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<style>
{full_css}
</style>
</head>
<body>
{html_body}
</body>
</html>"""

    # Determine output path
    if pdf_path is None:
        pdf_file = _derive_pdf_path(md_file)
    else:
        pdf_file = Path(pdf_path).resolve()

    pdf_file.parent.mkdir(parents=True, exist_ok=True)

    # Render PDF
    try:
        # Resolve package-local chart references (for example
        # ``assets/battery_balance_trend.png``) from the Markdown directory.
        # Use the Markdown file itself as the base document URL.  A directory
        # URI without a trailing slash is interpreted as a file URL and would
        # incorrectly resolve ``assets/...`` from the parent directory.
        HTML(string=html_doc, base_url=md_file.as_uri()).write_pdf(pdf_file)
    except Exception as exc:
        raise RuntimeError(f"PDF 生成失败: {exc}") from exc

    return pdf_file


def auto_pdf_from_report(report_path: str | Path) -> Optional[Path]:
    """Convenience: auto-generate PDF alongside a report, using a clean
    filename based on report timestamp.

    Returns the PDF path on success, None if conversion fails.
    """
    try:
        pdf_path = _derive_pdf_path(report_path)
        return convert_md_to_pdf(report_path, pdf_path)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("PDF 自动生成失败: %s", exc)
        return None


def _derive_pdf_path(report_path: str | Path) -> Path:
    """Derive a clean PDF filename: 诊断报告_YYYY-MM-DD_HHmmss.pdf"""
    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    report = Path(report_path)
    return report.parent / f"诊断报告_{timestamp}.pdf"


# ── CLI ────────────────────────────────────────────────────────


def main() -> int:
    parser = argparse.ArgumentParser(
        description="太乙 Markdown 诊断报告 → PDF 转换器"
    )
    parser.add_argument("report", help="Markdown 报告文件路径")
    parser.add_argument(
        "-o", "--output",
        default=None,
        help="输出 PDF 路径（默认：诊断报告_YYYY-MM-DD_HHmmss.pdf）",
    )
    args = parser.parse_args()

    try:
        pdf = convert_md_to_pdf(args.report, args.output)
    except Exception as exc:
        print(f"❌ 转换失败: {exc}")
        return 1

    print(f"✅ PDF 已生成: {pdf}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
