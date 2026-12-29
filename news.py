import os
import re
import html
import json
import time
import shutil
import smtplib
import sys
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urljoin
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from bs4 import BeautifulSoup
import feedparser

import requests
from bs4 import BeautifulSoup
from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag
import feedparser
import requests
from bs4 import BeautifulSoup
import feedparser
from concurrent.futures import ThreadPoolExecutor, as_completed

HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                  "AppleWebKit/605.1.15"
}

def fetch(url):
    r = requests.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    r.encoding = r.apparent_encoding
    return r.text

def clean(text, n=120):
    text = re.sub(r"<[^>]+>", "", text or "")
    text = html.unescape(text).strip()
    return text[:n] + ("…" if len(text) > n else "")

from urllib.parse import urljoin
def get_rmrb_nodes(base_dir):
    """动态探测人民日报当天有哪些版面"""
    first_url = f"{base_dir}/node_01.html"
    node_nums = set()

    try:
        soup = BeautifulSoup(fetch(first_url), "html.parser")

        # 从链接里提取 node_XX.html
        for a in soup.find_all("a", href=True):
            m = re.search(r"node_(\d+)\.html", a["href"])
            if m:
                node_nums.add(int(m.group(1)))

        # 再从“第XX版”文字兜底提取
        text = soup.get_text(" ", strip=True)
        for m in re.findall(r"第\s*(\d+)\s*版", text):
            node_nums.add(int(m))

    except Exception as e:
        print("人民日报版面列表获取失败:", e)

    if not node_nums:
        node_nums = {1}

    max_node = max(node_nums)
    print("人民日报导航最大版号:", max_node)

    # 按 1..max_node 探测实际存在的版面
    valid = []
    for n in range(1, max_node + 1):
        url = f"{base_dir}/node_{n:02d}.html"
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code == 200:
                valid.append(n)
            else:
                print(f"第 {n} 版不存在，状态码:", r.status_code)
        except Exception as e:
            print(f"第 {n} 版探测失败:", e)
        time.sleep(0.1)

    print("人民日报检测到版面数:", len(valid), valid)
    return valid


def fetch_rmrb_article(url):
    """进入文章页，取真实标题 + 正文 + 图片"""
    try:
        url = url.replace("http://", "https://")
        soup = BeautifulSoup(fetch(url), "html.parser")
        for t in soup(["script", "style", "noscript"]):
            t.decompose()

        title = ""
        for sel in ["#articleTitle", ".article-title", ".article h1",
                    "h1.title", "h1"]:
            el = soup.select_one(sel)
            if el:
                title = el.get_text(" ", strip=True)
                if title:
                    break

        if not title and soup.title:
            raw = soup.title.get_text(" ", strip=True)
            title = re.split(r"\s*[-—|]{1,2}\s*", raw)[0].strip()

        if not title or title in ("人民日报", "人民网"):
            return "", ""

        box = soup.select_one("#ozoom, .article-content, .article, .content")
        parts = []
        if box:
            for el in box.find_all(["p", "img"]):
                if el.name == "p":
                    txt = el.get_text(" ", strip=True)
                    if txt:
                        parts.append(f"<p>{html.escape(txt)}</p>")
                else:
                    src = el.get("src") or el.get("data-src") or ""
                    if not src or src.startswith("data:"):
                        continue
                    img_url = urljoin(url, src)
                    if img_url.startswith("http://"):
                        img_url = "https://" + img_url[len("http://"):]
                    parts.append(
                        f'<img src="{html.escape(img_url)}" '
                        f'referrerpolicy="no-referrer" loading="lazy" alt="">'
                    )

        body = "".join(parts)
        return title, body

    except Exception as e:
        print("人民日报正文失败:", url, e)
        return "", ""


