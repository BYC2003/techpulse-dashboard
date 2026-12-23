"""抓取欧美一手英文行业源并自动增量翻译成中文，输出 data/global-intel.json。

纯公开行业资讯聚合脚本，不涉及任何个人私密数据。
覆盖五大领域：半导体（先进工艺/设备）、生物医药（创新药/FDA）、全球金融（华尔街/美联储）、全球大事、AI 国际一手。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import email.utils
import html
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

FEEDS = [
    # ---------- 半导体芯片（先进工艺、光刻设备、晶圆代工、EDA、架构） ----------
    {"industry": "semi", "sub": "process", "source": "Semiconductor Engineering", "tag": "先进工艺", "url": "https://semiengineering.com/feed/"},
    {"industry": "semi", "sub": "equip", "source": "EE Times", "tag": "半导体工业", "url": "https://www.eetimes.com/feed/"},
    {"industry": "semi", "sub": "chip", "source": "Tom's Hardware", "tag": "芯片硬件", "url": "https://www.tomshardware.com/feeds/all"},
    {"industry": "semi", "sub": "process", "source": "SemiWiki", "tag": "晶圆/EDA", "url": "https://semiwiki.com/feed/"},
    {"industry": "semi", "sub": "chip", "source": "ServeTheHome", "tag": "算力芯片", "url": "https://www.servethehome.com/feed/"},
    {"industry": "semi", "sub": "chip", "source": "Wccftech Hardware", "tag": "芯片快讯", "url": "https://wccftech.com/topic/hardware/feed/"},

    # ---------- 生物医药（新药管线、临床试验、FDA 官方公告、AI制药） ----------
    {"industry": "bio", "sub": "clinical", "source": "STAT News", "tag": "生命科学", "url": "https://www.statnews.com/feed/"},
    {"industry": "bio", "sub": "drug", "source": "Endpoints News", "tag": "研发管线", "url": "https://endpts.com/feed/"},
    {"industry": "bio", "sub": "drug", "source": "BioPharma Dive", "tag": "生物制药", "url": "https://www.biopharmadive.com/feeds/news/"},
    {"industry": "bio", "sub": "drug", "source": "GEN Biotech", "tag": "基因工程", "url": "https://www.genengnews.com/feed/"},
    {"industry": "bio", "sub": "clinical", "source": "Nature Biotech", "tag": "自然生物", "url": "https://www.nature.com/nbt.rss"},
    {"industry": "bio", "sub": "clinical", "source": "ScienceDaily Med", "tag": "医学前沿", "url": "https://www.sciencedaily.com/rss/health_medicine.xml"},

    # ---------- 全球金融与宏观（华尔街、美联储官方、市场突发） ----------
    {"industry": "finance", "sub": "focus", "source": "CNBC Top", "tag": "华尔街要闻", "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"},
    {"industry": "finance", "sub": "market", "source": "CNBC Markets", "tag": "美股市场", "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"},
    {"industry": "finance", "sub": "market", "source": "MarketWatch", "tag": "金融快讯", "url": "https://feeds.content.dowjones.io/public/rss/mw_topstories"},
    {"industry": "finance", "sub": "market", "source": "WSJ Markets", "tag": "华尔街日报", "url": "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain"},
    {"industry": "finance", "sub": "macro", "source": "Federal Reserve", "tag": "美联储官方", "url": "https://www.federalreserve.gov/feeds/press_all.xml"},

    # ---------- 全球大事（突发、国际地缘、政策） ----------
    {"industry": "world", "sub": "breaking", "source": "BBC World", "tag": "BBC国际", "url": "https://feeds.bbci.co.uk/news/world/rss.xml"},
    {"industry": "world", "sub": "geo", "source": "Al Jazeera", "tag": "国际突发", "url": "https://www.aljazeera.com/xml/rss/all.xml"},
    {"industry": "world", "sub": "geo", "source": "NPR World", "tag": "全球新闻", "url": "https://feeds.npr.org/1004/rss.xml"},
    {"industry": "world", "sub": "geo", "source": "The Guardian", "tag": "卫报国际", "url": "https://www.theguardian.com/world/rss"},

    # ---------- AI 欧美一手（高频补充，与 TechPulse 互补） ----------
    {"industry": "ai", "sub": "overseas", "source": "OpenAI News", "tag": "OpenAI官方", "url": "https://openai.com/news/rss.xml"},
    {"industry": "ai", "sub": "overseas", "source": "Google DeepMind", "tag": "DeepMind", "url": "https://deepmind.google/blog/rss.xml"},
    {"industry": "ai", "sub": "overseas", "source": "MIT Tech Review", "tag": "MIT科技评论", "url": "https://www.technologyreview.com/topic/artificial-intelligence/feed"},
    {"industry": "ai", "sub": "overseas", "source": "TechCrunch AI", "tag": "TC AI", "url": "https://techcrunch.com/category/artificial-intelligence/feed/"},
    {"industry": "ai", "sub": "overseas", "source": "The Verge AI", "tag": "Verge AI", "url": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml"},
    {"industry": "ai", "sub": "overseas", "source": "Hacker News", "tag": "HN热榜", "url": "https://hnrss.org/frontpage?points=100"},
]

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def clean_text(raw: str, max_len: int = 240) -> str:
    text = html.unescape(raw or "")
    text = TAG_RE.sub(" ", text)
    text = WS_RE.sub(" ", text).strip()
    return text[:max_len]


def parse_pub_date(raw: str) -> tuple[str, float]:
    raw = (raw or "").strip()
    if not raw:
        now = dt.datetime.now(dt.timezone.utc)
        return now.strftime("%Y-%m-%dT%H:%M:%SZ"), now.timestamp()
    try:
        parsed = email.utils.parsedate_to_datetime(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        utc = parsed.astimezone(dt.timezone.utc)
        return utc.strftime("%Y-%m-%dT%H:%M:%SZ"), utc.timestamp()
    except Exception:
        pass
    try:
        iso = raw.replace("Z", "+00:00")
        parsed = dt.datetime.fromisoformat(iso)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        utc = parsed.astimezone(dt.timezone.utc)
        return utc.strftime("%Y-%m-%dT%H:%M:%SZ"), utc.timestamp()
    except Exception:
        now = dt.datetime.now(dt.timezone.utc)
        return now.strftime("%Y-%m-%dT%H:%M:%SZ"), now.timestamp()


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def child_text(elem: ET.Element, *names: str) -> str:
    wanted = {n.lower() for n in names}
    for ch in elem:
        if local_name(ch.tag) in wanted and (ch.text or "").strip():
            return ch.text.strip()
    return ""


def child_link(elem: ET.Element) -> str:
    for ch in elem:
        if local_name(ch.tag) == "link":
            href = (ch.attrib.get("href") or "").strip()
            if href:
                return href
            if (ch.text or "").strip():
                return ch.text.strip()
    return child_text(elem, "guid", "id")


def fetch_feed(feed: dict, per_feed: int = 12, timeout: int = 12) -> tuple[list[dict], dict]:
    req = urllib.request.Request(
        feed["url"],
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
        root = ET.fromstring(raw)
    except Exception as exc:
        return [], {"source": feed["source"], "industry": feed["industry"], "ok": False, "error": str(exc)[:120]}

    entries = []
    for node in root.iter():
        lname = local_name(node.tag)
        if lname in ("item", "entry"):
            entries.append(node)

    items = []
    for node in entries[:per_feed]:
        title = clean_text(child_text(node, "title"), 180)
        url = child_link(node)
        if not title or not url.startswith("http"):
            continue
        desc = clean_text(child_text(node, "description", "summary", "encoded", "content"), 260)
        pub_raw = child_text(node, "pubdate", "published", "updated", "date")
        pub_iso, pub_ts = parse_pub_date(pub_raw)
        items.append({
            "industry": feed["industry"],
            "sub": feed["sub"],
            "source": feed["source"],
            "tag": feed["tag"],
            "title_en": title,
            "summary_en": desc,
            "url": url,
            "published_at": pub_iso,
            "ts": pub_ts,
            "origin": "overseas",
        })
    return items, {"source": feed["source"], "industry": feed["industry"], "ok": True, "count": len(items)}


def translate_en_to_zh(text: str, timeout: int = 8) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    # 已包含大量中文则直接返回
    zh_chars = len(re.findall(r"[\u4e00-\u9fa5]", text))
    if zh_chars >= 6 and zh_chars > len(text) * 0.25:
        return text
    q = urllib.parse.quote(text[:320])
    url = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=zh-CN&dt=t&q={q}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
        translated = "".join(seg[0] for seg in (payload[0] or []) if seg and seg[0])
        return clean_text(translated, 280) if translated else text
    except Exception:
        return text


def load_prev_cache(out_path: Path) -> dict[str, dict]:
    if not out_path.exists():
        return {}
    try:
        prev = json.loads(out_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    cache: dict[str, dict] = {}
    for bucket in (prev.get("industries") or {}).values():
        for it in bucket or []:
            if it.get("url") and it.get("title_zh"):
                cache[it["url"]] = {
                    "title_zh": it.get("title_zh", ""),
                    "summary_zh": it.get("summary_zh", ""),
                }
    return cache


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="data/global-intel.json")
    parser.add_argument("--per-industry", type=int, default=32)
    parser.add_argument("--max-translate", type=int, default=90)
    parser.add_argument("--no-translate", action="store_true")
    args = parser.parse_args()

    out_path = Path(args.output)
    prev_cache = load_prev_cache(out_path)

    all_items: list[dict] = []
    source_status: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futs = [pool.submit(fetch_feed, f) for f in FEEDS]
        for fut in concurrent.futures.as_completed(futs):
            items, st = fut.result()
            all_items.extend(items)
            source_status.append(st)

    # 按行业分组、去重、按发布时间倒序
    by_industry: dict[str, list[dict]] = {k: [] for k in ("ai", "semi", "bio", "finance", "world")}
    seen_urls: set[str] = set()
    for it in sorted(all_items, key=lambda x: x.get("ts", 0), reverse=True):
        u = it["url"]
        if u in seen_urls:
            continue
        seen_urls.add(u)
        bucket = by_industry.setdefault(it["industry"], [])
        if len(bucket) < args.per_industry:
            bucket.append(it)

    # 增量翻译新增条目（已有缓存直接复用）
    to_translate: list[dict] = []
    for bucket in by_industry.values():
        for it in bucket:
            hit = prev_cache.get(it["url"])
            if hit and hit.get("title_zh"):
                it["title_zh"] = hit["title_zh"]
                it["summary_zh"] = hit.get("summary_zh") or ""
            else:
                it["title_zh"] = it["title_en"]
                it["summary_zh"] = it["summary_en"]
                to_translate.append(it)

    translated_count = 0
    if not args.no_translate and to_translate:
        targets = to_translate[: args.max_translate]

        def _tr_one(item: dict) -> bool:
            zh_t = translate_en_to_zh(item["title_en"])
            zh_s = translate_en_to_zh(item["summary_en"][:180]) if item.get("summary_en") else ""
            changed = zh_t != item["title_en"]
            item["title_zh"] = zh_t or item["title_en"]
            item["summary_zh"] = zh_s or item["summary_en"]
            return changed

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for ok in pool.map(_tr_one, targets):
                if ok:
                    translated_count += 1

    # 清理内部排序辅助字段，保留干净 JSON
    for bucket in by_industry.values():
        for it in bucket:
            it.pop("ts", None)

    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "schema": "global-intel-v1",
        "generated_at": now_iso,
        "total_items": sum(len(v) for v in by_industry.values()),
        "translated_new": translated_count,
        "sources_ok": sum(1 for s in source_status if s.get("ok")),
        "sources_total": len(source_status),
        "source_status": sorted(source_status, key=lambda x: (x["industry"], x["source"])),
        "industries": by_industry,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[global-intel] total={payload['total_items']} "
        f"sources={payload['sources_ok']}/{payload['sources_total']} "
        f"translated_new={translated_count}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
