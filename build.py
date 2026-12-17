#!/usr/bin/env python3
"""Zero-dependency static site generator for https://blog.joelg.pro.

Reads Markdown posts with YAML-style frontmatter from ./posts/*.md
and writes static HTML, CSS, JS, RSS, and sitemap into ./dist/.

Usage:
    python3 build.py
"""

from __future__ import annotations

import datetime as dt
import html
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).parent
POSTS_DIR = ROOT / "posts"
STATIC_DIR = ROOT / "static"
DIST_DIR = ROOT / "dist"

SITE_URL = "https://blog.joelg.pro"
PORTFOLIO_URL = "https://joelg.pro"
HEADSHOT_URL = "https://joelg.pro/assets/joel-headshot.jpg"
RESUME_URL = "https://joelg.pro/assets/Joel_Garcia_IT_Resume.pdf"


@dataclass
class Post:
    slug: str
    title: str
    date: str
    summary: str
    stack: str
    category: str
    tags: list[str]
    takeaway: str
    read_minutes: int
    body_html: str


def parse_frontmatter(raw: str) -> tuple[dict[str, object], str]:
    if not raw.startswith("---\n"):
        return {}, raw
    end = raw.find("\n---\n", 4)
    if end == -1:
        return {}, raw
    fm_block = raw[4:end]
    body = raw[end + 5 :]
    meta: dict[str, object] = {}
    current_list_key: str | None = None

    for line in fm_block.splitlines():
        if re.match(r"^\s*-\s+", line) and current_list_key:
            val = re.sub(r"^\s*-\s+", "", line).strip().strip('"').strip("'")
            meta.setdefault(current_list_key, []).append(val)  # type: ignore[union-attr]
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            v = v.strip()
            if not v:
                meta[k] = []
                current_list_key = k
            else:
                current_list_key = None
                if v.startswith("[") and v.endswith("]"):
                    meta[k] = [x.strip().strip('"').strip("'") for x in v[1:-1].split(",") if x.strip()]
                else:
                    meta[k] = v.strip('"').strip("'")
    return meta, body


def render_inline(text: str) -> str:
    # Protect inline code first
    tokens: list[str] = []

    def stash_code(m: re.Match) -> str:
        tokens.append(f"<code>{html.escape(m.group(1))}</code>")
        return f"\x00CODE{len(tokens) - 1}\x00"

    text = re.sub(r"`([^`]+)`", stash_code, text)
    text = html.escape(text)
    # Links [label](url)
    text = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+|/[^)\s]+)\)",
        r'<a href="\2" target="_blank" rel="noopener">\1</a>',
        text,
    )
    # Bold & Italic
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", text)

    for i, tok in enumerate(tokens):
        text = text.replace(f"\x00CODE{i}\x00", tok)
    return text


