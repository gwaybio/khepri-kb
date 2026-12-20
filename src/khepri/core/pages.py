"""Build the static GitHub Pages site for any Khepri-KB repository from README.md.

Single source of truth: README.md supplies the title, lead description,
live hero KPI stats (between <!-- STATS_START --> and <!-- STATS_END -->),
and full body documentation. Pure Python stdlib, except the optional rotating 3D hairball
GIF (`render_hairball_gif`), which needs the docs extra.
"""
from __future__ import annotations

import html
import re
import shutil
import tempfile
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from khepri.config import KhepriConfig

STATS_BLOCK_RE = re.compile(
    r"<!--\s*STATS_START\s*-->(.*?)<!--\s*STATS_END\s*-->",
    re.DOTALL,
)
FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*([^\s`~]*).*$")
HEADING_RE = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)(?:\s+#+\s*)?$")
HR_RE = re.compile(r"^ {0,3}([-*_])(?:\s*\1){2,}\s*$")
TABLE_DELIM_RE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
UL_ITEM_RE = re.compile(r"^(\s*)[-*+]\s+(.*)$")
OL_ITEM_RE = re.compile(r"^(\s*)(\d+)\.\s+(.*)$")
STANDALONE_IMAGE_RE = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)\s*$")
HTML_COMMENT_SINGLE_RE = re.compile(r"^\s*<!--.*?-->\s*$")
LEADING_EMOJI_RE = re.compile(r"^[^\w]+", re.UNICODE)

HAIRBALL_PNG_NAME = "graph_hairball.png"
HAIRBALL_GIF_NAME = "graph_hairball_3d.gif"
IMAGE_EXTENSIONS = {".png", ".svg", ".jpg", ".jpeg", ".webp", ".gif"}

# Khepri-KB Variation A emblem: 3D teal glass-marble beetle rolling a luminous sphere uphill
FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    "<defs>"
    '<radialGradient id="sky" cx="35%" cy="25%" r="75%">'
    '<stop offset="0%" stop-color="#e0f2fe"/>'
    '<stop offset="55%" stop-color="#38bdf8"/>'
    '<stop offset="100%" stop-color="#0f766e"/>'
    "</radialGradient>"
    '<radialGradient id="orb" cx="35%" cy="30%" r="70%">'
    '<stop offset="0%" stop-color="#ccfbf1"/>'
    '<stop offset="55%" stop-color="#2dd4bf"/>'
    '<stop offset="100%" stop-color="#0f766e"/>'
    "</radialGradient>"
    "</defs>"
    '<circle cx="16" cy="16" r="15" fill="url(#sky)" stroke="#0f766e" stroke-width="1.2"/>'
    '<path d="M2 21 Q16 14 30 22 A15 15 0 0 1 2 21 Z" fill="#0d4a45"/>'
    '<circle cx="11.5" cy="15.5" r="4.6" fill="url(#orb)" stroke="#99f6e4" stroke-width="0.6"/>'
    '<ellipse cx="20.5" cy="17.5" rx="4.2" ry="2.7" transform="rotate(-18 20.5 17.5)" fill="#062c2b"/>'
    '<circle cx="24.2" cy="16.2" r="1.4" fill="#062c2b"/>'
    '<path d="M16.5 16.5 L14.5 14.5 M18.5 19.5 L16.2 21.5 M21.5 19.5 L20.5 22.0" '
    'stroke="#062c2b" stroke-width="1.1" stroke-linecap="round"/>'
    '<ellipse cx="11.5" cy="7.5" rx="5.5" ry="2.1" transform="rotate(-18 11.5 7.5)" fill="#ffffff" opacity="0.35"/>'
    "</svg>"
)


@dataclass(frozen=True)
class StatItem:
    label: str
    value: str
    raw_value: str
    is_numeric: bool


@dataclass(frozen=True)
class TocItem:
    slug: str
    title: str


@dataclass(frozen=True)
class RenderedDocument:
    title: str
    lead_markdown: str
    lead_plain: str
    stats: list[StatItem]
    toc: list[TocItem]
    body_html: str
    local_images: list[str]


def make_favicon_data_uri() -> str:
    return "data:image/svg+xml," + urllib.parse.quote(FAVICON_SVG, safe="")


def strip_inline_markdown(text: str) -> str:
    result = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    result = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", result)
    result = re.sub(r"`([^`]+)`", r"\1", result)
    result = re.sub(r"\*\*(.+?)\*\*", r"\1", result)
    result = re.sub(r"__(.+?)__", r"\1", result)
    result = re.sub(r"\*(.+?)\*", r"\1", result)
    result = re.sub(r"(?<!\w)_(.+?)_(?!\w)", r"\1", result)
    result = re.sub(r"~~(.+?)~~", r"\1", result)
    return re.sub(r"\s+", " ", result).strip()


def slugify(text: str, seen: dict[str, int] | None = None) -> str:
    plain = strip_inline_markdown(text).lower()
    cleaned = re.sub(r"[^\w\s-]", "", plain)
    base = re.sub(r"\s+", "-", cleaned).strip("-") or "section"
    if seen is None:
        return base
    count = seen.get(base, 0)
    seen[base] = count + 1
    return base if count == 0 else f"{base}-{count}"


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith(r"\|"):
        stripped = stripped[:-1]
    cells: list[str] = []
    buf: list[str] = []
    in_code = False
    i = 0
    n = len(stripped)
    while i < n:
        ch = stripped[i]
        if ch == "\\" and i + 1 < n and stripped[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
            buf.append(ch)
            i += 1
            continue
        if ch == "|" and not in_code:
            cells.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def _parse_alignments(delim_line: str) -> list[str | None]:
    alignments: list[str | None] = []
    for cell in _split_table_row(delim_line):
        token = cell.strip()
        left = token.startswith(":")
        right = token.endswith(":")
        if left and right:
            alignments.append("center")
        elif right:
            alignments.append("right")
        elif left:
            alignments.append("left")
        else:
            alignments.append(None)
    return alignments


def _clean_stat_label(raw_label: str) -> str:
    plain = strip_inline_markdown(raw_label).strip()
    cleaned = LEADING_EMOJI_RE.sub("", plain).strip()
    return cleaned or plain


def parse_stats_block(markdown_text: str) -> tuple[list[StatItem], str]:
    match = STATS_BLOCK_RE.search(markdown_text)
    if not match:
        return [], markdown_text
    inner_lines = [ln.strip() for ln in match.group(1).splitlines() if ln.strip()]
    table_lines = [ln for ln in inner_lines if "|" in ln]
    stats: list[StatItem] = []
    if len(table_lines) >= 3 and TABLE_DELIM_RE.match(table_lines[1]):
        headers = _split_table_row(table_lines[0])
        values = _split_table_row(table_lines[2])
        for raw_label, raw_value in zip(headers, values):
            label = _clean_stat_label(raw_label)
            val_clean = strip_inline_markdown(raw_value).strip()
            if re.fullmatch(r"\d+", val_clean):
                formatted = f"{int(val_clean):,}"
                is_numeric = True
            else:
                formatted = val_clean
                is_numeric = False
            stats.append(
                StatItem(label=label, value=formatted, raw_value=val_clean, is_numeric=is_numeric)
            )
    stripped_md = (
        markdown_text[: match.start()].rstrip("\n")
        + "\n\n"
        + markdown_text[match.end() :].lstrip("\n")
    )
    return stats, stripped_md


def _is_table_start(lines: list[str], idx: int) -> bool:
    if idx + 1 >= len(lines):
        return False
    return "|" in lines[idx] and bool(TABLE_DELIM_RE.match(lines[idx + 1]))


def _starts_special_block(lines: list[str], idx: int) -> bool:
    line = lines[idx]
    if not line.strip():
        return False
    if HTML_COMMENT_SINGLE_RE.match(line) or line.lstrip().startswith("<!--"):
        return True
    if line.lstrip().startswith("<"):
        return True
    if FENCE_OPEN_RE.match(line) or HEADING_RE.match(line) or HR_RE.match(line):
        return True
    if line.lstrip().startswith(">") or UL_ITEM_RE.match(line) or OL_ITEM_RE.match(line):
        return True
    if STANDALONE_IMAGE_RE.match(line.strip()) or _is_table_start(lines, idx):
        return True
    return False


def extract_hero(markdown_text: str, default_title: str = "khepri-kb") -> tuple[str, str, str]:
    lines = markdown_text.splitlines()
    n = len(lines)
    idx = 0
    while idx < n and (
        not lines[idx].strip()
        or HTML_COMMENT_SINGLE_RE.match(lines[idx])
        or lines[idx].lstrip().startswith("<")
    ):
        idx += 1

    title = default_title
    if idx < n:
        m = HEADING_RE.match(lines[idx])
        if m and len(m.group(1)) == 1:
            title = m.group(2).strip()
            idx += 1

    while idx < n and not lines[idx].strip():
        idx += 1

    lead_lines: list[str] = []
    while idx < n:
        line = lines[idx]
        if not line.strip() or _starts_special_block(lines, idx):
            break
        lead_lines.append(line.strip())
        idx += 1

    lead_md = " ".join(lead_lines).strip()
    remaining = "\n".join(lines[idx:]).lstrip("\n")
    return title, lead_md, remaining


def rewrite_link_url(url: str, repo: str) -> tuple[str, bool]:
    cleaned = url.strip()
    if cleaned.startswith("#"):
        return cleaned, False
    if re.match(r"^(?:https?://|mailto:)", cleaned, re.IGNORECASE):
        return cleaned, True
    rel = cleaned.lstrip("./").lstrip("/")
    return f"https://github.com/{repo}/blob/main/{rel}", True


def _resolve_image_src(src: str, local_images: list[str]) -> str:
    cleaned = src.strip()
    if re.match(r"^(?:https?://|data:|/)", cleaned, re.IGNORECASE):
        return cleaned
    rel = cleaned[2:] if cleaned.startswith("./") else cleaned
    if rel not in local_images:
        local_images.append(rel)
    return rel


def _apply_emphasis(escaped_text: str) -> str:
    text = re.sub(r"\*\*(?!\s)(.+?)(?<!\s)\*\*", r"<strong>\1</strong>", escaped_text)
    text = re.sub(r"(?<!\w)__(?!\s)(.+?)(?<!\s)__(?!\w)", r"<strong>\1</strong>", text)
    text = re.sub(r"~~(?!\s)(.+?)(?<!\s)~~", r"<del>\1</del>", text)
    text = re.sub(r"(?<!\*)\*(?!\s)([^\*]+?)(?<!\s)\*(?!\*)", r"<em>\1</em>", text)
    text = re.sub(r"(?<!\w)_(?!\s)([^_]+?)(?<!\s)_(?!\w)", r"<em>\1</em>", text)
    return text


def render_inline(
    text: str,
    repo: str,
    local_images: list[str] | None = None,
) -> str:
    if local_images is None:
        local_images = []
    tokens: list[str] = []

    def stash(html_snippet: str) -> str:
        idx = len(tokens)
        tokens.append(html_snippet)
        return f"\x00TOK{idx}\x00"

    def replace_code(match: re.Match[str]) -> str:
        code_body = match.group(2)
        if code_body.startswith(" ") and code_body.endswith(" ") and code_body.strip():
            code_body = code_body[1:-1]
        return stash(f"<code>{html.escape(code_body, quote=False)}</code>")

    working = re.sub(r"(`+)(.+?)\1", replace_code, text)

    def replace_image(match: re.Match[str]) -> str:
        alt = html.escape(match.group(1), quote=True)
        src = html.escape(_resolve_image_src(match.group(2), local_images), quote=True)
        return stash(f'<img src="{src}" alt="{alt}" loading="lazy" />')

    working = re.sub(
        r"!\[([^\]]*)\]\(((?:[^\s()]+|\([^\s()]*\))+)(?:\s+\"[^\"]*\")?\)",
        replace_image,
        working,
    )

    def replace_link(match: re.Match[str]) -> str:
        raw_label = match.group(1)
        raw_url = match.group(2)
        resolved_url, is_external = rewrite_link_url(raw_url, repo)
        escaped_url = html.escape(resolved_url, quote=True)
        formatted_label = _apply_emphasis(html.escape(raw_label, quote=False))
        attrs = ' target="_blank" rel="noopener noreferrer"' if is_external else ""
        return stash(f'<a href="{escaped_url}"{attrs}>{formatted_label}</a>')

    working = re.sub(
        r"\[([^\]]+)\]\(((?:[^\s()]+|\([^\s()]*\))+)(?:\s+\"[^\"]*\")?\)",
        replace_link,
        working,
    )

    def replace_autolink(match: re.Match[str]) -> str:
        url = match.group(1)
        escaped = html.escape(url, quote=True)
        return stash(f'<a href="{escaped}" target="_blank" rel="noopener noreferrer">{escaped}</a>')

    working = re.sub(r"<(https?://[^>\s]+)>", replace_autolink, working)
    escaped = html.escape(working, quote=False)
    rendered = _apply_emphasis(escaped)

    token_pattern = re.compile(r"\x00TOK(\d+)\x00")
    while "\x00TOK" in rendered:
        rendered = token_pattern.sub(lambda m: tokens[int(m.group(1))], rendered)
    return rendered


class MarkdownRenderer:
    """Line-based GFM Markdown-to-HTML renderer for Khepri-KB Pages."""

    def __init__(self, repo: str) -> None:
        self.repo = repo
        self.toc: list[TocItem] = []
        self.local_images: list[str] = []
        self._slugs_seen: dict[str, int] = {}

    def render_blocks(self, text: str, *, wrap_sections: bool = False) -> str:
        lines = text.splitlines()
        n = len(lines)
        idx = 0
        out: list[str] = []
        section_open = False

        def close_section() -> None:
            nonlocal section_open
            if section_open:
                out.append("</section>")
                section_open = False

        while idx < n:
            line = lines[idx]
            if not line.strip():
                idx += 1
                continue

            if line.lstrip().startswith("<!--"):
                if "-->" in line:
                    idx += 1
                    continue
                idx += 1
                while idx < n and "-->" not in lines[idx]:
                    idx += 1
                idx += 1
                continue

            # Skip standalone HTML alignment wrappers (e.g. centered logo <p align="center">)
            if line.lstrip().startswith("<p") or line.lstrip().startswith("</p") or line.lstrip().startswith("<img"):
                idx += 1
                continue

            fence_match = FENCE_OPEN_RE.match(line)
            if fence_match:
                fence_chars = fence_match.group(1)
                lang = fence_match.group(2).strip().lower()
                idx += 1
                code_lines: list[str] = []
                close_re = re.compile(
                    rf"^ {{0,3}}{re.escape(fence_chars[0])}{{{len(fence_chars)},}}\s*$"
                )
                while idx < n and not close_re.match(lines[idx]):
                    code_lines.append(lines[idx])
                    idx += 1
                if idx < n:
                    idx += 1
                out.append(self._render_code_fence("\n".join(code_lines), lang))
                continue

            heading_match = HEADING_RE.match(line)
            if heading_match:
                level = len(heading_match.group(1))
                raw_title = heading_match.group(2).strip()
                plain_title = strip_inline_markdown(raw_title)
                slug = slugify(plain_title, self._slugs_seen)
                if wrap_sections and level == 2:
                    close_section()
                    out.append(f'<section class="doc-section" aria-labelledby="{slug}">')
                    section_open = True
                    self.toc.append(TocItem(slug=slug, title=plain_title))
                inline_html = render_inline(raw_title, self.repo, self.local_images)
                escaped_plain = html.escape(plain_title, quote=True)
                out.append(
                    f'<h{level} id="{slug}" class="doc-heading">'
                    f"{inline_html}"
                    f'<a class="heading-anchor" href="#{slug}" '
                    f'aria-label="Link to section {escaped_plain}">#</a>'
                    f"</h{level}>"
                )
                idx += 1
                continue

            if HR_RE.match(line):
                if wrap_sections:
                    close_section()
                out.append('<hr class="section-divider" />')
                idx += 1
                continue

            if _is_table_start(lines, idx):
                table_html, idx = self._parse_table(lines, idx)
                out.append(table_html)
                continue

            if line.lstrip().startswith(">"):
                bq_lines: list[str] = []
                while idx < n and lines[idx].lstrip().startswith(">"):
                    stripped = lines[idx].lstrip()[1:]
                    if stripped.startswith(" "):
                        stripped = stripped[1:]
                    bq_lines.append(stripped)
                    idx += 1
                inner_html = self.render_blocks("\n".join(bq_lines), wrap_sections=False)
                out.append(f'<blockquote class="callout">\n{inner_html}\n</blockquote>')
                continue

            img_match = STANDALONE_IMAGE_RE.match(line.strip())
            if img_match:
                alt_raw = img_match.group(1).strip()
                src_raw = img_match.group(2).strip()
                resolved_src = _resolve_image_src(src_raw, self.local_images)
                escaped_src = html.escape(resolved_src, quote=True)
                escaped_alt = html.escape(alt_raw, quote=True)
                caption_html = f"\n  <figcaption>{escaped_alt}</figcaption>" if alt_raw else ""
                out.append(
                    '<figure class="figure-card">\n'
                    f'  <button class="figure-trigger" type="button" '
                    f'data-lightbox-src="{escaped_src}" data-lightbox-alt="{escaped_alt}" '
                    f'aria-label="Zoom image: {escaped_alt}">\n'
                    f'    <img src="{escaped_src}" alt="{escaped_alt}" loading="lazy" />\n'
                    '    <span class="figure-zoom-badge">Click to zoom</span>\n'
                    "  </button>"
                    f"{caption_html}\n"
                    "</figure>"
                )
                idx += 1
                continue

            if UL_ITEM_RE.match(line) or OL_ITEM_RE.match(line):
                list_html, idx = self._parse_list(lines, idx)
                out.append(list_html)
                continue

            para_lines: list[str] = []
            while idx < n and lines[idx].strip() and not _starts_special_block(lines, idx):
                para_lines.append(lines[idx].strip())
                idx += 1
            out.append(f"<p>{render_inline(' '.join(para_lines), self.repo, self.local_images)}</p>")

        if wrap_sections:
            close_section()
        return "\n".join(out)

    def _render_code_fence(self, code: str, lang: str) -> str:
        if lang == "mermaid":
            escaped_attr = html.escape(code, quote=True)
            escaped_body = html.escape(code, quote=False)
            return (
                '<div class="mermaid-card">\n'
                '  <div class="mermaid-card-header">\n'
                '    <span class="code-lang">mermaid</span>\n'
                '    <span class="mermaid-hint">Interactive diagram</span>\n'
                "  </div>\n"
                '  <div class="mermaid-stage">\n'
                f'    <pre class="mermaid" data-mermaid="{escaped_attr}">{escaped_body}</pre>\n'
                "  </div>\n"
                "</div>"
            )
        lang_label = html.escape(lang or "text", quote=False)
        lang_class = re.sub(r"[^a-z0-9_-]", "", lang) or "text"
        escaped_code = html.escape(code, quote=False)
        return (
            '<div class="code-block">\n'
            '  <div class="code-header">\n'
            f'    <span class="code-lang">{lang_label}</span>\n'
            '    <button class="copy-btn" type="button" aria-label="Copy code">Copy</button>\n'
            "  </div>\n"
            f'  <pre><code class="language-{lang_class}">{escaped_code}</code></pre>\n'
            "</div>"
        )

    def _parse_table(self, lines: list[str], idx: int) -> tuple[str, int]:
        headers = _split_table_row(lines[idx])
        alignments = _parse_alignments(lines[idx + 1])
        idx += 2
        rows: list[list[str]] = []
        while idx < len(lines):
            row_line = lines[idx]
            if not row_line.strip() or "|" not in row_line:
                break
            if HEADING_RE.match(row_line) or FENCE_OPEN_RE.match(row_line):
                break
            rows.append(_split_table_row(row_line))
            idx += 1

        def align_attr(col_idx: int) -> str:
            if col_idx < len(alignments) and alignments[col_idx]:
                return f' style="text-align:{alignments[col_idx]}"'
            return ""

        thead_cells = "".join(
            f"<th{align_attr(i)}>{render_inline(cell, self.repo, self.local_images)}</th>"
            for i, cell in enumerate(headers)
        )
        tbody_rows = []
        for row in rows:
            padded = row + [""] * max(0, len(headers) - len(row))
            tds = "".join(
                f"<td{align_attr(i)}>{render_inline(cell, self.repo, self.local_images)}</td>"
                for i, cell in enumerate(padded[: len(headers)])
            )
            tbody_rows.append(f"      <tr>{tds}</tr>")
        return (
            '<div class="table-wrap">\n'
            "  <table>\n"
            f"    <thead>\n      <tr>{thead_cells}</tr>\n    </thead>\n"
            f"    <tbody>\n" + "\n".join(tbody_rows) + "\n    </tbody>\n"
            "  </table>\n"
            "</div>"
        ), idx

    def _parse_list(self, lines: list[str], idx: int) -> tuple[str, int]:
        first_ul = UL_ITEM_RE.match(lines[idx])
        first_ol = OL_ITEM_RE.match(lines[idx])
        is_ordered = first_ol is not None
        base_indent = len((first_ol or first_ul).group(1))  # type: ignore[union-attr]
        start_num = int(first_ol.group(2)) if first_ol else 1
        items: list[list[str]] = []
        n = len(lines)

        while idx < n:
            line = lines[idx]
            if is_ordered:
                m = OL_ITEM_RE.match(line)
                if not m or len(m.group(1)) != base_indent:
                    break
                content_indent = len(m.group(1)) + len(m.group(2)) + 2
                item_lines = [m.group(3)]
            else:
                m = UL_ITEM_RE.match(line)
                if not m or len(m.group(1)) != base_indent:
                    break
                content_indent = len(m.group(1)) + 2
                item_lines = [m.group(2)]
            idx += 1

            while idx < n:
                nxt = lines[idx]
                if not nxt.strip():
                    look = idx
                    while look < n and not lines[look].strip():
                        look += 1
                    if look >= n:
                        idx = look
                        break
                    after = lines[look]
                    sib = OL_ITEM_RE.match(after) if is_ordered else UL_ITEM_RE.match(after)
                    if sib and len(sib.group(1)) == base_indent:
                        idx = look
                        break
                    if len(after) - len(after.lstrip(" ")) >= min(content_indent, base_indent + 2):
                        item_lines.append("")
                        idx = look
                        continue
                    idx = look
                    items.append(item_lines)
                    return self._format_list_html(items, is_ordered, start_num), idx

                sib = OL_ITEM_RE.match(nxt) if is_ordered else UL_ITEM_RE.match(nxt)
                if sib and len(sib.group(1)) == base_indent:
                    break
                leading = len(nxt) - len(nxt.lstrip(" "))
                if leading > base_indent:
                    item_lines.append(nxt[min(leading, content_indent) :])
                    idx += 1
                elif not _starts_special_block(lines, idx):
                    item_lines.append(nxt.strip())
                    idx += 1
                else:
                    break
            items.append(item_lines)

        return self._format_list_html(items, is_ordered, start_num), idx

    def _format_list_html(
        self, items: list[list[str]], is_ordered: bool, start_num: int
    ) -> str:
        tag = "ol" if is_ordered else "ul"
        open_tag = f'<ol start="{start_num}">' if is_ordered and start_num != 1 else f"<{tag}>"
        rendered_items: list[str] = []
        for item_lines in items:
            has_nested = any(
                not ln.strip()
                or UL_ITEM_RE.match(ln)
                or OL_ITEM_RE.match(ln)
                or FENCE_OPEN_RE.match(ln)
                or ln.lstrip().startswith(">")
                for ln in item_lines[1:]
            )
            if has_nested:
                inner = self.render_blocks("\n".join(item_lines), wrap_sections=False)
                rendered_items.append(f"  <li>\n{inner}\n  </li>")
            else:
                joined = " ".join(ln.strip() for ln in item_lines if ln.strip())
                rendered_items.append(f"  <li>{render_inline(joined, self.repo, self.local_images)}</li>")
        return f"{open_tag}\n" + "\n".join(rendered_items) + f"\n</{tag}>"


def render_markdown_document(
    markdown_text: str, repo: str, *, default_title: str = "khepri-kb"
) -> RenderedDocument:
    stats, without_stats = parse_stats_block(markdown_text)
    title, lead_md, body_md = extract_hero(without_stats, default_title=default_title)
    renderer = MarkdownRenderer(repo=repo)
    body_html = renderer.render_blocks(body_md, wrap_sections=True)
    return RenderedDocument(
        title=title,
        lead_markdown=lead_md,
        lead_plain=strip_inline_markdown(lead_md),
        stats=stats,
        toc=renderer.toc,
        body_html=body_html,
        local_images=renderer.local_images,
    )


def render_hero_stats_html(stats: list[StatItem]) -> str:
    if not stats:
        return ""
    cards: list[str] = []
    for idx, stat in enumerate(stats):
        val_cls = "kpi-value" if stat.is_numeric else "kpi-value kpi-value-text"
        cards.append(
            f'      <div class="kpi-card kpi-accent-{idx % 5}">\n'
            '        <div class="kpi-label">\n'
            '          <span class="kpi-dot" aria-hidden="true"></span>\n'
            f"          <span>{html.escape(stat.label, quote=False)}</span>\n"
            "        </div>\n"
            f'        <div class="{val_cls}">{html.escape(stat.value, quote=False)}</div>\n'
            "      </div>"
        )
    return '    <div class="kpi-grid" aria-label="Live knowledge base progress">\n' + "\n".join(cards) + "\n    </div>"


def render_toc_html(toc: list[TocItem]) -> tuple[str, str]:
    if not toc:
        return "", ""
    desktop_items = "\n".join(
        f'          <li><a class="toc-link" href="#{html.escape(item.slug, quote=True)}">'
        f"{html.escape(item.title, quote=False)}</a></li>"
        for item in toc
    )
    desktop_toc = (
        '    <aside class="toc-rail" aria-label="On this page">\n'
        '      <p class="toc-title">On this page</p>\n'
        '      <ul class="toc-list">\n'
        f"{desktop_items}\n"
        "      </ul>\n"
        "    </aside>"
    )
    mobile_items = "\n".join(
        f'          <li><a href="#{html.escape(item.slug, quote=True)}">'
        f"{html.escape(item.title, quote=False)}</a></li>"
        for item in toc
    )
    mobile_toc = (
        '      <details class="mobile-toc">\n'
        "        <summary>On this page</summary>\n"
        '        <ul class="mobile-toc-list">\n'
        f"{mobile_items}\n"
        "        </ul>\n"
        "      </details>"
    )
    return desktop_toc, mobile_toc


def derive_site_url(repo: str) -> str:
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner}.github.io/{name}/"
    return f"https://{repo}.github.io/"


def build_site(
    repo_root: Path,
    cfg: KhepriConfig,
    *,
    readme_path: Path | None = None,
    template_path: Path | None = None,
    assets_dir: Path | None = None,
    output_dir: Path | None = None,
    hairball_gif: Path | None = None,
    render_hairball_gif: bool = False,
    hairball_gif_frames: int = 80,
) -> Path:
    """Build the complete static site into `_site/` and return `index.html` path.

    The Pages-only rotating 3D hairball GIF replaces the README's static `docs/graph_hairball.png` when
    one is available: `hairball_gif` (an existing file), else a freshly rendered one when
    `render_hairball_gif` is true (needs `uv sync --extra docs`), else `docs/graph_hairball_3d.gif` if
    present in the repository. The GIF is never written into the repository itself.
    """
    root = repo_root.resolve()
    readme = readme_path or (root / "README.md")
    template = template_path or (root / "site" / "template.html")
    assets = assets_dir or (root / "site" / "assets")
    out = output_dir or (root / "_site")
    repo = cfg.project.github_repo

    markdown_text = readme.read_text(encoding="utf-8")
    template_text = template.read_text(encoding="utf-8")

    doc = render_markdown_document(markdown_text, repo=repo, default_title=cfg.project.slug)
    title_plain = strip_inline_markdown(doc.title)
    hero_title_html = render_inline(doc.title, repo=repo, local_images=doc.local_images)
    hero_lead_html = (
        f'<p class="hero-lead">{render_inline(doc.lead_markdown, repo=repo, local_images=doc.local_images)}</p>'
        if doc.lead_markdown
        else ""
    )
    hero_stats_html = render_hero_stats_html(doc.stats)
    desktop_toc, mobile_toc = render_toc_html(doc.toc)

    repo_url = f"https://github.com/{repo}"
    site_url = derive_site_url(repo)
    og_image_rel = (
        "docs/logo.png"
        if (root / "docs" / "logo.png").is_file()
        else (doc.local_images[0] if doc.local_images else "docs/logo.png")
    )
    og_image_url = urllib.parse.urljoin(site_url, og_image_rel)
    page_title = f"{title_plain} — Open {cfg.disease.short_name} Knowledge Graph"
    meta_desc = doc.lead_plain or (
        f"An agentic AI knowledge base compiling {cfg.disease.name} biology and clinical outcomes."
    )

    replacements = {
        "{{PAGE_TITLE}}": html.escape(page_title, quote=True),
        "{{TITLE_PLAIN}}": html.escape(title_plain, quote=True),
        "{{DISEASE_SHORT}}": html.escape(cfg.disease.short_name, quote=True),
        "{{META_DESCRIPTION}}": html.escape(meta_desc, quote=True),
        "{{SITE_URL}}": html.escape(site_url, quote=True),
        "{{OG_IMAGE_URL}}": html.escape(og_image_url, quote=True),
        "{{FAVICON_DATA_URI}}": make_favicon_data_uri(),
        "{{REPO_URL}}": html.escape(repo_url, quote=True),
        "{{HERO_TITLE_HTML}}": hero_title_html,
        "{{HERO_LEAD_HTML}}": hero_lead_html,
        "{{HERO_STATS}}": hero_stats_html,
        "{{MOBILE_TOC}}": mobile_toc,
        "{{DESKTOP_TOC}}": desktop_toc,
        "{{CONTENT}}": doc.body_html,
    }

    rendered_html = template_text
    for placeholder, value in replacements.items():
        rendered_html = rendered_html.replace(placeholder, value)

    tmp_gif_dir: Path | None = None
    gif_source: Path | None = None
    if hairball_gif is not None and Path(hairball_gif).is_file():
        gif_source = Path(hairball_gif)
    elif render_hairball_gif:
        from khepri.core.graph_plots import generate_graph_overview_figures

        tmp_gif_dir = Path(tempfile.mkdtemp(prefix="khepri-gif-"))
        generate_graph_overview_figures(
            root, cfg, gif_output=tmp_gif_dir / HAIRBALL_GIF_NAME, gif_only=True, gif_frames=hairball_gif_frames
        )
        if (tmp_gif_dir / HAIRBALL_GIF_NAME).is_file():
            gif_source = tmp_gif_dir / HAIRBALL_GIF_NAME
    elif hairball_gif is None and (root / "docs" / HAIRBALL_GIF_NAME).is_file():
        gif_source = root / "docs" / HAIRBALL_GIF_NAME
    if gif_source is not None:
        rendered_html = rendered_html.replace(f'src="docs/{HAIRBALL_PNG_NAME}"', f'src="docs/{HAIRBALL_GIF_NAME}"')

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    index_path = out / "index.html"
    index_path.write_text(rendered_html, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")

    if assets.exists():
        shutil.copytree(assets, out / "assets")

    docs_dir = root / "docs"
    if docs_dir.is_dir():
        for img_file in sorted(docs_dir.iterdir()):
            if img_file.is_file() and img_file.suffix.lower() in IMAGE_EXTENSIONS:
                dest = out / "docs" / img_file.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(img_file, dest)

    if gif_source is not None:
        gif_dest = out / "docs" / HAIRBALL_GIF_NAME
        gif_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(gif_source, gif_dest)
    if tmp_gif_dir is not None:
        shutil.rmtree(tmp_gif_dir, ignore_errors=True)

    for rel_img in doc.local_images:
        candidate = (root / rel_img).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            continue
        if candidate.is_file():
            dest = out / rel_img
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, dest)

    return index_path
