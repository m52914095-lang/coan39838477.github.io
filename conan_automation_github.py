import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

HTML_FILE = Path("index.html")
DOODSTREAM_API_KEY = os.environ.get("DOODSTREAM_API_KEY", "").strip()
BASE_EPISODE = int(os.environ.get("BASE_EPISODE", "1193"))
BASE_DATE = os.environ.get("BASE_DATE", "2026-03-14")

EPISODE_OVERRIDE = os.environ.get("EPISODE_OVERRIDE", "").strip()
BATCH_COUNT = int(os.environ.get("BATCH_COUNT", "1"))
NYAA_UPLOADER_URL = os.environ.get("NYAA_UPLOADER_URL", "").strip()
CUSTOM_SEARCH_QUERY = os.environ.get("CUSTOM_SEARCH_QUERY", "").strip()

# Main source priority from GH secret/input. Supports both MAIN_SOURCE and Main_Source.
MAIN_SOURCE = (os.environ.get("MAIN_SOURCE") or os.environ.get("Main_Source") or "Erai-raws").strip()
# Optional comma-separated additional source labels/user URLs.
ADDITIONAL_SOURCES = os.environ.get("ADDITIONAL_SOURCES", "").strip()

# Sync Dood library entries (episodes + movies) into HTML when possible.
SYNC_DOOD_LIBRARY = os.environ.get("SYNC_DOOD_LIBRARY", "1").strip().lower() in {"1", "true", "yes"}

DOOD_API_BASE = "https://doodapi.co/api"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Mozilla/5.0 (ConanAutomationBot/1.0)"})


def log(msg: str) -> None:
    print(msg, flush=True)


def parse_episode_overrides(raw: str) -> List[int]:
    if not raw:
        return []
    out: List[int] = []
    for token in re.split(r"[\s,]+", raw):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            a, b = token.split("-", 1)
            if a.isdigit() and b.isdigit():
                lo, hi = sorted((int(a), int(b)))
                out.extend(range(lo, hi + 1))
        elif token.isdigit():
            out.append(int(token))
    return sorted(set(out))


