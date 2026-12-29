import html
import json
import os
import re
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from datetime import datetime, timezone, timedelta
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ===== 여기서 조건을 쉽게 바꿀 수 있습니다 =====
REQUIRED_KEYWORD = "음악"        # 제목 또는 본문/첨부파일명에 포함되어야 하는 단어
EXCLUDE_KEYWORDS = []            # 제목에 있으면 무조건 제외할 단어 예: ["방과후"]
MAX_PAGES = 5                    # 목록을 확인할 최대 페이지 수
DETAIL_MAX_PAGES = 2             # 본문까지 들어가서 확인할 최신 페이지 수 (1~2페이지)
MAX_DETAIL_FETCHES_PER_RUN = 100 # 1회 실행당 본문 검사 최대 건수 (차단 방지)
DETAIL_DELAY = 0.4               # 본문 요청 사이 대기 시간(초)
CACHE_FILE = "cache.json"        # 이미 확인한 글 기록 파일
# ===============================================

# 본문 검사를 시도할 제목 키워드 (이 중 하나라도 제목에 있어야 상세 글로 들어감)
DETAIL_CANDIDATE_KEYWORDS = [
    "기간제", "시간강사", "교사", "강사", "채용", "모집", "임용", "선발", "교원"
]

# 본문 검사를 건너뛸 비관련 직군 키워드 (단, 제목에 '교사/시간강사/교원'이 함께 있으면 건너뛰지 않음)
DETAIL_SKIP_KEYWORDS = [
    "조리", "운전", "시설", "당직", "청소", "미화", "경비", "배식",
    "영양", "사서", "행정", "방호", "통학", "돌봄전담", "늘봄실무",
    "특수교육지도", "교육공무직", "실무사", "실무원", "공무직"
]

# 수집할 12개 교육지원청 목록
SITES = [
    ("전주", "https://office.jbedu.kr/jeonjuedu/M01050902/index.do"),
    ("완주", "https://office.jbedu.kr/jbwje/M01040601/index.do"),
    ("익산", "https://office.jbedu.kr/jbise/M01040201/index.do"),
    ("군산", "https://office.jbedu.kr/jbgse/M01040301/index.do"),
    ("임실", "https://office.jbedu.kr/jbime/M010311/index.do"),
    ("진안", "https://office.jbedu.kr/jbjae/M01070601/index.do"),
    ("장수", "https://office.jbedu.kr/jbjse/M010405/index.do"),
    ("무주", "https://office.jbedu.kr/jbmje/M010702/index.do"),
    ("부안", "https://office.jbedu.kr/jbbae/M010708/index.do"),
    ("고창", "https://office.jbedu.kr/gce/M01050701/index.do"),
    ("남원", "https://office.jbedu.kr/jbnwe/M010504/index.do"),
    ("순창", "https://office.jbedu.kr/jbsce/M01050501/index.do"),
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

PAGE_FIELD_RE = re.compile(
    r"^(pageIndex|currPage|pageNo|nowPage|currentPageNo|cPage|page|pageNum)$",
    re.I,
)

BODY_SELECTORS = [
    ".board_view", ".bbs_view", ".view_wrap", ".view_area",
    ".board-view", ".bbs-view", ".view_con", ".view_cont",
    ".board_cont", ".ntt_cn", "#board_view", "#bbs_view",
    ".sub_contents", "#contents", "#content", "main", "article"
]


def get_today_kst():
    kst = timezone(timedelta(hours=9))
    return datetime.now(kst).strftime("%Y-%m-%d")


def load_cache():
    if not os.path.exists(CACHE_FILE):
        return {"checked": {}}
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("checked"), dict):
                return data
    except Exception as e:
        print(f"캐시 파일 읽기 오류(새로 생성합니다): {e}")
    return {"checked": {}}


def save_cache(cache):
    """오래된 기록(120일 초과 또는 3000건 초과)을 정리해 cache.json에 저장"""
    checked = cache.get("checked", {})
    kst = timezone(timedelta(hours=9))
    cutoff = (datetime.now(kst) - timedelta(days=120)).strftime("%Y-%m-%d")

    items = [
        (k, v) for k, v in checked.items()
        if isinstance(v, dict) and v.get("checked_at", "9999-99-99") >= cutoff
    ]
    items.sort(key=lambda kv: kv[1].get("checked_at", ""), reverse=True)
    cache["checked"] = dict(items[:3000])

    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)