def crawl_rmrb(date_str):
    """抓取人民日报当天全部版面文章"""
    year, month, day = date_str.split("-")
    base_dir = f"http://paper.people.com.cn/rmrb/pc/layout/{year}{month}/{day}"

    node_nums = get_rmrb_nodes(base_dir)

    links = []
    seen = set()

    for n in node_nums:
        node_url = f"{base_dir}/node_{n:02d}.html"
        try:
            soup = BeautifulSoup(fetch(node_url), "html.parser")
        except Exception as e:
            print(f"人民日报第 {n} 版失败:", e)
            continue

        cnt = 0
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if "content_" not in href and "/rmrb/pc/content/" not in href:
                continue
            if not href.endswith(".html"):
                continue

            full_url = urljoin(node_url, href)
            if full_url in seen:
                continue
            seen.add(full_url)
            links.append(full_url)
            cnt += 1

        print(f"第 {n} 版链接:", cnt)
        time.sleep(0.2)

    print("人民日报总链接:", len(links))

    out = []
    for full_url in links:
        title, body = fetch_rmrb_article(full_url)
        if not title or not body:
            continue
        out.append({
            "source": "人民日报",
            "title": title,
            "link": full_url,
            "summary": "",
            "body": body,
        })
        time.sleep(0.2)

    print("人民日报最终条数:", len(out))
    if out:
        print("前5个标题:", [x["title"] for x in out[:5]])
    return out

JFRB_HEADERS = {
    **HEADERS,
    "Referer": "https://www.jfdaily.com/staticsg/res/html/journal/",
    "Accept": "application/json, text/plain, */*",
}


def fetch_json(url, referer=None, timeout=20):
    headers = dict(JFRB_HEADERS)
    if referer:
        headers["Referer"] = referer
    r = requests.get(url, headers=headers, timeout=timeout)
    r.raise_for_status()
    text = r.text.strip()
    if not text:
        return None
    return json.loads(text)


def clean_text(text):
    if not text:
        return ""
    return re.sub(
        r"\s+", " ",
        html.unescape(re.sub(r"<[^>]+>", "", str(text)))
    ).strip()


IMG_URL_RE = re.compile(
    r"https?://[^\s\"'<>]+?\.(?:jpg|jpeg|png|gif|webp)(?:\?[^\s\"'<>]*)?",
    re.I,
)


def _normalize_img_url(src, base_url="https://www.jfdaily.com/"):
    if not src or not isinstance(src, str):
        return ""
    src = src.strip().strip('"').strip("'")
    if not src or src.startswith("data:"):
        return ""
    img_url = urljoin(base_url, src)
    if img_url.startswith("http://"):
        img_url = "https://" + img_url[len("http://"):]
    if not img_url.startswith("http"):
        return ""
    return img_url


def _collect_urls_from_value(val, out):
    """递归收集 dict/list/str 里的图片 URL"""
    if val is None:
        return
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return
        if s.startswith("http") or s.startswith("//") or s.startswith("/"):
            u = _normalize_img_url(s)
            if u:
                out.append(u)
        for m in IMG_URL_RE.findall(s):
            u = _normalize_img_url(m)
            if u:
                out.append(u)
        return
    if isinstance(val, dict):
        for k, v in val.items():
            if isinstance(v, str):
                u = _normalize_img_url(v)
                if u and (
                    "img" in str(k).lower()
                    or "pic" in str(k).lower()
                    or "url" in str(k).lower()
                    or "src" in str(k).lower()
                ):
                    out.append(u)
            _collect_urls_from_value(v, out)
        return
    if isinstance(val, list):
        for item in val:
            _collect_urls_from_value(item, out)