def render_markdown(md: str) -> str:
    lines = md.splitlines()
    out: list[str] = []
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]

        # Blank line
        if not line.strip():
            i += 1
            continue

        # Fenced code block
        if line.strip().startswith("```"):
            lang = line.strip()[3:].strip() or "text"
            code_lines: list[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1  # skip closing ```
            escaped_code = html.escape("\n".join(code_lines))
            out.append(
                f'<div class="code-block">'
                f'<div class="code-header"><span class="mono">{html.escape(lang)}</span>'
                f'<button class="copy-btn" type="button">Copy</button></div>'
                f"<pre><code>{escaped_code}</code></pre></div>"
            )
            continue

        # Headings
        hm = re.match(r"^(#{2,4})\s+(.*)$", line)
        if hm:
            lvl = len(hm.group(1))
            out.append(f"<h{lvl}>{render_inline(hm.group(2).strip())}</h{lvl}>")
            i += 1
            continue

        # Horizontal rule
        if re.match(r"^\s*---+\s*$", line):
            out.append("<hr />")
            i += 1
            continue

        # Callouts / Blockquotes
        if line.lstrip().startswith(">"):
            q_lines: list[str] = []
            while i < n and lines[i].lstrip().startswith(">"):
                q_lines.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            first = q_lines[0] if q_lines else ""
            cm = re.match(r"^\[!(NOTE|TIP|WARNING)\]\s*(.*)$", first, re.I)
            if cm:
                kind = cm.group(1).upper()
                cls = {"TIP": "callout callout-tip", "WARNING": "callout callout-warn"}.get(kind, "callout")
                title = cm.group(2).strip() or kind
                body_p = " ".join(q_lines[1:]).strip()
                out.append(
                    f'<div class="{cls}"><div class="callout-title">{html.escape(title)}</div>'
                    f"<p>{render_inline(body_p)}</p></div>"
                )
            else:
                out.append(f'<div class="callout"><p>{render_inline(" ".join(q_lines))}</p></div>')
            continue

        # Markdown table
        if "|" in line and i + 1 < n and re.match(r"^\s*\|?[\s:-]+\|[\s|:-]+$", lines[i + 1]):
            headers = [c.strip() for c in line.strip().strip("|").split("|")]
            i += 2  # skip header + separator
            rows: list[list[str]] = []
            while i < n and "|" in lines[i] and lines[i].strip():
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            th_html = "".join(f"<th>{render_inline(h)}</th>" for h in headers)
            tr_html = "".join(
                "<tr>" + "".join(f"<td>{render_inline(c)}</td>" for c in r) + "</tr>"
                for r in rows
            )
            out.append(f'<div class="table-wrap"><table><thead><tr>{th_html}</tr></thead><tbody>{tr_html}</tbody></table></div>')
            continue

        # Unordered list
        if re.match(r"^\s*[-*]\s+", line):
            items: list[str] = []
            while i < n and re.match(r"^\s*[-*]\s+", lines[i]):
                items.append(re.sub(r"^\s*[-*]\s+", "", lines[i]).strip())
                i += 1
            out.append("<ul>" + "".join(f"<li>{render_inline(it)}</li>" for it in items) + "</ul>")
            continue

        # Ordered list
        if re.match(r"^\s*\d+\.\s+", line):
            items = []
            while i < n and re.match(r"^\s*\d+\.\s+", lines[i]):
                items.append(re.sub(r"^\s*\d+\.\s+", "", lines[i]).strip())
                i += 1
            out.append("<ol>" + "".join(f"<li>{render_inline(it)}</li>" for it in items) + "</ol>")
            continue

        # Paragraph
        p_lines: list[str] = []
        while (
            i < n
            and lines[i].strip()
            and not lines[i].strip().startswith("```")
            and not re.match(r"^(#{2,4})\s+", lines[i])
            and not lines[i].lstrip().startswith(">")
            and not re.match(r"^\s*([-*]|\d+\.)\s+", lines[i])
            and not re.match(r"^\s*---+\s*$", lines[i])
        ):
            p_lines.append(lines[i].strip())
            i += 1
        out.append(f"<p>{render_inline(' '.join(p_lines))}</p>")

    return "\n".join(out)


def page_shell(title: str, description: str, content: str, canonical: str, asset_prefix: str = "") -> str:
    return f"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(title)}</title>
  <meta name="description" content="{html.escape(description)}" />
  <link rel="canonical" href="{html.escape(canonical)}" />
  <meta property="og:title" content="{html.escape(title)}" />
  <meta property="og:description" content="{html.escape(description)}" />
  <meta property="og:image" content="{HEADSHOT_URL}" />
  <meta property="og:type" content="website" />
  <link rel="icon" type="image/jpeg" href="{HEADSHOT_URL}" />
  <link rel="alternate" type="application/rss+xml" title="Joel Garcia — IT Lab Notes &amp; Runbooks" href="{SITE_URL}/rss.xml" />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="{asset_prefix}styles.css" />
  <script>
    (function(){{var t=localStorage.getItem('joelg-theme');if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t);}})();
  </script>