def make_cache_key(region, title, date_str, link, board_url):
    if link and link != board_url:
        return f"{region}|{link}"
    return f"{region}|{title}|{date_str}"


def extract_school_name(title):
    match = re.search(r"([가-힣A-Za-z0-9]+(?:초등학교|중학교|고등학교|특수학교|초|중|고))", title)
    return match.group(1) if match else "-"


def extract_date(text):
    match = re.search(r"\d{4}[-./]\d{2}[-./]\d{2}", text)
    if not match:
        return "-"
    return match.group(0).replace(".", "-").replace("/", "-")


def should_check_detail(title):
    """상세 글 본문을 열어볼 가치가 있는 채용 공고인지 1차 판별"""
    if not any(k in title for k in DETAIL_CANDIDATE_KEYWORDS):
        return False
    has_skip = any(k in title for k in DETAIL_SKIP_KEYWORDS)
    has_teacher = any(k in title for k in ("교사", "시간강사", "교원"))
    if has_skip and not has_teacher:
        return False
    return True


def fetch_detail_has_music(session, link):
    """상세 공고 페이지의 본문과 첨부파일 이름에 REQUIRED_KEYWORD가 있는지 확인"""
    try:
        res = session.get(link, headers=HEADERS, timeout=15, verify=False)
        if res.status_code != 200:
            return None
        res.encoding = "utf-8"
        soup = BeautifulSoup(res.text, "html.parser")

        for tag in soup.select("script, style, noscript, header, footer, nav"):
            tag.decompose()

        text_parts = []
        for selector in BODY_SELECTORS:
            node = soup.select_one(selector)
            if node:
                txt = node.get_text(" ", strip=True)
                if len(txt) >= 20:
                    text_parts.append(txt)
                    break

        # 첨부파일 이름도 별도로 수집해 누락 방지
        attach_nodes = soup.select("a[href*='down' i], a[href*='file' i], .file, .attach, [class*='file']")
        for node in attach_nodes:
            txt = node.get_text(" ", strip=True)
            if txt:
                text_parts.append(txt)

        if not text_parts:
            text_parts.append(soup.get_text(" ", strip=True))

        combined = " ".join(text_parts)
        return REQUIRED_KEYWORD in combined
    except Exception:
        return None


def get_row_titles(soup):
    titles = set()
    for row in soup.select("table tbody tr"):
        a_tag = row.select_one("a")
        if a_tag:
            t = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True))
            if t:
                titles.add(t)
    return titles


def parse_jobs_from_soup(soup, region, url, page_num, seen_jobs, session, cache, detail_state, stats):
    found = []
    checked_map = cache["checked"]
    today = get_today_kst()

    for row in soup.select("table tbody tr"):
        a_tag = row.select_one("a")
        if not a_tag:
            continue

        title = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True))
        if not title:
            continue

        if any(bad in title for bad in EXCLUDE_KEYWORDS):
            continue

        row_text = row.get_text(" ", strip=True)
        date_str = extract_date(row_text)

        job_key = (region, title, date_str)
        if job_key in seen_jobs:
            continue

        href = (a_tag.get("href") or "").strip()
        is_direct_link = bool(href) and not href.lower().startswith("javascript") and not href.startswith("#")
        link = urljoin(url, href) if is_direct_link else url

        cache_key = make_cache_key(region, title, date_str, link, url)
        match_source = None

        # 1) 제목에 '음악'이 바로 들어있는 경우 (본문 접속 불필요)
        if REQUIRED_KEYWORD in title:
            match_source = "title"
            checked_map[cache_key] = {
                "has_music": True,
                "match_source": "title",
                "checked_at": today,
            }
        # 2) 이미 예전에 본문 검사를 마친 글인 경우 (기록 재사용)
        elif cache_key in checked_map:
            cached_info = checked_map[cache_key]
            if cached_info.get("has_music"):
                match_source = cached_info.get("match_source", "body")
        # 3) 처음 보는 글 & 최신 1~2페이지 & 관련 채용 제목인 경우 본문 검사
        elif page_num <= DETAIL_MAX_PAGES and should_check_detail(title):
            if not is_direct_link:
                stats["js_links"] += 1
            elif detail_state["count"] < MAX_DETAIL_FETCHES_PER_RUN:
                time.sleep(DETAIL_DELAY)
                detail_state["count"] += 1
                stats["detail_checked"] += 1
                has_music = fetch_detail_has_music(session, link)
                if has_music is not None:
                    checked_map[cache_key] = {
                        "has_music": has_music,
                        "match_source": "body" if has_music else "none",
                        "checked_at": today,
                    }
                    if has_music:
                        match_source = "body"
            else:
                stats["limit_skipped"] += 1

        if not match_source:
            continue

        seen_jobs.add(job_key)
        school = extract_school_name(title)

        tags = []
        if "기간제" in title:
            tags.append("기간제")
        if "시간강사" in title or "강사" in title:
            tags.append("시간강사")
        tag_str = ", ".join(tags) if tags else "음악채용"

        if match_source == "title":
            stats["title_matches"] += 1
        else:
            stats["body_matches"] += 1

        found.append({
            "region": region,
            "school": school,
            "title": title,
            "tag": tag_str,
            "match_source": match_source,
            "date": date_str,
            "link": link,
        })

    return found