def content_html_to_safe(raw_html, extra_fields=None, base_url="https://www.jfdaily.com/"):
    if not raw_html:
        raw_html = ""
    if isinstance(raw_html, (dict, list)):
        raw_html = json.dumps(raw_html, ensure_ascii=False)
    raw_html = str(raw_html)

    if "&lt;" in raw_html and any(
        x in raw_html.lower() for x in ("&lt;img", "&lt;p", "&lt;div", "&lt;br")
    ):
        raw_html = html.unescape(raw_html)

    parts = []
    seen_imgs = set()

    def add_img(src):
        u = _normalize_img_url(src, base_url)
        if not u or u in seen_imgs:
            return
        seen_imgs.add(u)
        parts.append(
            f'<img src="{html.escape(u)}" '
            f'referrerpolicy="no-referrer" loading="lazy" alt="">'
        )

    soup = BeautifulSoup(raw_html, "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()

    # <br> 换行
    for br in soup.find_all("br"):
        br.replace_with("\n")

    # <img> 替换成占位符，后面按顺序还原
    img_placeholders = {}
    for idx, img in enumerate(soup.find_all("img")):
        src = ""
        for attr in (
            "src", "data-src", "data-original", "data-url",
            "data-lazy-src", "original", "data-echo",
        ):
            val = img.get(attr)
            if isinstance(val, str) and val.strip() and not val.strip().startswith("data:"):
                src = val
                break
        if not src:
            srcset = img.get("srcset") or img.get("data-srcset") or ""
            if srcset:
                src = srcset.split(",")[0].strip().split(" ")[0]
        ph = f"__IMG_PH_{idx}__"
        img_placeholders[ph] = src
        img.replace_with(ph)

    # 提取纯文本并按行切
    raw_text = soup.get_text("\n")
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]

    for line in lines:
        tokens = re.split(r"(__IMG_PH_\d+__)", line)
        for tok in tokens:
            tok = tok.strip()
            if not tok:
                continue

            if tok in img_placeholders:
                add_img(img_placeholders[tok])
                continue

            # Markdown 图片
            def repl_md(m):
                add_img(m.group(1))
                return ""

            tok = re.sub(r"!\[[^\]]*\]\(([^)]+)\)", repl_md, tok)

            # 裸图片 URL
            for u in IMG_URL_RE.findall(tok):
                add_img(u)
            tok = IMG_URL_RE.sub("", tok).strip()

            if tok:
                parts.append(f"<p>{html.escape(tok)}</p>")

    # extra_fields 里的图片兜底追加
    if extra_fields:
        extra_urls = []
        _collect_urls_from_value(extra_fields, extra_urls)
        for u in extra_urls:
            add_img(u)

    return "".join(parts)

def parse_jfdaily(article_id, page_no, date_str):
    pnos = [str(page_no)]
    if str(page_no).isdigit():
        z = f"{int(page_no):02d}"
        if z not in pnos:
            pnos.append(z)

    data = None
    used_url = ""
    for pno in pnos:
        url = (
            f"https://www.jfdaily.com/staticsg/data/journal/jfrb/{date_str}/"
            f"{pno}/article/{article_id}.json"
        )
        try:
            data = fetch_json(url)
            if data:
                used_url = url
                break
        except Exception as e:
            print("解放日报详情请求失败:", url, e)

    if not data:
        return {}

    art = data.get("article") or data.get("data") or data
    if not isinstance(art, dict):
        art = {"raw": art}

    raw_content = (
        art.get("content")
        or art.get("contentHtml")
        or art.get("body")
        or art.get("text")
        or art.get("articleContent")
        or ""
    )

    raw_str = str(raw_content or "").strip()
    if raw_str.startswith("{") or raw_str.startswith("["):
        try:
            obj = json.loads(raw_str)
            if isinstance(obj, dict):
                raw_content = obj.get("content") or obj.get("html") or raw_content
        except Exception:
            pass

    # 把 article 里除正文外的其他可能图片字段都带上
    extra = {k: v for k, v in art.items()
             if k not in ("content", "contentHtml", "body", "text", "articleContent")}

    body = content_html_to_safe(raw_content, extra_fields=extra)

    title = clean_text(art.get("title")) or clean_text(art.get("introtitle"))
    subtitle = clean_text(art.get("subtitle"))
    author = clean_text(art.get("author"))

    raw_soup = BeautifulSoup(str(raw_content or ""), "html.parser")
    raw_imgs = len(raw_soup.find_all("img"))

    return {
        "title": title,
        "subtitle": subtitle,
        "author": author,
        "body": body,
        "raw_imgs": raw_imgs,
        "body_imgs": body.count("<img"),
        "art_keys": list(art.keys()),
        "raw_snippet": str(raw_content or "")[:300],
        "used_url": used_url,
    }