</head>
<body>
  <div class="status-bar">
    <div class="container status-inner">
      <div class="status-left">
        <span class="status-dot"></span>
        <span class="mono">STATUS: Available for IT Support / Helpdesk Roles (South Florida &amp; Remote)</span>
      </div>
      <div class="status-right mono">
        <span>LOC: Doral, FL</span>
        <span class="divider">|</span>
        <span>CERT: CompTIA A+</span>
      </div>
    </div>
  </div>

  <header class="navbar">
    <div class="container nav-inner">
      <a href="{asset_prefix or './'}" class="brand mono">
        <span class="brand-prompt">&gt;_</span> blog.joelg<span class="brand-accent">.pro</span>
      </a>
      <nav class="nav-links">
        <a href="{PORTFOLIO_URL}" class="nav-portfolio">&larr; Portfolio (joelg.pro)</a>
        <a href="{asset_prefix or './'}">Lab Notes</a>
        <a href="{asset_prefix}rss.xml">RSS</a>
        <a href="mailto:hire@joelg.pro">hire@joelg.pro</a>
      </nav>
      <div class="nav-actions">
        <button id="theme-toggle" class="icon-btn" aria-label="Toggle color theme" title="Toggle Dark/Light Mode">
          <svg class="sun-icon" xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/></svg>
          <svg class="moon-icon" xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>
        </button>
        <a href="{RESUME_URL}" target="_blank" rel="noopener" class="btn btn-primary btn-sm">Resume (PDF)</a>
      </div>
    </div>
  </header>

  <main>
{content}
  </main>

  <footer class="site-footer">
    <div class="container footer-inner">
      <div class="mono">&copy; {dt.date.today().year} Joel Garcia &middot; CompTIA A+ IT Support Specialist / Helpdesk</div>
      <div class="footer-links mono">
        <a href="{PORTFOLIO_URL}">joelg.pro</a>
        <a href="{RESUME_URL}" target="_blank" rel="noopener">Resume PDF</a>
        <a href="mailto:hire@joelg.pro">hire@joelg.pro</a>
        <a href="tel:+17866838863">786-683-8863</a>
      </div>
    </div>
  </footer>

  <script src="{asset_prefix}app.js"></script>
</body>
</html>
"""


def load_posts() -> list[Post]:
    posts: list[Post] = []
    for path in sorted(POSTS_DIR.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        meta, body = parse_frontmatter(raw)
        words = len(re.findall(r"\S+", body))
        read_min = max(2, round(words / 210))
        tags = meta.get("tags", [])
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        posts.append(
            Post(
                slug=path.stem,
                title=str(meta.get("title", path.stem)),
                date=str(meta.get("date", "2026-12-16")),
                summary=str(meta.get("summary", "")),
                stack=str(meta.get("stack", "")),
                category=str(meta.get("category", "Lab Note")),
                tags=list(tags),
                takeaway=str(meta.get("takeaway", "")),
                read_minutes=read_min,
                body_html=render_markdown(body),
            )
        )
    # Sort newest first
    posts.sort(key=lambda p: (p.date, p.slug), reverse=True)
    return posts


def build_index(posts: list[Post]) -> str:
    all_tags = sorted({t for p in posts for t in p.tags})
    tag_buttons = ['<button class="filter-btn active" data-tag="all" type="button">all</button>'] + [
        f'<button class="filter-btn" data-tag="{html.escape(t.lower())}" type="button">{html.escape(t)}</button>'
        for t in all_tags
    ]

    cards: list[str] = []
    for p in posts:
        pills = "".join(f'<span class="pill mono">{html.escape(t)}</span>' for t in p.tags)
        search_blob = f"{p.title} {p.summary} {p.stack} {' '.join(p.tags)} {p.date}"
        cards.append(
            f'<article class="post-card" data-tags="{html.escape(",".join(t.lower() for t in p.tags))}" data-search="{html.escape(search_blob)}">'
            f'<div class="post-meta mono"><span>{html.escape(p.date)}</span><span class="pill pill-accent">{html.escape(p.category)}</span><span>{p.read_minutes} min read</span></div>'
            f'<h2><a href="posts/{html.escape(p.slug)}/">{html.escape(p.title)}</a></h2>'
            f'<p class="post-summary">{html.escape(p.summary)}</p>'
            f'<div class="post-stack mono"><strong>STACK:</strong> {html.escape(p.stack)}</div>'
            f'<div class="post-tags">{pills}</div>'
            f'<a class="post-footer-link mono" href="posts/{html.escape(p.slug)}/">Read Runbook &rarr;</a>'
            f"</article>"
        )

    content = f"""
    <section class="blog-hero">
      <div class="container">
        <div class="hero-top">
          <img src="{HEADSHOT_URL}" alt="Joel Garcia" class="hero-avatar" width="60" height="60" />
          <div>
            <div class="mono" style="font-size:0.85rem;color:var(--green);font-weight:600;">JOEL GARCIA &middot; DORAL, FL</div>
            <div style="display:flex;gap:0.45rem;flex-wrap:wrap;margin-top:0.25rem;">
              <span class="pill pill-accent">CompTIA A+ Certified</span>
              <span class="pill">Network+ (In Progress)</span>
              <span class="pill">IT Support Specialist / Helpdesk</span>
            </div>
          </div>
        </div>
        <h1>IT <span class="gradient-text">Lab Notes &amp; Runbooks.</span></h1>
        <p class="hero-lead">
          Practical troubleshooting logs, step-by-step Linux/Docker fixes, reverse-proxy security hardening, and operational documentation from my home lab—written the way I document tickets on the helpdesk: <strong>Problem &rarr; Root Cause &rarr; Commands &rarr; Verification.</strong>
        </p>
      </div>
    </section>

    <section class="container">
      <div class="controls">
        <div class="tag-filters">{"".join(tag_buttons)}</div>
        <input id="search-input" class="search-input" type="search" placeholder="grep lab notes..." aria-label="Search lab notes" />
      </div>

      <div class="post-grid">
        {"".join(cards)}
        <div id="empty-state" class="empty-state mono" style="display:none;">No lab notes match that filter. Try clearing the search or selecting "all".</div>
      </div>
    </section>