def find_page_href(soup, base_url, page_num):
    target_text = str(page_num)
    selectors = ".paging a, .pagination a, .page a, .board_page a, [class*='pag'] a, [class*='page_'] a"
    for a_tag in soup.select(selectors):
        if a_tag.get_text(strip=True) == target_text:
            href = (a_tag.get("href") or "").strip()
            if href and not href.lower().startswith("javascript") and not href.startswith("#"):
                return urljoin(base_url, href)
    return None


def find_form_strategies(soup, base_url):
    strategies = []
    for form in soup.find_all("form"):
        base_data = {}
        page_fields = []
        for inp in form.find_all("input"):
            name = inp.get("name")
            if not name:
                continue
            inp_type = (inp.get("type") or "text").lower()
            if inp_type in ("submit", "button", "reset", "image", "file"):
                continue
            if inp_type in ("checkbox", "radio") and not inp.has_attr("checked"):
                continue
            base_data[name] = inp.get("value", "")
            if PAGE_FIELD_RE.match(name):
                page_fields.append(name)
        for sel in form.find_all("select"):
            name = sel.get("name")
            if not name:
                continue
            opt = sel.find("option", selected=True) or sel.find("option")
            if opt:
                base_data[name] = opt.get("value", "")
        if not page_fields:
            continue
        action = (form.get("action") or "").strip()
        action_url = base_url if (not action or action == "#") else urljoin(base_url, action)
        method = (form.get("method") or "get").lower()
        for field in page_fields:
            strategies.append(("form", action_url, method, base_data, field))
    return strategies


def fetch_with_strategy(session, url, page_num, prev_soup, strategy):
    try:
        kind = strategy[0]
        if kind == "href_auto":
            target_url = find_page_href(prev_soup, url, page_num)
            if not target_url:
                return None
            res = session.get(target_url, headers=HEADERS, timeout=15, verify=False)
        elif kind == "form":
            _, action_url, method, base_data, field_name = strategy
            data = dict(base_data)
            data[field_name] = str(page_num)
            if method == "post":
                res = session.post(action_url, data=data, headers=HEADERS, timeout=15, verify=False)
            else:
                res = session.get(action_url, params=data, headers=HEADERS, timeout=15, verify=False)
        elif kind == "param":
            _, param_name = strategy
            res = session.get(url, params={param_name: page_num}, headers=HEADERS, timeout=15, verify=False)
        else:
            return None

        if res.status_code != 200:
            return None
        res.encoding = "utf-8"
        return BeautifulSoup(res.text, "html.parser")
    except Exception:
        return None