def get_expected_episode() -> int:
    base_dt = datetime.strptime(BASE_DATE, "%Y-%m-%d")
    weeks_passed = max(0, (datetime.utcnow() - base_dt).days // 7)
    return BASE_EPISODE + weeks_passed


def build_target_episodes() -> List[int]:
    overrides = parse_episode_overrides(EPISODE_OVERRIDE)
    if overrides:
        return overrides
    latest = get_expected_episode()
    count = max(1, BATCH_COUNT)
    start = max(1, latest - count + 1)
    return list(range(start, latest + 1))


def parse_nyaa_username(source: str) -> Optional[str]:
    source = source.strip()
    if not source:
        return None
    if "nyaa.si/user/" in source:
        m = re.search(r"nyaa\.si/user/([^/?#]+)", source)
        return m.group(1) if m else None
    if re.fullmatch(r"[A-Za-z0-9_.-]+", source):
        return source
    return None


def nyaa_search(query: str, uploader_hint: str = "") -> Optional[str]:
    user = parse_nyaa_username(uploader_hint)
    if user:
        url = f"https://nyaa.si/user/{user}?f=0&c=0_0&q={requests.utils.quote(query)}"
    else:
        url = f"https://nyaa.si/?f=0&c=0_0&q={requests.utils.quote(query)}"
    log(f"Searching Nyaa: {url}")
    try:
        r = SESSION.get(url, timeout=30)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for row in soup.select("tr.success, tr.default"):
            for link in row.select("a[href]"):
                href = link.get("href", "")
                if href.startswith("magnet:"):
                    return href
    except Exception as exc:
        log(f"Nyaa search error ({query}): {exc}")
    return None


def find_magnet_for_episode(ep: int) -> Optional[str]:
    if CUSTOM_SEARCH_QUERY:
        return nyaa_search(CUSTOM_SEARCH_QUERY, NYAA_UPLOADER_URL)

    sources = [s.strip() for s in [MAIN_SOURCE] + ADDITIONAL_SOURCES.split(",") if s.strip()]
    if not sources:
        sources = ["Erai-raws"]

    queries = [
        f"[{MAIN_SOURCE}] Detective Conan - {ep} [1080p]",
        f"Detective Conan - {ep} [1080p]",
        f"Detective Conan - {ep}",
    ]

    for q in queries:
        for src in sources:
            magnet = nyaa_search(q, src)
            if magnet:
                log(f"Found magnet for episode {ep} using source '{src}' and query '{q}'.")
                return magnet

    if NYAA_UPLOADER_URL:
        for q in queries:
            magnet = nyaa_search(q, NYAA_UPLOADER_URL)
            if magnet:
                return magnet
    return None


def run(cmd: List[str], **kwargs) -> subprocess.CompletedProcess:
    log("$ " + " ".join(cmd))
    return subprocess.run(cmd, check=True, **kwargs)


def download_torrent(magnet: str, ep: int) -> Optional[Path]:
    out_dir = Path("downloads") / f"ep_{ep}"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        run(["aria2c", "--seed-time=0", "--dir", str(out_dir), magnet])
    except subprocess.CalledProcessError as exc:
        log(f"aria2c failed for ep {ep}: {exc}")
        return None

    candidates = sorted(out_dir.glob("*.mkv"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        log(f"No MKV found in {out_dir}")
        return None
    return candidates[0]


def pick_subtitle_file(video_file: Path) -> Optional[Path]:
    subs = []
    for ext in ("*.ass", "*.srt", "*.ssa"):
        subs.extend(video_file.parent.glob(ext))
    if not subs:
        return None

    base = video_file.stem.lower()
    scored = []
    for sub in subs:
        score = 0
        name = sub.stem.lower()
        if name == base:
            score += 5
        if base in name or name in base:
            score += 3
        if "english" in name or "eng" in name:
            score += 2
        scored.append((score, sub.stat().st_mtime, sub))

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return scored[0][2]


def hardsub_video(video_file: Path, subtitle_file: Optional[Path], ep: int) -> Optional[Path]:
    output_file = video_file.parent / f"detective_conan_ep_{ep}_hardsub.mp4"
    escaped_video = str(video_file).replace("'", "\\'")
    vf = f"subtitles='{escaped_video}'"
    if subtitle_file:
        escaped_sub = str(subtitle_file).replace("'", "\\'")
        vf = f"subtitles='{escaped_sub}'"
        log(f"Using subtitle file for hard-sub: {subtitle_file}")
    else:
        log("No external subtitle file found; ffmpeg will use embedded subtitles if available.")

    cmd = [
        "ffmpeg", "-y", "-i", str(video_file),
        "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "copy", str(output_file),
    ]
    try:
        run(cmd, capture_output=True, text=True)
        return output_file
    except subprocess.CalledProcessError as exc:
        log(f"Hard-sub encode failed for ep {ep}: {exc}")
        return None


def dood_get_upload_server() -> Optional[str]:
    if not DOODSTREAM_API_KEY:
        log("DOODSTREAM_API_KEY missing; cannot upload.")
        return None
    try:
        r = SESSION.get(f"{DOOD_API_BASE}/upload/server", params={"key": DOODSTREAM_API_KEY}, timeout=30)
        data = r.json()
        if data.get("status") == 200:
            return data.get("result")
        log(f"Dood upload server error: {data}")
    except Exception as exc:
        log(f"Dood upload server exception: {exc}")
    return None


def upload_to_doodstream(file_path: Path, title: str, folder_id: str = "") -> Optional[str]:
    server = dood_get_upload_server()
    if not server:
        return None
    log(f"Uploading to DoodStream: {file_path.name} as '{title}'")
    try:
        with file_path.open("rb") as fh:
            files = {"file": (file_path.name, fh)}
            data = {"api_key": DOODSTREAM_API_KEY, "title": title}
            if folder_id:
                data["fld_id"] = folder_id
            r = SESSION.post(f"{server}?{DOODSTREAM_API_KEY}", files=files, data=data, timeout=1800)
        payload = r.json()
        if payload.get("status") == 200 and payload.get("result"):
            code = payload["result"][0].get("filecode")
            if code:
                return f"https://doodstream.com/e/{code}"
        log(f"Upload failed payload: {payload}")
    except Exception as exc:
        log(f"Upload exception: {exc}")
    return None


def _replace_ep_db_entry(content: str, episode: int, entry_obj: Dict) -> str:
    line = f'    EP_DB[{episode}] = {json.dumps(entry_obj, ensure_ascii=False)};'
    pattern = re.compile(rf'^\s*EP_DB\[{episode}\]\s*=\s*.*?;\s*$', re.MULTILINE)
    if pattern.search(content):
        return pattern.sub(line, content, count=1)

    last_match = None
    for m in re.finditer(r'^\s*EP_DB\[\d+\]\s*=\s*.*?;\s*$', content, re.MULTILINE):
        last_match = m
    if last_match:
        insert_at = last_match.end()
        return content[:insert_at] + "\n" + line + content[insert_at:]

    marker = 'const EP_DB = {};' 
    if marker in content:
        return content.replace(marker, marker + "\n" + line)
    return content + "\n" + line + "\n"


def update_html_episode(episode: int, soft_url: Optional[str], hard_url: Optional[str]) -> bool:
    if not HTML_FILE.exists():
        log(f"{HTML_FILE} not found")
        return False
    content = HTML_FILE.read_text(encoding="utf-8")

    # Parse existing entry if present.
    m = re.search(rf'EP_DB\[{episode}\]\s*=\s*(\{{.*?\}});', content)
    entry = {"original": {}, "remastered": {}}
    if m:
        try:
            entry = json.loads(m.group(1))
        except Exception:
            pass
    entry.setdefault("original", {})
    entry.setdefault("remastered", {})

    if soft_url:
        entry["original"]["soft"] = soft_url
    if hard_url:
        entry["original"]["hard"] = hard_url

    content = _replace_ep_db_entry(content, episode, entry)

    # Ensure EP_MAX tracks latest episode.
    content = re.sub(r'\b(let|const)\s+EP_MAX\s*=\s*\d+\s*;', f'let EP_MAX = {episode};', content, count=1)
    content = re.sub(r'EPISODES\s+1–\d+', f'EPISODES 1–{episode}', content, count=1)

    HTML_FILE.write_text(content, encoding="utf-8")
    log(f"Updated HTML for episode {episode} (soft={bool(soft_url)} hard={bool(hard_url)}).")
    return True


def list_dood_files() -> List[Dict]:
    if not DOODSTREAM_API_KEY:
        return []
    files: List[Dict] = []
    page = 1
    while True:
        try:
            r = SESSION.get(f"{DOOD_API_BASE}/file/list", params={"key": DOODSTREAM_API_KEY, "page": page, "per_page": 200}, timeout=30)
            data = r.json()
        except Exception as exc:
            log(f"Dood list error on page {page}: {exc}")
            break
        if data.get("status") != 200:
            log(f"Dood list returned status {data.get('status')} on page {page}. msg={data.get('msg')}")
            break
        chunk = data.get("result", {}).get("files", [])
        if not chunk:
            break
        files.extend(chunk)
        total_pages = int(data.get("result", {}).get("total_pages", page))
        if page >= total_pages:
            break
        page += 1
    return files


def _normalize_title(s: str) -> str:
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def sync_library_links_into_html() -> None:
    if not SYNC_DOOD_LIBRARY:
        return
    files = list_dood_files()
    if not files:
        log("No Dood library files available for sync (or API unavailable).")
        return

    content = HTML_FILE.read_text(encoding="utf-8")

    # Episode map from title parser.
    ep_links: Dict[int, Dict[str, str]] = {}
    movie_hard_by_id: Dict[int, str] = {}

    movie_id_to_title: Dict[int, str] = {}
    for m in re.finditer(r'\{\s*id:(\d+),\s*title:"([^"]+)"', content):
        mid = int(m.group(1))
        if 1 <= mid <= 28:
            movie_id_to_title[mid] = m.group(2)

    normalized_movies = {mid: _normalize_title(title) for mid, title in movie_id_to_title.items()}

    for f in files:
        title = str(f.get("title", "")).strip()
        folder = str(f.get("fld", "") or f.get("folder", "")).strip()
        code = str(f.get("file_code", "") or f.get("filecode", "")).strip()
        if not code:
            continue
        url = f"https://doodstream.com/e/{code}"
        up = title.upper()

        ep_match = re.search(r'(?:EP(?:ISODE)?\s*|^)(\d{1,4})(?!\d)', up)
        if ep_match:
            ep = int(ep_match.group(1))
            ep_links.setdefault(ep, {})
            if any(k in up for k in ["HARD", "HS", "H-SUB"]):
                ep_links[ep]["hard"] = url
            elif any(k in up for k in ["SOFT", "SS", "RAW", "WEBDL"]):
                ep_links[ep]["soft"] = url
            elif "DUB" in up:
                ep_links[ep]["dub"] = url
            continue

        # Movie matching by explicit movie id or by title fuzzy-normalized includes.
        mm = re.search(r'\bMOVIE\s*(\d{1,2})\b', up)
        target_mid = int(mm.group(1)) if mm and int(mm.group(1)) in movie_id_to_title else None
        if target_mid is None:
            nt = _normalize_title(title + " " + folder)
            for mid, mtitle in normalized_movies.items():
                if mtitle and mtitle in nt:
                    target_mid = mid
                    break
        if target_mid is not None and any(k in up for k in ["HARD", "HS", "H-SUB", "SUB"]):
            movie_hard_by_id[target_mid] = url

    # Apply episode updates.
    for ep, buckets in sorted(ep_links.items()):
        m = re.search(rf'EP_DB\[{ep}\]\s*=\s*(\{{.*?\}});', content)
        entry = {"original": {}, "remastered": {}}
        if m:
            try:
                entry = json.loads(m.group(1))
            except Exception:
                pass
        entry.setdefault("original", {})
        entry.setdefault("remastered", {})
        for k in ("soft", "hard", "dub"):
            if buckets.get(k):
                entry["original"][k] = buckets[k]
        content = _replace_ep_db_entry(content, ep, entry)

    # Apply movie hard-sub updates.
    for mid, url in sorted(movie_hard_by_id.items()):
        pattern = re.compile(rf'^(\s*MOVIE_DB\[{mid}\]\.original\.hard\s*=\s*").*?(";.*)$', re.MULTILINE)
        if pattern.search(content):
            content = pattern.sub(rf'\1{url}\2', content, count=1)
        else:
            marker = 'function hasMovieLink(id){'
            line = f'    MOVIE_DB[{mid}].original.hard = "{url}"; // Auto-synced from Dood library\n'
            idx = content.find(marker)
            if idx != -1:
                content = content[:idx] + line + content[idx:]

    # Update EP_MAX to max episode present in EP_DB.
    eps = [int(x) for x in re.findall(r'EP_DB\[(\d+)\]', content)]
    if eps:
        latest = max(eps)
        content = re.sub(r'\b(let|const)\s+EP_MAX\s*=\s*\d+\s*;', f'let EP_MAX = {latest};', content, count=1)
        content = re.sub(r'EPISODES\s+1–\d+', f'EPISODES 1–{latest}', content, count=1)

    HTML_FILE.write_text(content, encoding="utf-8")
    log(f"Library sync complete. Parsed files={len(files)} ep_updates={len(ep_links)} movie_hard_updates={len(movie_hard_by_id)}")


def process_episode(ep: int) -> bool:
    log(f"=== Processing episode {ep} ===")
    magnet = find_magnet_for_episode(ep)
    if not magnet:
        log(f"Episode {ep}: no torrent source found.")
        return False

    mkv = download_torrent(magnet, ep)
    if not mkv:
        return False

    subtitle = pick_subtitle_file(mkv)

    soft_url = upload_to_doodstream(mkv, f"Detective Conan Episode {ep} SS")

    hard_file = hardsub_video(mkv, subtitle, ep)
    hard_url = upload_to_doodstream(hard_file, f"Detective Conan Episode {ep} HS") if hard_file else None

    updated = update_html_episode(ep, soft_url, hard_url)

    # Cleanup
    for p in [mkv, subtitle, hard_file]:
        try:
            if p and Path(p).exists():
                Path(p).unlink()
        except Exception:
            pass

    return updated


def main() -> None:
    targets = build_target_episodes()
    log(f"Main source: {MAIN_SOURCE}")
    log(f"Batch targets: {targets}")

    updated_any = False
    for ep in targets:
        try:
            ok = process_episode(ep)
            updated_any = updated_any or ok
        except Exception as exc:
            log(f"Episode {ep} processing crashed: {exc}")

    # Sync from full Dood library (episodes + movie hard subs) if API allows.
    try:
        sync_library_links_into_html()
        updated_any = True
    except Exception as exc:
        log(f"Library sync skipped due to error: {exc}")

    if not updated_any:
        log("No HTML updates performed.")


if __name__ == "__main__":
    main()
