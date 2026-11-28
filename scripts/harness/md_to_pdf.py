#!/usr/bin/env python3
"""Render post.md to post.pdf via HTML + headless Chrome.

Stdlib-only markdown subset: headings, paragraphs, unordered/ordered
lists, fenced code blocks, inline code, bold, italic, links, GFM
tables, blockquotes, horizontal rules. The PDF step uses the local
Chrome binary (~/workspace/chrome/chrome-linux64/chrome) in headless
mode with --print-to-pdf; no network is involved.

Usage: python3 scripts/harness/md_to_pdf.py [post.md] [post.pdf]
Defaults: post.md / post.pdf in the pack root.
"""
import html
import os
import re
import subprocess
import sys

PACK = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHROME = os.path.expanduser("~/workspace/chrome/chrome-linux64/chrome")

CSS = """
body { font-family: Georgia, 'Times New Roman', serif; font-size: 11pt;
       line-height: 1.5; color: #111; margin: 2.5cm 2cm; max-width: 100%; }
h1 { font-size: 20pt; border-bottom: 2px solid #111; padding-bottom: 6px; }
h2 { font-size: 15pt; border-bottom: 1px solid #999; padding-bottom: 4px;
     margin-top: 1.4em; }
h3 { font-size: 12.5pt; margin-top: 1.2em; }
code { font-family: 'DejaVu Sans Mono', monospace; font-size: 9.5pt;
       background: #f2f2f2; padding: 0 3px; }
pre { background: #f2f2f2; padding: 10px; overflow-x: auto;
      font-size: 9pt; line-height: 1.35; white-space: pre-wrap; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; margin: 0.8em 0; font-size: 9.5pt;
        width: 100%; }
th, td { border: 1px solid #999; padding: 4px 6px; text-align: left;
         vertical-align: top; }
th { background: #e8e8e8; }
blockquote { border-left: 3px solid #999; margin-left: 0; padding-left: 12px;
             color: #333; }
a { color: #0645ad; }
li { margin-bottom: 2px; }
"""


def inline(text):
    text = html.escape(text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)
    return text


def is_table_row(line):
    return line.strip().startswith("|") and line.strip().endswith("|")


def parse_table(lines, i):
    rows = []
    while i < len(lines) and is_table_row(lines[i]):
        cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
        rows.append(cells)
        i += 1
    if len(rows) < 2:
        return None, i
    sep = rows[1]
    if not all(re.match(r"^:?-{3,}:?$", c) for c in sep):
        return None, i
    out = ["<table>", "<thead><tr>"]
    for c in rows[0]:
        out.append("<th>%s</th>" % inline(c))
    out.append("</tr></thead><tbody>")
    for r in rows[2:]:
        out.append("<tr>")
        for c in r:
            out.append("<td>%s</td>" % inline(c))
        out.append("</tr>")
    out.append("</tbody></table>")
    return "\n".join(out), i


def md_to_html(text):
    lines = text.split("\n")
    out = []
    i = 0
    in_code = False
    code_buf = []
    para = []

    def flush_para():
        if para:
            out.append("<p>%s</p>" % inline(" ".join(para)))
            para.clear()

    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            if in_code:
                out.append("<pre><code>%s</code></pre>"
                           % html.escape("\n".join(code_buf)))
                code_buf = []
                in_code = False
            else:
                flush_para()
                in_code = True
            i += 1
            continue
        if in_code:
            code_buf.append(line)
            i += 1
            continue
        m = re.match(r"^(#{1,3})\s+(.*)$", line)
        if m:
            flush_para()
            level = len(m.group(1))
            out.append("<h%d>%s</h%d>" % (level, inline(m.group(2)), level))
            i += 1
            continue
        if line.strip() in ("---", "***"):
            flush_para()
            out.append("<hr>")
            i += 1
            continue
        if line.startswith("> "):
            flush_para()
            out.append("<blockquote><p>%s</p></blockquote>"
                       % inline(line[2:]))
            i += 1
            continue
        if is_table_row(line):
            table, i = parse_table(lines, i)
            if table is not None:
                flush_para()
                out.append(table)
                continue
        if re.match(r"^(\s*)[-*]\s+", line):
            flush_para()
            items = []
            while i < len(lines) and re.match(r"^(\s*)[-*]\s+", lines[i]):
                items.append("<li>%s</li>"
                             % inline(re.sub(r"^(\s*)[-*]\s+", "", lines[i])))
                i += 1
            out.append("<ul>%s</ul>" % "".join(items))
            continue
        if re.match(r"^\s*\d+\.\s+", line):
            flush_para()
            items = []
            while i < len(lines) and re.match(r"^\s*\d+\.\s+", lines[i]):
                items.append("<li>%s</li>"
                             % inline(re.sub(r"^\s*\d+\.\s+", "", lines[i])))
                i += 1
            out.append("<ol>%s</ol>" % "".join(items))
            continue
        if line.strip() == "":
            flush_para()
            i += 1
            continue
        para.append(line.strip())
        i += 1
    flush_para()
    return "\n".join(out)


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(PACK, "post.md")
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(PACK, "post.pdf")
    with open(src, encoding="utf-8") as fh:
        md = fh.read()
    body = md_to_html(md)
    html_doc = ("<!DOCTYPE html><html><head><meta charset='utf-8'>"
                "<style>%s</style></head><body>%s</body></html>"
                % (CSS, body))
    tmp_html = dst + ".tmp.html"
    with open(tmp_html, "w", encoding="utf-8") as fh:
        fh.write(html_doc)
    try:
        proc = subprocess.run(
            [CHROME, "--headless", "--no-sandbox", "--disable-gpu",
             "--disable-dev-shm-usage", "--no-pdf-header-footer",
             "--print-to-pdf=%s" % dst, "file://%s" % tmp_html],
            capture_output=True, text=True, timeout=120)
        if proc.returncode != 0 or not os.path.exists(dst):
            print("Chrome PDF render failed: %s" % proc.stderr[-2000:],
                  file=sys.stderr)
            return 1
        size = os.path.getsize(dst)
        with open(dst, "rb") as fh:
            header = fh.read(8)
        assert header.startswith(b"%PDF-"), "not a PDF: %r" % header
        print("rendered %s (%d bytes, header %s)" % (dst, size, header))
        return 0
    finally:
        os.remove(tmp_html)


if __name__ == "__main__":
    sys.exit(main())