def scrape_site(region, url, cache, detail_state):
    results = []
    seen_jobs = set()
    seen_row_titles = set()
    session = requests.Session()
    stats = {
        "detail_checked": 0,
        "title_matches": 0,
        "body_matches": 0,
        "js_links": 0,
        "limit_skipped": 0,
    }

    try:
        res = session.get(url, headers=HEADERS, timeout=15, verify=False)
        if res.status_code != 200:
            print(f"[{region}] 접속 실패 (HTTP {res.status_code})")
            return results
        res.encoding = "utf-8"
        first_soup = BeautifulSoup(res.text, "html.parser")
    except Exception as e:
        print(f"[{region}] 수집 중 오류 발생: {e}")
        return results

    first_titles = get_row_titles(first_soup)
    if not first_titles:
        print(f"[{region}] 1페이지에서 게시물을 찾지 못했습니다.")
        return results

    seen_row_titles.update(first_titles)
    results.extend(
        parse_jobs_from_soup(first_soup, region, url, 1, seen_jobs, session, cache, detail_state, stats)
    )
    pages_loaded = 1

    prev_soup = first_soup
    active_strategy = None

    for page_num in range(2, MAX_PAGES + 1):
        time.sleep(0.2)
        next_soup = None

        if active_strategy is None:
            candidates = [("href_auto",)]
            candidates.extend(find_form_strategies(first_soup, url))
            for param_name in ("pageIndex", "currPage", "pageNo", "nowPage", "cPage", "page"):
                candidates.append(("param", param_name))

            for cand in candidates:
                test_soup = fetch_with_strategy(session, url, page_num, prev_soup, cand)
                if not test_soup:
                    continue
                new_titles = get_row_titles(test_soup) - seen_row_titles
                if new_titles:
                    next_soup = test_soup
                    active_strategy = cand
                    seen_row_titles.update(new_titles)
                    break
        else:
            test_soup = fetch_with_strategy(session, url, page_num, prev_soup, active_strategy)
            if test_soup:
                new_titles = get_row_titles(test_soup) - seen_row_titles
                if new_titles:
                    next_soup = test_soup
                    seen_row_titles.update(new_titles)

        if not next_soup:
            break

        results.extend(
            parse_jobs_from_soup(next_soup, region, url, page_num, seen_jobs, session, cache, detail_state, stats)
        )
        prev_soup = next_soup
        pages_loaded += 1

    extra = []
    if stats["js_links"]:
        extra.append(f"JS링크 {stats['js_links']}건 생략")
    if stats["limit_skipped"]:
        extra.append(f"상한초과 {stats['limit_skipped']}건 다음회차 이월")
    extra_str = f" ({', '.join(extra)})" if extra else ""

    print(
        f"[{region}] {pages_loaded}페이지 확인 / 신규 본문검사 {stats['detail_checked']}건 / "
        f"'{REQUIRED_KEYWORD}' 공고 {len(results)}건 (제목 {stats['title_matches']}, 본문 {stats['body_matches']}){extra_str}"
    )
    return results