def crawl_jfdaily(date_str):
    paper = "解放日报"
    navi_url = f"https://www.jfdaily.com/staticsg/data/journal/jfrb/{date_str}/navi.json"

    try:
        navi = fetch_json(navi_url)
    except Exception as e:
        print(f"{paper} 版面目录失败:", e)
        return []

    if not navi or not navi.get("pages"):
        print(f"{paper} {date_str} 版面目录为空")
        return []

    tasks = []
    seq = 0
    for page in navi["pages"]:
        pno = str(page.get("pnumber") or "01")
        pname = clean_text(page.get("pname")) or f"{pno}版"
        for art in page.get("articleList") or []:
            aid = art.get("id")
            if not aid:
                continue
            seq += 1
            tasks.append({
                "seq": seq,
                "pno": pno,
                "page": pname,
                "id": aid,
                "list_title": (
                    clean_text(art.get("title"))
                    or clean_text(art.get("introtitle"))
                ),
                "list_author": clean_text(art.get("author")),
                "link": (
                    f"https://www.jfdaily.com/staticsg/res/html/journal/detail.html"
                    f"?code=jfrb&date={date_str}&page={pno}&id={aid}"
                ),
            })

    print(f"{paper} 版面 {len(navi['pages'])} 个，待抓正文 {len(tasks)} 条")

    def work(task):
        detail = parse_jfdaily(task["id"], task["pno"], date_str)

        title = detail.get("title") or task["list_title"]
        subtitle = detail.get("subtitle") or ""
        author = detail.get("author") or task["list_author"]
        body = detail.get("body") or ""

        full_title = title
        if subtitle and subtitle not in title:
            full_title = f"{title}：{subtitle}"

        return {
            "source": paper,
            "title": full_title or "（无标题）",
            "link": task["link"],
            "summary": "",
            "body": body,
            "author": author,
            "subtitle": subtitle,
            "page": task["page"],
            "_seq": task["seq"],
            "_raw_imgs": detail.get("raw_imgs", 0),
            "_body_imgs": detail.get("body_imgs", 0),
            "_art_keys": detail.get("art_keys"),
            "_raw_snippet": detail.get("raw_snippet"),
        }

    out = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(work, t) for t in tasks]
        for fut in as_completed(futures):
            try:
                out.append(fut.result())
            except Exception as e:
                print(f"{paper} 正文解析失败:", e)

    out.sort(key=lambda x: x["_seq"])

    img_cnt = sum(1 for x in out if (x.get("body") or "").count("<img") > 0)
    print(f"{paper} 最终条数:", len(out))
    print(f"{paper} 有图篇数:", img_cnt)
    if out:
        print(f"{paper} 前5个标题:", [x["title"] for x in out[:5]])
        # 找一篇正文最长或 raw_imgs>0 的做诊断
        diag = max(out, key=lambda x: (x.get("_raw_imgs") or 0, len(x.get("body") or "")))
        print(f"{paper} 诊断标题:", diag.get("title"))
        print(f"{paper} 诊断 art_keys:", diag.get("_art_keys"))
        print(f"{paper} 诊断 raw_imgs/body_imgs:", diag.get("_raw_imgs"), diag.get("_body_imgs"))
        print(f"{paper} 诊断 raw_snippet:", (diag.get("_raw_snippet") or "")[:200])

    for x in out:
        x.pop("_seq", None)
        x.pop("_raw_imgs", None)
        x.pop("_body_imgs", None)
        x.pop("_art_keys", None)
        x.pop("_raw_snippet", None)

    return out

FEEDS = {
    "BBC": "https://feeds.bbci.co.uk/news/rss.xml",
    "Fox News": "https://moxie.foxnews.com/google-publisher/latest.xml",
}