"""
    return page_shell(
        title="blog.joelg.pro | Joel Garcia — IT Lab Notes & Runbooks",
        description="Practical IT Support Lab Notes & Runbooks by Joel Garcia (CompTIA A+ Certified IT Support Specialist): Linux, Docker, Caddy HTTPS, UFW, monitoring, and root-cause troubleshooting.",
        content=content,
        canonical=f"{SITE_URL}/",
        asset_prefix="",
    )


def build_post_page(p: Post, prev_post: Post | None, next_post: Post | None) -> str:
    pills = "".join(f'<span class="pill mono">{html.escape(t)}</span>' for t in p.tags)

    nav_cards: list[str] = []
    if prev_post:
        nav_cards.append(
            f'<a class="post-nav-card" href="../{html.escape(prev_post.slug)}/">'
            f'<div class="runbook-label mono">&larr; Older Runbook</div>'
            f'<div style="font-weight:600;">{html.escape(prev_post.title)}</div></a>'
        )
    if next_post:
        nav_cards.append(
            f'<a class="post-nav-card" href="../{html.escape(next_post.slug)}/">'
            f'<div class="runbook-label mono">Newer Runbook &rarr;</div>'
            f'<div style="font-weight:600;">{html.escape(next_post.title)}</div></a>'
        )

    content = f"""
    <article>
      <header class="article-header">
        <div class="container-narrow">
          <a class="back-link mono" href="../../">&larr; All Lab Notes</a>
          <div class="post-meta mono" style="justify-content:flex-start;gap:0.75rem;margin-bottom:0.75rem;">
            <span>{html.escape(p.date)}</span>
            <span class="pill pill-accent">{html.escape(p.category)}</span>
            <span>{p.read_minutes} min read</span>
          </div>
          <h1>{html.escape(p.title)}</h1>
          <p class="article-summary">{html.escape(p.summary)}</p>
          <div class="post-tags">{pills}</div>

          <div class="runbook-card">
            <div class="runbook-item">
              <span class="runbook-label mono">Environment / Stack</span>
              <span class="mono">{html.escape(p.stack)}</span>
            </div>
            <div class="runbook-item">
              <span class="runbook-label mono">Key Takeaway</span>
              <span>{html.escape(p.takeaway)}</span>
            </div>
          </div>
        </div>
      </header>

      <div class="container-narrow prose">
        {p.body_html}
      </div>

      <div class="container-narrow">
        <div class="post-nav">{"".join(nav_cards)}</div>

        <aside class="author-card">
          <img src="{HEADSHOT_URL}" alt="Joel Garcia" width="68" height="68" />
          <div class="author-info">
            <div style="font-weight:700;">Joel Garcia <span class="pill pill-green mono" style="margin-left:0.35rem;">Open to Work</span></div>
            <p>CompTIA A+ Certified <strong>IT Support Specialist / Helpdesk Technician</strong> in Doral, FL (South Florida Onsite/Hybrid &amp; Remote). Experienced in Active Directory, Microsoft Entra ID, M365, Intune, ConnectWise, and Linux/Docker homelab troubleshooting.</p>
          </div>
          <div style="display:flex;gap:0.5rem;flex-wrap:wrap;">
            <a href="{PORTFOLIO_URL}" class="btn btn-secondary btn-sm">Portfolio</a>
            <a href="{RESUME_URL}" target="_blank" rel="noopener" class="btn btn-primary btn-sm">Resume PDF</a>
          </div>
        </aside>
      </div>
    </article>
