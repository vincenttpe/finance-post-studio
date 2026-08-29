#!/usr/bin/env python3
"""抓取金融市場熱門話題（Level 2 趨勢來源）。

多來源設計：
  - 財經新聞 RSS（預設，可靠主來源）：CNBC / NYT Business / MarketWatch /
    聯準會公告等公開 RSS，免 key，提供「事件＋數據當 Hook」的素材，依時間排序。
  - Hacker News（Algolia API）：可靠備援；用 --source hn 搭 --query 撈
    market/Fed/earnings 類討論，帶讚數與留言數可排互動。
  - Reddit 財經版（公開 JSON）：best-effort；常被 403，抓不到自動略過。

用法：
    python3 fetch_trends.py                              # 財經新聞 RSS（預設）
    python3 fetch_trends.py --query "Fed"                # 新聞標題過濾關鍵字
    python3 fetch_trends.py --preset taiwan-supply-chain # 多關鍵字 OR 過濾（導讀模式選題）
    python3 fetch_trends.py --source hn --query "stock market"
    python3 fetch_trends.py --source reddit              # 財經 subreddit（best-effort）
    python3 fetch_trends.py --source all --top 20
    python3 fetch_trends.py --titles-file titles.txt    # 離線：不外連，改讀本機標題清單

回傳碼：0=有結果；1=來源可達但無符合結果；3=出口網路政策拒絕了全部來源
（3 與 1 分開，是為了讓「政策擋住」不被誤讀成「今天沒新聞」——兩者的下一步不同）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from itertools import zip_longest

USER_AGENT = "finance-post-studio/1.0 (personal content research tool)"

# 內建預設（fallback）。新增來源優先改同目錄的 sources.json，不必動程式；
# 找不到 / 解析失敗時，自動回退到以下常數，確保腳本永遠跑得起來。
_FALLBACK_NEWS_FEEDS: dict[str, str] = {
    "CNBC-Top": "https://www.cnbc.com/id/100003114/device/rss/rss.html",
    "CNBC-Markets": "https://www.cnbc.com/id/20910258/device/rss/rss.html",
    "CNBC-Finance": "https://www.cnbc.com/id/10000664/device/rss/rss.html",
    "NYT-Business": "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml",
    "MarketWatch": "http://feeds.marketwatch.com/marketwatch/topstories/",
    "Fed-Press": "https://www.federalreserve.gov/feeds/press_monetary.xml",
}
# 導讀模式的多關鍵字 OR 過濾組（fallback；正式定義在 sources.json 的 query_presets）。
_FALLBACK_QUERY_PRESETS: dict[str, tuple[str, ...]] = {
    "taiwan-supply-chain": (
        "Taiwan",
        "TSMC",
        "supply chain",
        "semiconductor",
        "chip",
        "server",
        "foundry",
        "Nvidia",
        "data center",
        "HBM",
        "CoWoS",
        "ODM",
    ),
}
_FALLBACK_SUBREDDITS: tuple[str, ...] = (
    "stocks",
    "investing",
    "StockMarket",
    "wallstreetbets",
    "economics",
    "finance",
    "Bogleheads",
)
SOURCES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sources.json")


def load_sources() -> tuple[dict[str, str], tuple[str, ...]]:
    """從 sources.json 載入來源；缺檔或格式不符則 fallback 內建預設。"""
    try:
        with open(SOURCES_FILE, encoding="utf-8") as fh:
            cfg = json.load(fh)
        if not isinstance(cfg, dict):
            raise ValueError("sources.json 頂層須為 object")
        feeds = cfg.get("news_feeds")
        subs = cfg.get("subreddits")
        feeds = feeds if isinstance(feeds, dict) and feeds else dict(_FALLBACK_NEWS_FEEDS)
        subs = tuple(subs) if isinstance(subs, list) and subs else _FALLBACK_SUBREDDITS
        return feeds, subs
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"  ! sources.json 無法載入，使用內建預設：{exc}", file=sys.stderr)
        return dict(_FALLBACK_NEWS_FEEDS), _FALLBACK_SUBREDDITS


def load_query_presets() -> dict[str, tuple[str, ...]]:
    """從 sources.json 載入 query_presets；缺檔或格式不符則 fallback 內建預設。"""
    try:
        with open(SOURCES_FILE, encoding="utf-8") as fh:
            cfg = json.load(fh)
        presets = cfg.get("query_presets") if isinstance(cfg, dict) else None
        if isinstance(presets, dict):
            # 空字串 keyword 會讓 OR 過濾退化成「全部通過」，整組拒收
            valid = {
                name: tuple(kw)
                for name, kw in presets.items()
                if isinstance(kw, list)
                and kw
                and all(isinstance(k, str) and k.strip() for k in kw)
            }
            if valid:
                return valid
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return {name: tuple(kw) for name, kw in _FALLBACK_QUERY_PRESETS.items()}


NEWS_FEEDS, DEFAULT_SUBREDDITS = load_sources()

HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search?tags=story&query={q}&hitsPerPage={n}"
HN_ITEM_URL = "https://news.ycombinator.com/item?id={oid}"
DEFAULT_HN_QUERY = "stock market"

REDDIT_HOT_URL = "https://www.reddit.com/r/{sub}/hot.json?limit={limit}"


@dataclass(frozen=True)
class Topic:
    """單一市場話題（immutable）。

    kind="news" 走時間排序（score/comments 為 0）；
    kind="discussion" 走互動排序。
    """

    source: str
    title: str
    url: str
    discussion_url: str
    kind: str = "discussion"
    score: int = 0
    num_comments: int = 0
    published: float | None = None  # epoch seconds，新聞用

    def engagement(self) -> int:
        """互動分數：留言權重高於讚（留言代表討論度）。"""
        return self.score + self.num_comments * 2


# 出口代理的政策拒絕（CONNECT 被閘道回 403/407）與「來源自己擋你」是兩件事，
# 補救動作完全不同：前者要改環境的網路政策，後者換 UA/來源或等限流解除。
# 混在同一句「可能是無網路、feed 失效或來源限流」裡，等於把可行動的診斷洗掉。
_TUNNEL_DENIED = re.compile(r"[Tt]unnel connection failed:\s*(403|407)")
# 被政策擋掉的主機（module 級累積，供 main() 收斂成一段可行動的訊息）。
BLOCKED_HOSTS: dict[str, str] = {}


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).hostname or url


def _classify_fetch_error(url: str, exc: BaseException) -> tuple[str, str]:
    """把抓取失敗分成 policy / site / network 三類，回傳（類別，人話原因）。

    policy 判定只認兩個確定訊號：CONNECT 通道被回 403/407，或代理直接回 407。
    純 http:// 走的是非 CONNECT 路徑，代理會自己答，故 http 的 403 也算 policy 疑似；
    https 的 403 是通道已建立後由來源回的，屬 site。判不準的一律歸 network，
    不亂扣政策帽子。
    """
    proxied = bool(os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy"))
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 407 or (exc.code == 403 and proxied and url.startswith("http://")):
            return "policy", f"代理回 {exc.code}（非 CONNECT 路徑，疑似出口政策拒絕）"
        return "site", f"來源回 HTTP {exc.code}"
    reason = str(getattr(exc, "reason", exc))
    if _TUNNEL_DENIED.search(reason) or _TUNNEL_DENIED.search(str(exc)):
        return "policy", "CONNECT 被閘道回 403/407（出口政策拒絕）"
    return "network", reason


def _http_get(url: str, timeout: float) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        kind, reason = _classify_fetch_error(url, exc)
        if kind == "policy":
            BLOCKED_HOSTS.setdefault(_host(url), reason)
            print(f"  ! 政策拒絕：{_host(url)} → {reason}", file=sys.stderr)
        else:
            print(f"  ! 來源略過：{url} → {reason}", file=sys.stderr)
        return None


def _get_json(url: str, timeout: float) -> dict | None:
    raw = _http_get(url, timeout)
    if raw is None:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"  ! 解析失敗：{url} → {exc}", file=sys.stderr)
        return None


def _strip_ns(tag: str) -> str:
    """去掉 XML namespace，'{...}item' → 'item'。"""
    return tag.rsplit("}", 1)[-1]


def _parse_pubdate(text: str | None) -> float | None:
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def fetch_news_feed(name: str, url: str, timeout: float) -> list[Topic]:
    """抓單一 RSS feed（best-effort；失敗略過）。支援 RSS 2.0 與 Atom。"""
    raw = _http_get(url, timeout)
    if raw is None:
        return []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        print(f"  ! XML 解析失敗：{name} → {exc}", file=sys.stderr)
        return []

    topics: list[Topic] = []
    for node in root.iter():
        if _strip_ns(node.tag) not in ("item", "entry"):
            continue
        title = ""
        link = ""
        pub = None
        for child in node:
            tag = _strip_ns(child.tag)
            if tag == "title" and child.text:
                title = child.text.strip()
            elif tag == "link":
                # RSS: 文字；Atom: href 屬性
                link = (child.text or child.get("href") or "").strip()
            elif tag in ("pubDate", "published", "updated"):
                pub = _parse_pubdate(child.text)
        if not title or not link:
            continue
        topics.append(
            Topic(
                source=name,
                title=title,
                url=link,
                discussion_url=link,
                kind="news",
                published=pub,
            )
        )
    return topics


def fetch_all_news(timeout: float) -> list[Topic]:
    topics: list[Topic] = []
    for name, url in NEWS_FEEDS.items():
        topics.extend(fetch_news_feed(name, url, timeout))
    return topics


def fetch_hackernews(query: str, limit: int, timeout: float) -> list[Topic]:
    url = HN_SEARCH_URL.format(q=urllib.parse.quote(query), n=limit)
    payload = _get_json(url, timeout)
    if payload is None:
        return []
    topics: list[Topic] = []
    for hit in payload.get("hits", []):
        title = (hit.get("title") or "").strip()
        oid = hit.get("objectID") or ""
        if not title or not oid:
            continue
        topics.append(
            Topic(
                source="HN",
                title=title,
                url=hit.get("url") or HN_ITEM_URL.format(oid=oid),
                discussion_url=HN_ITEM_URL.format(oid=oid),
                kind="discussion",
                score=int(hit.get("points") or 0),
                num_comments=int(hit.get("num_comments") or 0),
            )
        )
    return topics


def fetch_subreddit(sub: str, limit: int, timeout: float) -> list[Topic]:
    """抓單一 subreddit 熱門帖（best-effort；失敗略過）。"""
    payload = _get_json(REDDIT_HOT_URL.format(sub=sub, limit=limit), timeout)
    if payload is None:
        return []
    topics: list[Topic] = []
    for child in payload.get("data", {}).get("children", []):
        data = child.get("data", {})
        if data.get("stickied"):
            continue
        title = (data.get("title") or "").strip()
        if not title:
            continue
        permalink = "https://www.reddit.com" + (data.get("permalink") or "")
        topics.append(
            Topic(
                source=f"r/{sub}",
                title=title,
                url=data.get("url") or permalink,
                discussion_url=permalink,
                kind="discussion",
                score=int(data.get("score") or 0),
                num_comments=int(data.get("num_comments") or 0),
            )
        )
    return topics


def load_titles_file(path: str) -> list[Topic]:
    """離線標題清單 → Topic（一行一則，可用 tab 或空白後接 URL）。

    出口被政策擋住時，選題不必停擺：標題可由別的通道取得（搜尋工具、人工貼上），
    再走同一條過濾/排序/去重管線。這是降級模式，不是繞過——它不發任何外連請求，
    且來源層級由使用者自己認列（多數為第三層）。
    """
    topics: list[Topic] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            title, _, url = line.partition("\t")
            if not url:
                # 沒有 tab 時，允許「標題 <空白> http...」的寬鬆寫法。
                match = re.search(r"\s+(https?://\S+)$", line)
                if match:
                    title, url = line[: match.start()], match.group(1)
            title = title.strip()
            url = url.strip()
            if not title:
                continue
            topics.append(
                Topic(
                    source="TitlesFile",
                    title=title,
                    url=url or "（未提供原文連結）",
                    discussion_url=url or "（未提供原文連結）",
                    kind="news",
                )
            )
    return topics


def collect(args: argparse.Namespace) -> list[Topic]:
    topics: list[Topic] = []
    if args.titles_file:
        return load_titles_file(args.titles_file)
    if args.source in ("news", "all"):
        topics.extend(fetch_all_news(args.timeout))
    if args.source in ("hn", "all"):
        topics.extend(fetch_hackernews(args.query or DEFAULT_HN_QUERY, args.limit, args.timeout))
    if args.source in ("reddit", "all"):
        subs = args.subreddits or list(DEFAULT_SUBREDDITS)
        for sub in subs:
            topics.extend(fetch_subreddit(sub, args.limit, args.timeout))
    return topics


def _matches_query(topic: Topic, query: str | None, keywords: tuple[str, ...] = ()) -> bool:
    # HN 已在 Algolia 伺服器端做全文過濾；標題再過濾會丟掉「內文命中、
    # 標題不含關鍵字」的結果，故豁免。
    if topic.source == "HN":
        return True
    terms = keywords if keywords else ((query,) if query else ())
    if not terms:
        return True
    title = topic.title.casefold()
    return any(t.casefold() in title for t in terms)


def _dedupe(topics: list[Topic]) -> list[Topic]:
    seen: set[str] = set()
    out: list[Topic] = []
    for t in topics:
        key = t.title.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


def _fmt_time(epoch: float | None) -> str:
    if epoch is None:
        return "時間未知"
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%m-%d %H:%M UTC")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="抓取金融市場熱門話題，輸出 Markdown 清單。"
    )
    parser.add_argument(
        "--source",
        choices=("news", "hn", "reddit", "all"),
        default="news",
        help="趨勢來源：news（預設，財經 RSS）/ hn（備援）/ reddit（best-effort）/ all",
    )
    filter_group = parser.add_mutually_exclusive_group()
    filter_group.add_argument(
        "--query",
        help="關鍵字：news/reddit 過濾標題，hn 為全文搜尋（hn 省略則用 'stock market'）",
    )
    filter_group.add_argument(
        "--preset",
        help="多關鍵字 OR 過濾組名稱（定義在 sources.json 的 query_presets；導讀模式選題用）",
    )
    parser.add_argument(
        "--subreddits",
        nargs="*",
        help="Reddit 來源時指定 subreddit；省略用內建財經清單",
    )
    parser.add_argument("--limit", type=int, default=20, help="每個討論來源抓幾筆（預設 20）")
    parser.add_argument("--top", type=int, default=15, help="最後列出幾筆（預設 15）")
    parser.add_argument("--timeout", type=float, default=12.0, help="單次請求逾時秒數")
    parser.add_argument(
        "--titles-file",
        help="離線模式：改讀本機標題清單（一行一則，可 tab 接 URL），不發任何外連請求。"
        "出口被網路政策擋住時用，讓選題流程仍可進行。",
    )
    return parser.parse_args(argv)


def _rank_news(items: list[Topic], top: int) -> list[Topic]:
    """按 feed 輪流取（round-robin）。

    純時間排序會讓高產出的泛商業/科技 feed（CNBC-Top、NYT-Business）淹沒
    低產出但更貼題的市場/央行來源（CNBC-Markets、Fed-Press）；輪流取保證
    每個 feed 都出現在清單前段。同 feed 內依時間新→舊；feed 輪替順序依
    各自最新一筆的時間決定。
    """
    by_source: dict[str, list[Topic]] = {}
    for t in items:
        by_source.setdefault(t.source, []).append(t)
    queues = [
        sorted(group, key=lambda t: t.published or 0.0, reverse=True)
        for group in by_source.values()
    ]
    queues.sort(key=lambda q: q[0].published or 0.0, reverse=True)
    ranked = [t for row in zip_longest(*queues) for t in row if t is not None]
    return ranked[:top]


def _print_news(items: list[Topic], top: int) -> None:
    ranked = _rank_news(items, top)
    print(f"## 市場新聞（{len(ranked)} 筆，依來源輪流、同源依時間排序）\n")
    for i, topic in enumerate(ranked, 1):
        print(f"{i}. **{topic.title}**")
        print(f"   - {topic.source} · {_fmt_time(topic.published)}")
        print(f"   - 原文：{topic.url}")
        print()


def _print_discussion(items: list[Topic], top: int) -> None:
    ranked = sorted(items, key=lambda t: t.engagement(), reverse=True)[:top]
    print(f"## 社群討論（{len(ranked)} 筆，依互動排序）\n")
    for i, topic in enumerate(ranked, 1):
        print(f"{i}. **{topic.title}**")
        print(f"   - {topic.source} · 讚 {topic.score} · 留言 {topic.num_comments}")
        print(f"   - 原文：{topic.url}")
        if topic.discussion_url != topic.url:
            print(f"   - 討論：{topic.discussion_url}")
        print()


def _empty_result_message(args: argparse.Namespace) -> str:
    """空清單的診斷訊息——先講是哪一類失敗，再講對應的下一步。"""
    if not BLOCKED_HOSTS:
        return (
            "沒有抓到任何話題（來源可達，但沒有符合條件的結果，或 feed 當下為空）。"
            "可放寬 --query/--preset、改用 --source hn，或直接給我主題；不要編造行情數字。"
        )
    hosts = "、".join(sorted(BLOCKED_HOSTS))
    return (
        f"出口網路政策拒絕了本次全部來源（CONNECT 403/407）：{hosts}。\n"
        "這不是 feed 失效，也不是限流，重試不會好——本 session 的環境只放行開發用網域"
        "（GitHub、套件庫），內容網站一律擋。三個可行的下一步：\n"
        "  1. 請環境擁有者放寬網路政策，或把上列網域加進允許清單"
        "（Claude Code on the web 的 environment 設定）。\n"
        "  2. 用離線模式讓選題繼續：--titles-file <清單檔>（一行一則標題，可 tab 接 URL）。\n"
        "  3. 直接給我主題。\n"
        "不要繞過政策，也不要編造行情數字；用離線模式時，來源層級一律自行認列。"
    )


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    keywords: tuple[str, ...] = ()
    if args.preset:
        presets = load_query_presets()
        if args.preset not in presets:
            print(
                f"未知 preset「{args.preset}」；可用：{', '.join(sorted(presets))}",
                file=sys.stderr,
            )
            return 2
        keywords = presets[args.preset]

    topics = [t for t in collect(args) if _matches_query(t, args.query, keywords)]
    topics = _dedupe(topics)

    if not topics:
        print(_empty_result_message(args), file=sys.stderr)
        return 3 if BLOCKED_HOSTS else 1

    news = [t for t in topics if t.kind == "news"]
    disc = [t for t in topics if t.kind == "discussion"]

    print("# 金融市場熱門話題\n")
    if news:
        _print_news(news, args.top)
    if disc:
        _print_discussion(disc, args.top)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
