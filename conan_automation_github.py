import requests
from bs4 import BeautifulSoup
import os
import subprocess
from datetime import datetime
import sys
import re
import json

# --- CONFIGURATION ---
DOODSTREAM_API_KEY = os.environ.get('DOODSTREAM_API_KEY', '554366xrjxeza9m7e4m02v')
BASE_EPISODE = 1193
BASE_DATE = '2026-03-14'

# Inputs from GitHub Actions
EPISODE_OVERRIDE = os.environ.get('EPISODE_OVERRIDE')
NYAA_UPLOADER_URL = os.environ.get('NYAA_UPLOADER_URL', '') 
CUSTOM_SEARCH_QUERY = os.environ.get('CUSTOM_SEARCH_QUERY', '')

HTML_FILE = "index.html"

# --- UTILS ---
def get_expected_episode(episode_override=None):
    if episode_override and str(episode_override).isdigit():
        return int(episode_override)
    base_dt = datetime.strptime(BASE_DATE, '%Y-%m-%d')
    now = datetime.now()
    weeks_passed = (now - base_dt).days // 7
    return BASE_EPISODE + max(0, weeks_passed)

def find_magnet(episode):
    if CUSTOM_SEARCH_QUERY:
        print(f"Using custom search query: {CUSTOM_SEARCH_QUERY}")
        return search_nyaa(CUSTOM_SEARCH_QUERY, NYAA_UPLOADER_URL)
    primary_query = f'[Erai-raws] Detective Conan - {episode} [1080p]'
    magnet = search_nyaa(primary_query)
    if not magnet and NYAA_UPLOADER_URL:
        print(f"Primary source not found. Trying secondary uploader: {NYAA_UPLOADER_URL}")
        secondary_query = f'Detective Conan - {episode}'
        magnet = search_nyaa(secondary_query, NYAA_UPLOADER_URL)
    return magnet

def search_nyaa(query, uploader_url=None):
    if uploader_url:
        match = re.search(r'nyaa\.si/user/([^/?]+)', uploader_url)
        if match:
            username = match.group(1)
            url = f'https://nyaa.si/user/{username}?f=0&c=0_0&q={requests.utils.quote(query)}'
        else:
            url = f'https://nyaa.si/?f=0&c=0_0&q={requests.utils.quote(query)}'
    else:
        url = f'https://nyaa.si/?f=0&c=0_0&q={requests.utils.quote(query)}'
    print(f"Searching Nyaa at: {url}")
    try:
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, 'html.parser')
        for row in soup.select('tr.success, tr.default'):
            links = row.find_all('a', href=True)
            for link in links:
                if link['href'].startswith('magnet:'):
                    return link['href']
    except Exception as e:
        print(f"Error searching Nyaa: {e}")
    return None

def download_torrent(magnet):
    print("Downloading via aria2c (NO SEEDING)...")
    try:
        subprocess.run(['aria2c', '--seed-time=0', magnet], check=True)
    except subprocess.CalledProcessError as e:
        print(f"aria2c download failed: {e}")
        return None
    files = [f for f in os.listdir('.') if f.endswith('.mkv') and 'Detective Conan' in f]
    if not files: return None
    files.sort(key=os.path.getmtime, reverse=True)
    return files[0]

def escape_ffmpeg_path(path):
    p = path.replace('\\', '\\\\').replace("'", "\\'").replace(':', '\\:')
    p = p.replace('[', '\\[').replace(']', '\\]')
    return p

def hardsub_video(input_file):
    output_file = "processed_episode.mp4"
    print(f"Hard-subbing {input_file} to {output_file}...")
    escaped_input = escape_ffmpeg_path(input_file)
    cmd = [
        'ffmpeg', '-y', '-i', input_file, 
        '-vf', f"subtitles='{escaped_input}'", 
        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '22', 
        '-c:a', 'copy', output_file
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True)
        return output_file
    except subprocess.CalledProcessError:
        cmd_alt = ['ffmpeg', '-y', '-i', input_file, '-vf', f"subtitles={escaped_input}", '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '22', '-c:a', 'copy', output_file]
        try:
            subprocess.run(cmd_alt, check=True)
            return output_file
        except: return None

def upload_to_doodstream(file_path, title):
    print(f"Uploading {title} to DoodStream...")
    try:
        server_resp = requests.get(f'https://doodapi.co/api/upload/server?key={DOODSTREAM_API_KEY}', timeout=20).json()
        if server_resp.get('status') != 200: return None
        upload_url = server_resp['result']
        with open(file_path, 'rb') as f:
            files = {'file': (os.path.basename(file_path), f)}
            data = {'api_key': DOODSTREAM_API_KEY, 'title': title}
            upload_resp = requests.post(f"{upload_url}?{DOODSTREAM_API_KEY}", files=files, data=data, timeout=600).json()
        if upload_resp.get('status') == 200:
            file_code = upload_resp['result'][0]['filecode']
            return f"https://doodstream.com/e/{file_code}"
    except Exception as e:
        print(f"Upload error: {e}")
    return None

def update_html(episode, version, embed_url):
    if not os.path.exists(HTML_FILE):
        print(f"Warning: {HTML_FILE} not found. Skipping sync.")
        return False
    with open(HTML_FILE, 'r', encoding='utf-8') as f:
        content = f.read()
    
    # Logic for V11_fixed.html structure:
    # EP_DB[ep] = { original: { soft: "", dub: "", hard: "" }, remastered: { soft: "", dub: "", hard: "" } }
    
    # Find the EP_DB line for this episode
    ep_pattern = rf'EP_DB\[{episode}\]\s*=\s*({{.*?}});'
    match = re.search(ep_pattern, content)
    
    if match:
        try:
            entry_json = match.group(1)
            # Convert JS object to valid JSON (replace single quotes or unquoted keys if necessary)
            # But here we assume it's already JSON-like as generated by our sync script
            entry = json.loads(entry_json.replace("'", '"'))
        except:
            entry = { "original": {}, "remastered": {} }
    else:
        entry = { "original": {}, "remastered": {} }

    if version == "HS":
        entry["original"]["hard"] = embed_url
    elif version == "SS":
        entry["original"]["soft"] = embed_url
    
    new_entry_line = f'    EP_DB[{episode}] = {json.dumps(entry)};'
    
    if match:
        content = content.replace(match.group(0), new_entry_line)
    else:
        # Append to the end of the EP_DB section
        content = content.replace('const EP_DB = {};', f'const EP_DB = {{}};\n{new_entry_line}')

    with open(HTML_FILE, 'w', encoding='utf-8') as f:
        f.write(content)
    print(f"HTML updated for Episode {episode} ({version})")
    return True

def main():
    episode = get_expected_episode(EPISODE_OVERRIDE)
    print(f"Targeting Episode: {episode}")
    magnet = find_magnet(episode)
    if not magnet:
        print(f"Episode {episode} not found yet.")
        sys.exit(0)
    mkv_file = download_torrent(magnet)
    if not mkv_file: sys.exit(1)
    ss_url = upload_to_doodstream(mkv_file, f"{episode} SS")
    if ss_url: update_html(episode, "SS", ss_url)
    mp4_file = hardsub_video(mkv_file)
    if mp4_file:
        hs_url = upload_to_doodstream(mp4_file, f"{episode} Hs")
        if hs_url: update_html(episode, "HS", hs_url)
    if os.path.exists(mkv_file): os.remove(mkv_file)
    if mp4_file and os.path.exists(mp4_file): os.remove(mp4_file)

if __name__ == "__main__":
    main()
