# blog.joelg.pro — IT Lab Notes & Runbooks

Companion static blog for [joelg.pro](https://joelg.pro), built with zero external dependencies using native Python 3.

## Project Structure
- `posts/YYYY-MM-DD-slug.md` — Markdown runbooks with YAML frontmatter
- `static/styles.css` & `static/app.js` — Matches `joelg.pro`'s dark/light design system (`joelg-theme`)
- `build.py` — Compiles Markdown into static HTML, RSS, and sitemap under `dist/`

## Local Preview
```bash
python3 build.py
python3 -m http.server 8099 --directory dist --bind 127.0.0.1
```
Then open `http://127.0.0.1:8099` in your browser.

## Cloudflare Pages Settings (GitHub Auto-Deploy)
- **Framework preset:** None
- **Build command:** `python3 build.py`
- **Build output directory:** `dist`
- **Custom domain:** `blog.joelg.pro`
