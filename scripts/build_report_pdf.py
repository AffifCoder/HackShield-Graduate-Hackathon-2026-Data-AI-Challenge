"""Build VeriClaim_Report.pdf from REPORT.md (markdown -> HTML -> headless Chromium).

Usage: python scripts/build_report_pdf.py
Needs: pip install markdown playwright && playwright install chromium
"""
from pathlib import Path

import markdown
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

CSS = """
@page { size: Letter; margin: 18mm 16mm; }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 10.5pt; line-height: 1.45; color: #1b1b1b; }
h1 { color: #00008F; font-size: 22pt; border-bottom: 3px solid #FF1721; padding-bottom: 6px; }
h2 { color: #00008F; font-size: 15pt; margin-top: 22px; border-bottom: 1px solid #d0d4e4; padding-bottom: 3px; }
h3 { color: #00008F; font-size: 12pt; margin-top: 16px; }
table { border-collapse: collapse; width: 100%; margin: 8px 0 12px; font-size: 9.5pt; page-break-inside: avoid; }
th, td { border: 1px solid #c9cddc; padding: 4px 6px; text-align: left; vertical-align: top; }
th { background: #00008F; color: #fff; }
tr:nth-child(even) td { background: #f3f4f9; }
code { font-family: Consolas, monospace; font-size: 9pt; background: #f1f2f6; padding: 0 3px; }
pre { background: #f1f2f6; padding: 8px; font-size: 8.5pt; line-height: 1.3; white-space: pre-wrap; page-break-inside: avoid; }
pre code { background: none; padding: 0; }
img { display: block; max-width: 100%; max-height: 210mm; margin: 10px auto 4px; border: 1px solid #c9cddc; page-break-inside: avoid; }
p:has(> img) + p > em { display: block; text-align: center; font-size: 9pt; color: #555; }
"""


def main() -> None:
    md = (ROOT / "REPORT.md").read_text(encoding="utf-8")
    body = markdown.markdown(md, extensions=["tables", "fenced_code", "sane_lists"])
    html = f'<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><base href="{ROOT.as_uri()}/"><style>{CSS}</style></head><body>{body}</body></html>'
    out = ROOT / "VeriClaim_Report.pdf"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        tmp = ROOT / "results" / ".report-build.html"
        tmp.write_text(html, encoding="utf-8")
        page.goto(tmp.as_uri(), wait_until="load")
        page.pdf(path=str(out), format="Letter", print_background=True,
                 display_header_footer=True, header_template="<span></span>",
                 footer_template='<div style="font-size:8px;width:100%;text-align:center;color:#777">'
                                 'VeriClaim · AccessAI · <span class="pageNumber"></span>/<span class="totalPages"></span></div>',
                 margin={"top": "18mm", "bottom": "18mm", "left": "16mm", "right": "16mm"})
        browser.close()
    tmp.unlink(missing_ok=True)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