"""
    return page_shell(
        title=f"{p.title} | blog.joelg.pro",
        description=p.summary,
        content=content,
        canonical=f"{SITE_URL}/posts/{p.slug}/",
        asset_prefix="../../",
    )


def build_rss(posts: list[Post]) -> str:
    items = []
    for p in posts:
        link = f"{SITE_URL}/posts/{p.slug}/"
        items.append(
            f"  <item>\n"
            f"    <title>{html.escape(p.title)}</title>\n"
            f"    <link>{link}</link>\n"
            f"    <guid>{link}</guid>\n"
            f"    <pubDate>{p.date}</pubDate>\n"
            f"    <description>{html.escape(p.summary)}</description>\n"
            f"  </item>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0">\n'
        "<channel>\n"
        "  <title>Joel Garcia — IT Lab Notes &amp; Runbooks</title>\n"
        f"  <link>{SITE_URL}/</link>\n"
        "  <description>Practical IT Support Lab Notes &amp; Runbooks on Linux, Docker, reverse proxies, firewalling, and root-cause troubleshooting.</description>\n"
        + "\n".join(items)
        + "\n</channel>\n</rss>\n"
    )


def build_sitemap(posts: list[Post]) -> str:
    urls = [f"  <url><loc>{SITE_URL}/</loc></url>"] + [
        f"  <url><loc>{SITE_URL}/posts/{p.slug}/</loc><lastmod>{p.date}</lastmod></url>"
        for p in posts
    ]
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(urls)
        + "\n</urlset>\n"
    )


def main() -> None:
    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    DIST_DIR.mkdir(parents=True)

    for asset in ("styles.css", "app.js"):
        shutil.copy2(STATIC_DIR / asset, DIST_DIR / asset)

    posts = load_posts()
    (DIST_DIR / "index.html").write_text(build_index(posts), encoding="utf-8")
    (DIST_DIR / "rss.xml").write_text(build_rss(posts), encoding="utf-8")
    (DIST_DIR / "sitemap.xml").write_text(build_sitemap(posts), encoding="utf-8")

    for idx, post in enumerate(posts):
        post_dir = DIST_DIR / "posts" / post.slug
        post_dir.mkdir(parents=True, exist_ok=True)
        newer = posts[idx - 1] if idx > 0 else None
        older = posts[idx + 1] if idx + 1 < len(posts) else None
        (post_dir / "index.html").write_text(build_post_page(post, older, newer), encoding="utf-8")

    print(f"Built {len(posts)} post(s) -> {DIST_DIR}")


if __name__ == "__main__":
    main()
