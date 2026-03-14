import os
import re
import json
import requests
from conan_utils import xor_encrypt
import argparse

# --- CONFIGURATION ---
DOOD_API_KEY = os.getenv("DOOD_API_KEY")
HTML_FILE = "index_final.html"
XOR_KEY_URL = "DetectiveConan2024"

# --- UTILS ---


def parse_title(title):
    """
    Parses the title to extract episode number and version type.
    Example: "Detective Conan Episode 1193 HS" -> (1193, "HS")
    """
    # Look for episode number
    ep_match = re.search(r'Episode\s*(\d+)', title, re.IGNORECASE)
    if not ep_match:
        # Try just finding a number
        ep_match = re.search(r'(\d+)', title)
    
    episode = ep_match.group(1) if ep_match else None
    
    # Determine version type
    version = "SS" # Default
    if "HS" in title.upper() or "HARD SUB" in title.upper() or "REMASTERED" in title.upper():
        version = "HS"
    elif "DUB" in title.upper():
        version = "DUB"
    elif "SS" in title.upper() or "SOFT SUB" in title.upper():
        version = "SS"
        
    return episode, version

# --- BULK SYNC ---
def bulk_sync():
    if not DOOD_API_KEY:
        print("Error: DOOD_API_KEY environment variable not set.")
        return

    print("Fetching all files from DoodStream...")
    all_files = []
    page = 1
    while True:
        resp = requests.get(f"https://doodapi.co/api/file/list?key={DOOD_API_KEY}&page={page}&per_page=200")
        data = resp.json()
        if data.get("status") != 200:
            print(f"Error fetching files: {data.get('msg')}")
            break
        
        files = data["result"]["files"]
        if not files:
            break
        
        all_files.extend(files)
        if page >= data["result"]["total_pages"]:
            break
        page += 1

    print(f"Found {len(all_files)} files.")
    
    hs_count = 0
    ss_count = 0
    dub_count = 0
    unparsed = []

    # Mapping system
    mapping = {} # { episode: { "HS": url, "SS": url, "DUB": url } }

    for f in all_files:
        title = f["title"]
        file_code = f["file_code"]
        embed_url = f"https://doodstream.com/e/{file_code}"
        
        episode, version = parse_title(title)
        if not episode:
            unparsed.append(title)
            continue
        
        if episode not in mapping:
            mapping[episode] = {}
        
        mapping[episode][version] = embed_url
        
        if version == "HS": hs_count += 1
        elif version == "SS": ss_count += 1
        elif version == "DUB": dub_count += 1

    # Update HTML
    if not os.path.exists(HTML_FILE):
        print(f"Error: {HTML_FILE} not found.")
        return

    with open(HTML_FILE, 'r', encoding='utf-8') as f:
        content = f.read()

    # 1. Update ENCRYPTED_REMASTERED_HARD
    hs_obj_pattern = r'(const\s+ENCRYPTED_REMASTERED_HARD\s*=\s*\{)([\s\S]*?)(\};)'
    match = re.search(hs_obj_pattern, content)
    if match:
        prefix, obj_content, suffix = match.groups()
        # Rebuild object content
        new_obj_lines = []
        # Keep existing if not in mapping? Or overwrite all?
        # Let's overwrite with what we found in DoodStream
        for ep, versions in sorted(mapping.items(), key=lambda x: int(x[0])):
            if "HS" in versions:
                enc_url = xor_encrypt(versions["HS"], XOR_KEY_URL)
                new_obj_lines.append(f'    {ep}: "{enc_url}",')
        
        new_obj_content = "\n" + "\n".join(new_obj_lines) + "\n"
        content = content.replace(match.group(0), f"{prefix}{new_obj_content}{suffix}")

    # 2. Update EP_DB
    # This is more complex because EP_DB entries are individual assignments
    # Let's find the section where EP_DB assignments are
    # We'll replace the entire block of EP_DB assignments
    db_section_pattern = r'(// EP_DB START\s*)([\s\S]*?)(// EP_DB END)'
    match = re.search(db_section_pattern, content)
    if match:
        prefix, db_content, suffix = match.groups()
        new_db_lines = []
        for ep, versions in sorted(mapping.items(), key=lambda x: int(x[0])):
            if "SS" in versions or "DUB" in versions:
                soft = versions.get("SS", "")
                dub = versions.get("DUB", "")
                new_db_lines.append(f'EP_DB[{ep}] = {{ original: {{ soft: "{soft}", dub: "{dub}" }} }};')
        
        new_db_content = "\n" + "\n".join(new_db_lines) + "\n"
        content = content.replace(match.group(0), f"{prefix}{new_db_content}{suffix}")

    with open(HTML_FILE, 'w', encoding='utf-8') as f:
        f.write(content)

    print("\n--- SYNC REPORT ---")
    print(f"Hard Sub (HS) added: {hs_count}")
    print(f"Soft Sub (SS) added: {ss_count}")
    print(f"Dubbed added: {dub_count}")
    print(f"Unparsed files: {len(unparsed)}")
    for title in unparsed[:10]:
        print(f"  - {title}")
    if len(unparsed) > 10:
        print(f"  ... and {len(unparsed)-10} more")

if __name__ == "__main__":
    bulk_sync()
