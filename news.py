import os, re, html, json, smtplib, sys
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

import requests
from bs4 import BeautifulSoup
import feedparser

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

def crawl_rmrb(date_str):
    year, month, day = date_str.split("-")
    out = []
    seen = set()
    try:
        url = f"http://paper.people.com.cn/rmrb/pc/layout/{year}{month}/{day}/node_01.html"
        html_text = fetch(url)
        soup = BeautifulSoup(html_text, "html.parser")

        print("人民日报页面标题:", soup.title.get_text(strip=True) if soup.title else "无标题")
        links = soup.find_all(["a", "area"], href=True)
        print("人民日报链接总数:", len(links))

        for tag in links:
            href = tag.get("href", "")
            title = (tag.get_text(strip=True)
                     or tag.get("title", "").strip()
                     or tag.get("alt", "").strip())
            if not title:
                continue
            if "content" in href or "node_" in href:
                full_url = urljoin(url, href)
                if full_url in seen:
                    continue
                seen.add(full_url)
                out.append({
                    "source": "人民日报",
                    "title": title,
                    "link": full_url,
                    "summary": ""
                })

        print("人民日报抓取条数:", len(out))
    except Exception as e:
        print("人民日报失败:", e)

    return out[:20]

def crawl_jfrb(date_str):
    out = []
    return []
    try:
        data = json.loads(fetch(
            f"https://www.jfdaily.com/staticsg/res/html/journal/index.html?code=jfrb&date=2026-12-28&page=01"))
        pages = data.get("pages") or data.get("data", {}).get("pages") or []
        for page in pages:
            pno = page.get("pnumber") or page.get("pageNo")
            for art in page.get("articleList") or page.get("articles") or []:
                pid = art.get("id")
                title = (art.get("title") or "").strip()
                sub = (art.get("subtitle") or "").strip()
                if not title:
                    continue
                out.append({
                    "source": "解放日报",
                    "title": f"{title}：{sub}" if sub else title,
                    "link": f"https://www.shobserver.com/staticsg/data/journal/"
                            f"{date_str}/{pno}/article/{pid}.json",
                    "summary": "",
                })
    except Exception as e:
        print("解放日报失败:", e)
    return out[:20]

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

def build_html(items, date_str):
    cards = []
    for it in items:
        summary = (f'<p class="sum">{html.escape(it["summary"])}</p>'
                   if it.get("summary") else "")
        cards.append(
            f'<li><span class="src">{html.escape(it["source"])}</span>'
            f'<a href="{html.escape(it["link"])}" target="_blank">'
            f'{html.escape(it["title"])}</a>{summary}</li>'
        )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{date_str} 新闻汇总</title>
<style>
  body {{ font-family: -apple-system, sans-serif; margin: 0;
          padding: 16px; background: #f5f5f5; }}
  h1 {{ font-size: 1.3em; color: #222; }}
  ul {{ list-style: none; padding: 0; }}
  li {{ background: #fff; margin: 10px 0; padding: 14px;
        border-radius: 10px; box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
  .src {{ display: inline-block; font-size: 0.75em; color: #fff;
          padding: 2px 7px; border-radius: 4px; margin-right: 6px;
          background: #c0392b; }}
  a {{ color: #1a5fb4; text-decoration: none; word-break: break-all; }}
  .sum {{ font-size: 0.85em; color: #555; margin: 6px 0 0; }}
</style>
</head>
<body>
<h1>{date_str} 新闻汇总（{len(items)} 条）</h1>
<ul>{"".join(cards)}</ul>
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
    items += crawl_jfrb(date_str)
    items += crawl_rss()
    if not items:
        print("没有抓到内容")
        sys.exit(1)
    page = build_html(items, date_str)
    out = Path("dist")
    out.mkdir(exist_ok=True)
    (out / "index.html").write_text(page, encoding="utf-8")
    send_email(page, f"{date_str} 新闻汇总（{len(items)} 条）")
    print(f"完成，共 {len(items)} 条")

if __name__ == "__main__":
    main()