def crawl_rss():
    out = []
    for source, url in FEEDS.items():
        try:
            feed = feedparser.parse(url)
            for e in feed.entries[:10]:
                out.append({
                    "source": source,
                    "title": e.get("title", ""),
                    "link": e.get("link", ""),
                    "summary": clean(e.get("summary", "")),
                })
        except Exception as e:
            print(source, "失败:", e)
    return out

def build_html(items, date_str, is_archive=False):
    if is_archive:
        nav_links = (
            '<div class="topnav">'
            '<a href="../index.html">← 今日新闻</a>'
            '<span class="sep">·</span>'
            '<a href="../archive.html">历史归档</a>'
            '</div>'
        )
    else:
        nav_links = (
            '<div class="topnav">'
            '<span class="today">今日</span>'
            '<span class="sep">·</span>'
            '<a href="./archive.html">历史归档 →</a>'
            '</div>'
        )

    cards = []
    for it in items:
        src = html.escape(it["source"])
        title = html.escape(it["title"])

        if it["source"] in ("人民日报", "解放日报"):
            meta = []
            if it.get("author"):
                meta.append(html.escape(str(it["author"])))
            if it.get("page"):
                meta.append(html.escape(str(it["page"])))
            meta_html = (
                f'<div class="meta">{" · ".join(meta)}</div>' if meta else ""
            )

            body = it.get("body") or it.get("正文") or ""
            if not body:
                body = "<p>（暂未抓到正文，可稍后重试）</p>"

            cards.append(
                f'<li class="expandable">'
                f'<details>'
                f'<summary><span class="src">{src}</span>'
                f'<span class="ttl">{title}</span></summary>'
                f'{meta_html}'
                f'<div class="body">{body}</div>'
                f'</details></li>'
            )
        else:
            summary = (
                f'<p class="sum">{html.escape(it["summary"])}</p>'
                if it.get("summary") else ""
            )
            cards.append(
                f'<li><span class="src">{src}</span>'
                f'<a href="{html.escape(it["link"])}" target="_blank">'
                f'{title}</a>{summary}</li>'
            )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{date_str} 新闻汇总</title>
