"""리그피디아에서 프로 경기 타임라인(라이엇 match-v5 JSON)을 받아 data/raw에 저장한다.

1단계: Cargo API의 MatchScheduleGame 표에서 경기 목록(경기 ID, 블루/레드 팀, 승리 팀)을 받는다.
2단계: 경기마다 'V5 data:<ID>'(경기 요약)와 'V5 data:<ID>/Timeline'(1분 단위 타임라인) 페이지를 받는다.

- 이미 받은 경기는 건너뛰므로 중간에 끊겨도 다시 실행하면 이어서 받는다.
- 리그피디아는 요청 횟수를 제한하므로 요청 사이에 쉬고, 제한에 걸리면 기다렸다가 다시 시도한다.
- 원본 JSON은 gzip으로 압축해서 저장한다 (경기당 약 1MB → 약 0.1MB).

실행: python collect_timelines.py
"""
import csv
import gzip
import json
import os
import sys
import time
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")   # 윈도우 콘솔·로그 파일에서 한글이 깨지지 않게

API = "https://lol.fandom.com/api.php"
HEADERS = {"User-Agent": "school-data-tutorial/0.1 (student project, low rate)"}
HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "data", "raw")
GAMES_CSV = os.path.join(HERE, "data", "games.csv")

# 받을 대회: LCK 정규·플레이오프·LCK컵, MSI, 월즈 (LPL은 타임라인이 공개되지 않음)
OVERVIEW_PATTERNS = []
for year in (2024, 2025, 2026):
    OVERVIEW_PATTERNS += [f"LCK/{year}%", f"{year} Mid-Season Invitational%", f"{year} Season World Championship%"]
# 세이버메트릭스 노트북용: 2022·2023 LCK 추가 (5시즌)
OVERVIEW_PATTERNS += ["LCK/2022%", "LCK/2023%"]

PAUSE = 4          # 요청 사이 기본 대기(초)
BATCH = 3          # 한 번에 받을 경기 수 (경기당 페이지 2개)


def api_get(params):
    """API를 호출해 JSON을 돌려준다. 요청 제한이나 일시 오류가 나면 기다렸다가 다시 시도한다."""
    url = API + "?" + urllib.parse.urlencode(params)
    wait = 30
    for _ in range(12):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=120) as r:
                data = json.load(r)
            if "error" in data:
                print(f"  API 오류: {data['error'].get('info')} → {wait}초 대기", flush=True)
                time.sleep(wait); wait = min(wait * 2, 300); continue
            return data
        except Exception as e:  # 네트워크 오류, 502 등
            print(f"  요청 실패: {e} → {wait}초 대기", flush=True)
            time.sleep(wait); wait = min(wait * 2, 300)
    raise RuntimeError("요청을 계속 실패했습니다: " + url[:200])


def fetch_game_list(patterns=None):
    """MatchScheduleGame 표에서 라이엇 경기 ID가 있는 경기 목록을 받는다."""
    patterns = patterns or OVERVIEW_PATTERNS
    fields = ["MSG.GameId", "MSG.MatchId", "MSG.OverviewPage", "MSG.Blue", "MSG.Red", "MSG.Winner",
              "MSG.N_GameInMatch", "MSG.RiotPlatformGameId"]
    rows = []
    for pattern in patterns:
        offset = 0
        while True:
            data = api_get(dict(action="cargoquery", format="json", tables="MatchScheduleGame=MSG",
                                fields=",".join(fields), limit="500", offset=str(offset),
                                where=f"MSG.OverviewPage LIKE '{pattern}' AND MSG.RiotPlatformGameId IS NOT NULL",
                                order_by="MSG.GameId"))
            got = [x["title"] for x in data["cargoquery"]]
            rows += got; offset += len(got)
            time.sleep(PAUSE)
            if len(got) < 500:
                break
        print(f"{pattern}: {offset}경기", flush=True)
    return rows


