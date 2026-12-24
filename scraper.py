import html
import re
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from datetime import datetime, timezone, timedelta
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ===== 여기서 조건을 쉽게 바꿀 수 있습니다 =====
REQUIRED_KEYWORD = "음악"     # 제목에 반드시 포함되어야 하는 단어
EXCLUDE_KEYWORDS = []         # 제외하고 싶은 단어 예: ["교육공무직", "방과후"]
MAX_PAGES = 5                 # 각 교육청에서 몇 페이지까지 예전 공고를 찾을지 설정 (예: 5 또는 10)
# ===============================================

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


def extract_school_name(title):
    """제목에서 학교명(OO초, OO중, OO고 등) 추출 시도"""
    match = re.search(r"([가-힣A-Za-z0-9]+(?:초등학교|중학교|고등학교|특수학교|초|중|고))", title)
    return match.group(1) if match else "-"


def extract_date(text):
    """YYYY-MM-DD, YYYY.MM.DD, YYYY/MM/DD 형태의 날짜 추출 및 표준화"""
    match = re.search(r"\d{4}[-./]\d{2}[-./]\d{2}", text)
    if not match:
        return "-"
    return match.group(0).replace(".", "-").replace("/", "-")


def get_row_titles(soup):
    """페이지 내 게시물 제목 집합 반환 (다음 페이지 이동 여부 확인용)"""
    titles = set()
    for row in soup.select("table tbody tr"):
        a_tag = row.select_one("a")
        if a_tag:
            t = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True))
            if t:
                titles.add(t)
    return titles


def parse_jobs_from_soup(soup, region, url, seen_jobs):
    """현재 페이지에서 '음악' 공고만 추출"""
    found = []
    for row in soup.select("table tbody tr"):
        a_tag = row.select_one("a")
        if not a_tag:
            continue

        title = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True))
        if not title:
            continue

        # 핵심 조건: '음악' 필수 포함 & 제외 키워드 필터링
        if REQUIRED_KEYWORD not in title:
            continue
        if any(bad in title for bad in EXCLUDE_KEYWORDS):
            continue

        row_text = row.get_text(" ", strip=True)
        date_str = extract_date(row_text)

        # 중복 공고 방지
        job_key = (region, title, date_str)
        if job_key in seen_jobs:
            continue
        seen_jobs.add(job_key)

        href = (a_tag.get("href") or "").strip()
        if href.startswith("javascript") or not href or href.startswith("#"):
            link = url
        else:
            link = urljoin(url, href)

        school = extract_school_name(title)

        tags = []
        if "기간제" in title:
            tags.append("기간제")
        if "시간강사" in title or "강사" in title:
            tags.append("시간강사")
        tag_str = ", ".join(tags) if tags else "음악채용"

        found.append({
            "region": region,
            "school": school,
            "title": title,
            "tag": tag_str,
            "date": date_str,
            "link": link,
        })
    return found


def find_page_href(soup, base_url, page_num):
    """페이지 번호 링크(<a href=...>) 탐색"""
    target_text = str(page_num)
    selectors = ".paging a, .pagination a, .page a, .board_page a, [class*='pag'] a, [class*='page_'] a"
    for a_tag in soup.select(selectors):
        if a_tag.get_text(strip=True) == target_text:
            href = (a_tag.get("href") or "").strip()
            if href and not href.lower().startswith("javascript") and not href.startswith("#"):
                return urljoin(base_url, href)
    return None


def find_form_strategies(soup, base_url):
    """전자정부프레임워크 등 숨겨진 <form> 기반 페이지 이동 탐색"""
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
    """탐색된 방식으로 특정 페이지 HTML 요청"""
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


def scrape_site(region, url):
    results = []
    seen_jobs = set()
    seen_row_titles = set()
    session = requests.Session()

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
    results.extend(parse_jobs_from_soup(first_soup, region, url, seen_jobs))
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

        results.extend(parse_jobs_from_soup(next_soup, region, url, seen_jobs))
        prev_soup = next_soup
        pages_loaded += 1

    print(f"[{region}] {pages_loaded}페이지 확인 / '{REQUIRED_KEYWORD}' 공고 {len(results)}건")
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

            rows_html += f"""
            <tr data-region="{safe_region}">
                <td><span class="badge region">{safe_region}</span></td>
                <td><strong>{safe_school}</strong></td>
                <td>
                    <span class="badge type">{safe_tag}</span>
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
        .btn {{ display: inline-block; padding: 5px 10px; background: #2563eb; color: #fff !important; border-radius: 6px; font-size: 12px; text-decoration: none !important; white-space: nowrap; }}
        .btn:hover {{ background: #1d4ed8; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>🎵 전북 음악 교사·시간강사 채용 공고</h1>
        <div class="meta">마지막 자동 업데이트: {now_str} | 검색 범위: 최근 {MAX_PAGES}페이지 | 총 {len(jobs)}건</div>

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
    all_jobs = []
    for region, url in SITES:
        all_jobs.extend(scrape_site(region, url))
    all_jobs.sort(key=lambda x: x["date"] if x["date"] != "-" else "", reverse=True)
    generate_html(all_jobs)
    print(f"총 {len(all_jobs)}건의 '{REQUIRED_KEYWORD}' 채용 공고를 업데이트했습니다.")