<style>
  body {{ font-family: -apple-system, sans-serif; margin: 0;
          padding: 16px; background: #f5f5f5; color: #222; }}
  .topnav {{ display: flex; align-items: center; gap: 8px;
             margin-bottom: 10px; font-size: 0.9em; color: #666; }}
  .topnav a {{ color: #1a5fb4; text-decoration: none; font-weight: 500; }}
  .topnav .sep {{ color: #ccc; }}
  .topnav .today {{ color: #888; }}
  h1 {{ font-size: 1.3em; }}
  ul {{ list-style: none; padding: 0; margin: 0; }}
  li {{ background: #fff; margin: 10px 0; padding: 14px;
        border-radius: 10px; box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
  .src {{ display: inline-block; font-size: 0.75em; color: #fff;
          padding: 2px 7px; border-radius: 4px; margin-right: 6px;
          background: #c0392b; vertical-align: 2px; }}
  a {{ color: #1a5fb4; text-decoration: none; word-break: break-all; }}
  .sum {{ font-size: 0.85em; color: #555; margin: 6px 0 0; }}
  details summary {{
    cursor: pointer; list-style: none; display: flex;
    align-items: flex-start; gap: 4px;
  }}
  details summary::-webkit-details-marker {{ display: none; }}
  .ttl {{ font-weight: 600; color: #1a5fb4; line-height: 1.5; flex: 1; }}
  details summary::after {{
    content: '展开 ▾'; font-size: 0.75em; color: #888;
    white-space: nowrap; margin-left: 6px; padding-top: 3px;
  }}
  details[open] summary::after {{ content: '收起 ▴'; }}
  .meta {{ font-size: 0.8em; color: #888; margin: 8px 0 0; }}
  .body {{ margin-top: 10px; font-size: 0.95em; color: #333;
           line-height: 1.75; border-top: 1px solid #eee; padding-top: 10px; }}
  .body p {{ margin: 8px 0; }}
  .body img {{ max-width: 100%; height: auto; display: block;
               border-radius: 8px; margin: 10px 0; }}
</style>
</head>
<body>
{nav_links}
<h1>{date_str} 新闻汇总（{len(items)} 条）</h1>
<ul>{"".join(cards)}</ul>
</body>
</html>"""


def build_archive_html(date_list):
    if date_list:
        rows = []
        for d in date_list:
            rows.append(
                f'<li><a href="./archive/{html.escape(d)}.html">'
                f'{html.escape(d)}</a></li>'
            )
        content = f'<ul>{"".join(rows)}</ul>'
    else:
        content = '<p style="color:#888;">暂无归档</p>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>新闻归档</title>
<style>
  body {{ font-family: -apple-system, sans-serif; margin: 0;
          padding: 16px; background: #f5f5f5; color: #222; }}
  .topnav {{ margin-bottom: 12px; font-size: 0.9em; }}
  .topnav a {{ color: #1a5fb4; text-decoration: none; font-weight: 500; }}
  h1 {{ font-size: 1.3em; }}
  ul {{ list-style: none; padding: 0; margin: 0; }}
  li {{ background: #fff; margin: 10px 0; padding: 14px;
        border-radius: 10px; box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
  li a {{ color: #1a5fb4; text-decoration: none; font-weight: 600; }}
</style>
</head>
<body>
<div class="topnav"><a href="./index.html">← 今日新闻</a></div>
<h1>历史归档（{len(date_list)} 天）</h1>
{content}
</body>
</html>"""


def send_email(body_html, subject):
    host = os.environ.get("SMTP_HOST")
    user = os.environ.get("SMTP_USER")
    pwd = os.environ.get("SMTP_PASS")
    to = os.environ.get("MAIL_TO")
    if not all([host, user, pwd, to]):
        print("未配置 SMTP，跳过发邮件")
        return
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to
    msg.attach(MIMEText(body_html, "html", "utf-8"))
    with smtplib.SMTP_SSL(host, 465, timeout=20) as s:
        s.login(user, pwd)
        s.send_message(msg)
    print("邮件已发送")

def main():
    date_str = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d")

    items = []
    items += crawl_rmrb(date_str)
    items += crawl_jfdaily(date_str)
    items += crawl_rss()

    if not items:
        print("没有抓到内容")
        sys.exit(1)

    repo_archive = Path("archive")
    repo_archive.mkdir(exist_ok=True)

    dist = Path("dist")
    if dist.exists():
        shutil.rmtree(dist)
    dist.mkdir(parents=True, exist_ok=True)

    dist_archive = dist / "archive"
    dist_archive.mkdir(parents=True, exist_ok=True)

    # 1. 复制仓库里已有的历史归档到 dist/archive
    for p in repo_archive.glob("*.html"):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.html", p.name):
            (dist_archive / p.name).write_bytes(p.read_bytes())

    # 2. 生成今天的归档页（带历史导航）
    archived_html = build_html(items, date_str, is_archive=True)
    (repo_archive / f"{date_str}.html").write_text(archived_html, encoding="utf-8")
    (dist_archive / f"{date_str}.html").write_text(archived_html, encoding="utf-8")

    # 3. 生成今日首页
    latest_html = build_html(items, date_str, is_archive=False)
    (dist / "index.html").write_text(latest_html, encoding="utf-8")

    # 4. 生成归档目录页
    date_files = sorted(
        [p.stem for p in dist_archive.glob("*.html")
         if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem)],
        reverse=True,
    )
    archive_html = build_archive_html(date_files)
    (dist / "archive.html").write_text(archive_html, encoding="utf-8")

    # 5. 可选邮件
    send_email(latest_html, f"{date_str} 新闻汇总（{len(items)} 条）")

    print(f"完成，共 {len(items)} 条，归档 {len(date_files)} 天")

if __name__ == "__main__":
    main()
