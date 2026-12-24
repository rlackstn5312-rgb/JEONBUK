import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin
from datetime import datetime, timezone, timedelta
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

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

def extract_school_name(title):
    """제목에서 학교명(OO초, OO중, OO고 등) 추출 시도"""
    match = re.search(r"([가-힣A-Za-z0-9]+(?:초등학교|중학교|고등학교|특수학교|초|중|고))", title)
    return match.group(1) if match else "-"

def extract_date(text):
    """YYYY-MM-DD 또는 YYYY.MM.DD 형태의 날짜 추출"""
    match = re.search(r"\d{4}[-./]\d{2}[-./]\d{2}", text)
    return match.group(0) if match else "-"

def scrape_site(region, url):
    results = []
    try:
        res = requests.get(url, headers=HEADERS, timeout=15, verify=False)
        res.encoding = "utf-8"
        soup = BeautifulSoup(res.text, "html.parser")

        rows = soup.select("table tbody tr")
        for row in rows:
            a_tag = row.select_one("a")
            if not a_tag:
                continue

            title = a_tag.get_text(strip=True)

            # 핵심 조건: '음악' 키워드 필수 포함
            #if "음악" not in title:
            #    continue

            href = a_tag.get("href", "")
            # 자바스크립트 링크인 경우 게시판 메인으로 연결, 일반 링크면 전체 URL 조합
            if href.startswith("javascript") or not href:
                link = url
            else:
                link = urljoin(url, href)

            # 행 전체 텍스트에서 날짜(등록일 또는 마감일) 추출
            row_text = row.get_text(" ", strip=True)
            date_str = extract_date(row_text)
            school = extract_school_name(title)

            # 유형 태그 확인
            tags = []
            if "기간제" in title:
                tags.append("기간제")
            if "시간강사" in title or "강사" in title:
                tags.append("시간강사")
            tag_str = ", ".join(tags) if tags else "음악채용"

            results.append({
                "region": region,
                "school": school,
                "title": title,
                "tag": tag_str,
                "date": date_str,
                "link": link,
            })
    except Exception as e:
        print(f"[{region}] 수집 중 오류 발생: {e}")

    return results

def generate_html(jobs):
    kst = timezone(timedelta(hours=9))
    now_str = datetime.now(kst).strftime("%Y-%m-%d %H:%M KST")

    rows_html = ""
    if not jobs:
        rows_html = """
        <tr>
            <td colspan="5" style="text-align:center; padding: 40px; color: #666;">
                현재 수집된 '음악' 관련 채용 공고가 없습니다.
            </td>
        </tr>
        """
    else:
        for job in jobs:
            rows_html += f"""
            <tr data-region="{job['region']}">
                <td><span class="badge region">{job['region']}</span></td>
                <td><strong>{job['school']}</strong></td>
                <td>
                    <span class="badge type">{job['tag']}</span>
                    <a href="{job['link']}" target="_blank" rel="noopener noreferrer">{job['title']}</a>
                </td>
                <td>{job['date']}</td>
                <td><a class="btn" href="{job['link']}" target="_blank" rel="noopener noreferrer">원문 보기</a></td>
            </tr>
            """

    html = f"""<!DOCTYPE html>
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
        table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
        th, td {{ padding: 12px 10px; border-bottom: 1px solid #eee; text-align: left; }}
        th {{ background: #f8fafc; font-weight: 600; color: #444; }}
        a {{ color: #1d4ed8; text-decoration: none; }}
        a:hover {{ text-decoration: underline; }}
        .badge {{ display: inline-block; padding: 3px 8px; border-radius: 6px; font-size: 12px; font-weight: 600; }}
        .badge.region {{ background: #e0f2fe; color: #0369a1; }}
        .badge.type {{ background: #fef3c7; color: #b45309; margin-right: 6px; }}
        .btn {{ display: inline-block; padding: 5px 10px; background: #2563eb; color: #fff !important; border-radius: 6px; font-size: 12px; text-decoration: none !important; }}
        .btn:hover {{ background: #1d4ed8; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>🎵 전북 음악 교사·시간강사 채용 공고</h1>
        <div class="meta">마지막 자동 업데이트: {now_str} | 총 {len(jobs)}건</div>

        <div class="filters" id="filters">
            <button class="filter-btn active" onclick="filterRegion('전체', this)">전체</button>
            <button class="filter-btn" onclick="filterRegion('전주', this)">전주</button>
            <button class="filter-btn" onclick="filterRegion('완주', this)">완주</button>
            <button class="filter-btn" onclick="filterRegion('익산', this)">익산</button>
            <button class="filter-btn" onclick="filterRegion('군산', this)">군산</button>
            <button class="filter-btn" onclick="filterRegion('임실', this)">임실</button>
            <button class="filter-btn" onclick="filterRegion('진안', this)">진안</button>
            <button class="filter-btn" onclick="filterRegion('장수', this)">장수</button>
            <button class="filter-btn" onclick="filterRegion('무주', this)">무주</button>
            <button class="filter-btn" onclick="filterRegion('부안', this)">부안</button>
            <button class="filter-btn" onclick="filterRegion('고창', this)">고창</button>
            <button class="filter-btn" onclick="filterRegion('남원', this)">남원</button>
            <button class="filter-btn" onclick="filterRegion('순창', this)">순창</button>
        </div>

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
        f.write(html)

if __name__ == "__main__":
    all_jobs = []
    for region, url in SITES:
        all_jobs.extend(scrape_site(region, url))
    # 최신 날짜순 정렬
    all_jobs.sort(key=lambda x: x["date"], reverse=True)
    generate_html(all_jobs)
    print(f"총 {len(all_jobs)}건의 음악 채용 공고를 업데이트했습니다.")
