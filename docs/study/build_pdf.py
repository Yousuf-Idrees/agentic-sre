"""Build OpsPilot_Study_Book.pdf from the markdown parts in this folder."""
import asyncio, pathlib, markdown
from playwright.async_api import async_playwright
HERE = pathlib.Path(__file__).parent
import re
md = "\n".join(p.read_text() for p in sorted(HERE.glob("0*.md")))
LIST = re.compile(r"^(\s*)([-*]|\d+\.) ")
lines, out = md.split("\n"), []
for ln in lines:
    m = LIST.match(ln)
    if m and len(m.group(1)) in (2, 3):  # nested items: python-markdown needs 4 spaces
        ln = "    " + ln.lstrip()
    if m and out and out[-1].strip() and not LIST.match(out[-1]) and not out[-1].startswith(" "):
        out.append("")  # python-markdown needs a blank line before a list
    out.append(ln)
md = "\n".join(out)
body = markdown.markdown(md, extensions=["tables", "fenced_code", "toc"])
css = """
@page { size: A4; margin: 18mm 16mm 18mm 16mm; }
body { font-family: 'DejaVu Sans', Arial, sans-serif; font-size: 10.5pt; line-height: 1.45; color: #1d1d1f; }
h1 { font-size: 19pt; color: #0b3d6e; border-bottom: 2px solid #0b3d6e; padding-bottom: 4px; margin-top: 26px; page-break-before: always; }
h1:first-of-type { page-break-before: avoid; font-size: 24pt; }
h2 { font-size: 13.5pt; color: #0b3d6e; margin-top: 18px; }
h3 { font-size: 11.5pt; margin-top: 14px; color: #222; }
table { border-collapse: collapse; width: 100%; margin: 8px 0; font-size: 9.3pt; page-break-inside: avoid; }
th, td { border: 1px solid #c9d2dc; padding: 4px 6px; vertical-align: top; text-align: left; }
th { background: #e8eef5; }
code { font-family: 'DejaVu Sans Mono', monospace; font-size: 9pt; background: #f2f4f7; padding: 0 2px; }
pre { background: #f2f4f7; padding: 8px; font-size: 9pt; white-space: pre-wrap; }
blockquote { border-left: 4px solid #e0a100; background: #fff8e6; margin: 10px 0; padding: 6px 10px; }
hr { display: none; }
"""
html = f"<html><head><meta charset='utf-8'><style>{css}</style></head><body>{body}</body></html>"
(HERE / "OpsPilot_Study_Book.html").write_text(html)
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page()
        await pg.set_content(html, wait_until="load")
        await pg.pdf(path=str(HERE / "OpsPilot_Study_Book.pdf"), format="A4", print_background=True,
                     display_header_footer=True, header_template="<span></span>",
                     footer_template="<div style='font-size:8px;width:100%;text-align:center;color:#888'>OpsPilot study book — page <span class='pageNumber'></span> / <span class='totalPages'></span></div>",
                     margin={"top": "16mm", "bottom": "16mm", "left": "14mm", "right": "14mm"})
        await b.close()
asyncio.run(main())