def update_game_list():
    """games.csv가 이미 있으면, 아직 목록에 없는 대회 패턴만 받아서 뒤에 붙인다."""
    with open(GAMES_CSV, encoding="utf-8") as f:
        games = list(csv.DictReader(f))
    pages = {g["OverviewPage"] for g in games}
    new = [p for p in OVERVIEW_PATTERNS if not any(page.startswith(p.rstrip("%")) for page in pages)]
    if not new:
        return
    rows = fetch_game_list(new)
    with open(GAMES_CSV, "a", newline="", encoding="utf-8") as f:
        csv.DictWriter(f, fieldnames=list(games[0].keys())).writerows(rows)
    print(f"경기 목록에 {len(rows)}경기 추가", flush=True)


DRAFT_CSV = os.path.join(HERE, "data", "draft.csv")


def fetch_draft_info():
    """경기별 선픽 팀과 선택권 정보 (2026 First Selection 규칙부터 기록됨)를 받아 data/draft.csv로 저장한다.

    - FirstSelection: 선택권을 가진 팀 (진영과 픽 순서 중 하나를 먼저 고름)
    - Selection: 진영을 고른 팀 / PickSelection: 픽 순서를 고른 팀 / FirstPick: 실제로 첫 픽을 한 팀
    """
    fields = ["MSG.RiotPlatformGameId", "MSG.FirstPick", "MSG.Selection", "MSG.PickSelection", "MSG.FirstSelection"]
    rows = []
    for pattern in OVERVIEW_PATTERNS:
        offset = 0
        while True:
            data = api_get(dict(action="cargoquery", format="json", tables="MatchScheduleGame=MSG",
                                fields=",".join(fields), limit="500", offset=str(offset),
                                where=f"MSG.OverviewPage LIKE '{pattern}' AND MSG.RiotPlatformGameId IS NOT NULL",
                                order_by="MSG.GameId"))
            got = [x["title"] for x in data["cargoquery"]]
            rows += got; offset += len(got)
            time.sleep(PAUSE)
            if len(got) < 500:
                break
    with open(DRAFT_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    print(f"draft.csv: {len(rows)}경기", flush=True)


def save_gz(path, obj):
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(obj, f, separators=(",", ":"))


def fetch_pages(game_ids):
    """여러 경기의 요약·타임라인 페이지를 한 번에 받아 저장한다. 페이지가 없는 경기 ID 목록을 돌려준다."""
    titles = []
    for gid in game_ids:
        titles += [f"V5 data:{gid}", f"V5 data:{gid}/Timeline"]
    data = api_get(dict(action="query", format="json", prop="revisions", rvprop="content", rvslots="main",
                        titles="|".join(titles)))
    missing = []
    for page in data["query"]["pages"].values():
        title = page["title"]                       # 예: 'V5 data:LOLTMNT02 223033/Timeline'
        gid = title.split(":", 1)[1].split("/")[0].replace(" ", "_")
        if "missing" in page:
            missing.append(title); continue
        content = json.loads(page["revisions"][0]["slots"]["main"]["*"])
        kind = "timeline" if title.endswith("/Timeline") else "data"
        save_gz(os.path.join(RAW, f"{gid}_{kind}.json.gz"), content)
    return missing


def main(limit=None):
    os.makedirs(RAW, exist_ok=True)
    if not os.path.exists(GAMES_CSV):
        games = fetch_game_list()
        with open(GAMES_CSV, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(games[0].keys())); w.writeheader(); w.writerows(games)
    else:
        update_game_list()
    if not os.path.exists(DRAFT_CSV):
        fetch_draft_info()
    with open(GAMES_CSV, encoding="utf-8") as f:
        games = list(csv.DictReader(f))
    todo = [g["RiotPlatformGameId"] for g in games
            if not os.path.exists(os.path.join(RAW, f"{g['RiotPlatformGameId']}_timeline.json.gz"))]
    if limit:
        todo = todo[:limit]
    print(f"전체 {len(games)}경기, 남은 경기 {len(todo)}", flush=True)
    missing_all = []
    for i in range(0, len(todo), BATCH):
        missing_all += fetch_pages(todo[i:i + BATCH])
        done = min(i + BATCH, len(todo))
        if done % 30 == 0 or done == len(todo):
            print(f"{done}/{len(todo)} 완료, 없는 페이지 {len(missing_all)}개", flush=True)
        time.sleep(PAUSE)
    if missing_all:
        with open(os.path.join(HERE, "data", "missing_pages.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(missing_all))
    print("끝", flush=True)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
