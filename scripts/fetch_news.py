#!/usr/bin/env python3
"""Google News RSS를 서버(GitHub Actions)에서 받아 news/news.json으로 저장.
브라우저는 같은 사이트의 JSON만 읽으므로 외부 중계(프록시) 없이 동작한다.

일시적인 네트워크 오류나 Google의 429/5xx 응답에는 재시도하고,
일부 카테고리만 실패하면 그 카테고리는 직전 수집 결과를 유지한다.
전부 실패해도 기존 파일이 있으면 덮어쓰지 않아 마지막 정상 뉴스가 남는다.
"""
import re
import json, html, os, random, sys, time, urllib.error, urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

CATS = {
    "속보": "https://news.google.com/rss/search?q=" + urllib.parse.quote("속보 when:6h") + "&hl=ko&gl=KR&ceid=KR:ko",
    "종합": "https://news.google.com/rss?hl=ko&gl=KR&ceid=KR:ko",
    "경제": "https://news.google.com/rss/search?q=" + urllib.parse.quote("경제") + "&hl=ko&gl=KR&ceid=KR:ko",
    "IT": "https://news.google.com/rss/search?q=" + urllib.parse.quote("IT 기술") + "&hl=ko&gl=KR&ceid=KR:ko",
    "스포츠": "https://news.google.com/rss/search?q=" + urllib.parse.quote("스포츠") + "&hl=ko&gl=KR&ceid=KR:ko",
    "연예": "https://news.google.com/rss/topics/CAAqJggKIiBDQkFTRWdvSUwyMHZNREpxYW5RU0FtdHZHZ0pMVWlnQVAB?hl=ko&gl=KR&ceid=KR:ko",
}

OUTPUT_PATH = os.path.join("news", "news.json")
MAX_ATTEMPTS = 3
REQUEST_TIMEOUT = 15


def retry_delay(error, attempt):
    """다음 재시도까지 기다릴 시간(초). Retry-After가 있으면 존중하되 상한을 둔다."""
    if isinstance(error, urllib.error.HTTPError):
        retry_after = error.headers.get("Retry-After") if error.headers else None
        if retry_after:
            try:
                return min(max(float(retry_after), 0), 30)
            except ValueError:
                pass
    return (2 ** attempt) + random.uniform(0, 1)


def fetch(url):
    """RSS를 받아온다. 일시적 오류(429·5xx·네트워크·타임아웃)는 재시도한다."""
    last_error = None
    for attempt in range(MAX_ATTEMPTS):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last_error = e
            if e.code != 429 and not 500 <= e.code < 600:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last_error = e
        if attempt < MAX_ATTEMPTS - 1:
            time.sleep(retry_delay(last_error, attempt))
    raise last_error


def parse(xml_bytes, limit=10):
    root = ET.fromstring(xml_bytes)
    out = []
    for it in root.iter("item"):
        raw = (it.findtext("title") or "").strip()
        parts = raw.split(" - ")
        src = parts.pop() if len(parts) > 1 else (it.findtext("source") or "Google 뉴스")
        head = " - ".join(parts) if parts else raw
        link = (it.findtext("link") or "").strip()
        if not head or not link:
            continue
        pub = it.findtext("pubDate") or ""
        try:
            pub = parsedate_to_datetime(pub).astimezone(timezone.utc).isoformat()
        except Exception:
            pub = ""
        out.append({"h": html.escape(head), "src": html.escape(src),
                    "link": link, "pub": pub})
        if len(out) >= limit:
            break
    return out


def fetch_items(url):
    """RSS를 받아 파싱한다. 네트워크 오류는 fetch()가 이미 재시도했으므로,
    여기서는 깨진 응답이 왔을 때만 한 번 더 받아본다."""
    last_error = None
    for attempt in range(2):
        try:
            items = parse(fetch(url), limit=100)
            if not items:
                raise ValueError("empty")
            return items
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            raise
        except Exception as e:
            last_error = e
            if attempt == 0:
                time.sleep(retry_delay(e, attempt))
    raise last_error


def toks(h):
    # 같은 사건을 다룬 기사의 제목끼리 비교하기 위한 단어 집합 ([속보] 같은 머리표·기호 제외)
    h = html.unescape(html.unescape(h))  # RSS 제목이 이중으로 이스케이프된 경우가 있음
    h = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", h)
    return {w for w in re.findall(r"[0-9A-Za-z가-힣.%]+", h) if len(w) >= 2}


def same_story(a, b):
    n = len(a & b)
    return n >= 2 and n / min(len(a), len(b)) >= 0.4


def pick(items, seen, n=10):
    out = []
    for it in items:
        t = toks(it["h"])
        if any(same_story(t, o) for o in seen):
            continue
        seen.append(t)
        out.append(it)
        if len(out) >= n:
            break
    return out


def load_previous():
    """직전 수집 결과의 카테고리별 기사. 없거나 깨졌으면 빈 dict."""
    try:
        with open(OUTPUT_PATH, encoding="utf-8") as f:
            cats = json.load(f).get("cats", {})
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(cats, dict):
        return {}
    return {
        name: items
        for name, items in cats.items()
        if isinstance(items, list)
        and items
        and all(isinstance(it, dict) and it.get("h") and it.get("link") for it in items)
    }


def save(cats):
    """임시 파일에 먼저 쓰고 교체해, 쓰는 도중 죽어도 JSON이 깨지지 않게 한다."""
    kst = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M KST")
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    tmp_path = OUTPUT_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump({"updated": kst, "cats": cats}, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp_path, OUTPUT_PATH)


def main():
    previous = load_previous()
    fetched, failed = {}, []
    for name, url in CATS.items():
        try:
            fetched[name] = fetch_items(url)
        except Exception as e:
            failed.append(name)
            print(f"[실패] {name}: {e}", file=sys.stderr)

    if not fetched:
        if previous:
            # 마지막 정상 데이터를 그대로 두고 다음 시간 실행에서 다시 시도한다.
            print("[유지] 모든 카테고리 수집 실패, 기존 news.json을 유지합니다.", file=sys.stderr)
            return
        sys.exit("모든 카테고리 수집 실패")

    cats, seen = {}, []  # seen: 앞 탭에서 이미 나온 기사(탭 간 중복 제거)
    for name in CATS:
        if name in fetched:
            items = pick(fetched[name], seen)
            if items:
                cats[name] = items
                print(f"[ok] {name}: {len(items)}건")
                continue
        if name in previous:
            cats[name] = previous[name]
            seen.extend(toks(it["h"]) for it in previous[name])
            print(f"[유지] {name}: 직전 수집 결과 {len(previous[name])}건", file=sys.stderr)

    if not cats:
        sys.exit("모든 카테고리 수집 실패")
    save(cats)
    if failed:
        print("일부 실패:", ", ".join(failed), file=sys.stderr)


if __name__ == "__main__":
    main()