def generate_html(jobs):
    kst = timezone(timedelta(hours=9))
    now_str = datetime.now(kst).strftime("%Y-%m-%d %H:%M KST")

    filter_buttons = '<button class="filter-btn active" data-region="전체" onclick="filterRegion(this.dataset.region, this)">전체</button>\n'
    for region, _ in SITES:
        safe_r = html.escape(region, quote=True)
        filter_buttons += f'            <button class="filter-btn" data-region="{safe_r}" onclick="filterRegion(this.dataset.region, this)">{safe_r}</button>\n'

    rows_html = ""
    if not jobs:
        rows_html = f"""
        <tr>
            <td colspan="5" style="text-align:center; padding: 40px; color: #666;">
                최근 {MAX_PAGES}페이지 안에서 수집된 '{html.escape(REQUIRED_KEYWORD)}' 관련 채용 공고가 없습니다.
            </td>
        </tr>
        """
    else:
        for job in jobs:
            safe_region = html.escape(job["region"], quote=True)
            safe_school = html.escape(job["school"])
            safe_tag = html.escape(job["tag"])
            safe_title = html.escape(job["title"])
            safe_date = html.escape(job["date"])
            safe_link = html.escape(job["link"], quote=True)
            body_badge = '<span class="badge body-match">본문발견</span>' if job.get("match_source") == "body" else ""

            rows_html += f"""
            <tr data-region="{safe_region}">
                <td><span class="badge region">{safe_region}</span></td>
                <td><strong>{safe_school}</strong></td>
                <td>
                    <span class="badge type">{safe_tag}</span>{body_badge}
                    <a href="{safe_link}" target="_blank" rel="noopener noreferrer">{safe_title}</a>
                </td>
                <td>{safe_date}</td>
                <td><a class="btn" href="{safe_link}" target="_blank" rel="noopener noreferrer">원문 보기</a></td>
            </tr>
            """

    doc = f"""<!DOCTYPE html>
<html lang="ko">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>전북 음악 교사·강사 채용 공고</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Malgun Gothic", sans-serif; background: #f5f7fa; color: #222; margin: 0; padding: 20px; }}
        .container {{ max-width: 1100px; margin: 0 auto; background: #fff; padding: 24px; border-radius: 12px; box-shadow: 0 2px 10px rgba(0,0,0,0.06); }}
        h1 {{ margin: 0 0 8px 0; font-size: 24px; }}
        .meta {{ color: #666; font-size: 14px; margin-bottom: 20px; }}
        .filters {{ margin-bottom: 16px; display: flex; gap: 8px; flex-wrap: wrap; }}
        .filter-btn {{ border: 1px solid #ddd; background: #fff; padding: 6px 12px; border-radius: 20px; cursor: pointer; font-size: 13px; }}
        .filter-btn.active {{ background: #2563eb; color: #fff; border-color: #2563eb; }}
        .table-wrap {{ overflow-x: auto; }}
        table {{ width: 100%; border-collapse: collapse; font-size: 14px; min-width: 650px; }}
        th, td {{ padding: 12px 10px; border-bottom: 1px solid #eee; text-align: left; }}
        th {{ background: #f8fafc; font-weight: 600; color: #444; }}
        a {{ color: #1d4ed8; text-decoration: none; }}
        a:hover {{ text-decoration: underline; }}
        .badge {{ display: inline-block; padding: 3px 8px; border-radius: 6px; font-size: 12px; font-weight: 600; }}
        .badge.region {{ background: #e0f2fe; color: #0369a1; }}
        .badge.type {{ background: #fef3c7; color: #b45309; margin-right: 6px; }}
        .badge.body-match {{ background: #dcfce7; color: #15803d; margin-right: 6px; }}
        .btn {{ display: inline-block; padding: 5px 10px; background: #2563eb; color: #fff !important; border-radius: 6px; font-size: 12px; text-decoration: none !important; white-space: nowrap; }}
        .btn:hover {{ background: #1d4ed8; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>🎵 전북 음악 교사·시간강사 채용 공고</h1>
        <div class="meta">마지막 자동 업데이트: {now_str} | 목록 {MAX_PAGES}페이지 · 본문 {DETAIL_MAX_PAGES}페이지 검사 | 총 {len(jobs)}건</div>

        <div class="filters" id="filters">
            {filter_buttons}
        </div>

        <div class="table-wrap">
            <table>
                <thead>
                    <tr>
                        <th style="width: 8%;">지역</th>
                        <th style="width: 15%;">학교명</th>
                        <th style="width: 52%;">공고 제목</th>
                        <th style="width: 13%;">날짜</th>
                        <th style="width: 12%;">원문 링크</th>
                    </tr>
                </thead>
                <tbody id="job-list">
                    {rows_html}
                </tbody>
            </table>
        </div>
    </div>

    <script>
        function filterRegion(region, btn) {{
            document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            document.querySelectorAll('#job-list tr').forEach(row => {{
                if (region === '전체' || row.dataset.region === region) {{
                    row.style.display = '';
                }} else {{
                    row.style.display = 'none';
                }}
            }});
        }}
    </script>
</body>
</html>
"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(doc)


if __name__ == "__main__":
    cache = load_cache()
    detail_state = {"count": 0}
    all_jobs = []

    for region, url in SITES:
        all_jobs.extend(scrape_site(region, url, cache, detail_state))

    all_jobs.sort(key=lambda x: x["date"] if x["date"] != "-" else "", reverse=True)
    generate_html(all_jobs)
    save_cache(cache)

    print(
        f"완료: 총 {len(all_jobs)}건 업데이트 / "
        f"이번 신규 본문검사 {detail_state['count']}건 / 누적 기록 {len(cache['checked'])}건"
    )
