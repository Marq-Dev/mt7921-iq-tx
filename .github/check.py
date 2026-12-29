#!/usr/bin/env python3
"""Do the links in the docs lead somewhere, and is there anything in the repository that should not be? Looks at files only, not at the network."""
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
HOME = re.compile(r'https://github\.com/Marq-Dev/mt7921-iq-tx/(?:blob|tree)/main/')
PICTURES = ('.png', '.svg', '.woff2')                   # and the site's fonts
MOST = 400_000                                       # bytes


def anchors(text):
    """The names that GitHub gives to the headings."""
    seen, out = {}, set()
    for title in re.findall(r'^#{1,6} (.+?)\s*$', re.sub(r'^```.*?^```', '', text, flags=re.M | re.S), re.M):
        title = re.sub(r'\[([^]]*)\]\([^)]*\)', r'\1', title).replace('`', '')
        name = re.sub(r'[^\w\- ]', '', title.lower()).replace(' ', '-')
        out.add(f'{name}-{seen[name]}' if name in seen else name)
        seen[name] = seen.get(name, 0) + 1
    return out


def links(text):
    text = re.sub(r'^```.*?^```', '', text, flags=re.M | re.S)
    yield from re.findall(r'\]\(([^)\s]+)\)', text)
    yield from re.findall(r'(?:src|srcset|href)="([^"]+)"', text)


def main():
    names = [ROOT / n for n in subprocess.run(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], cwd=ROOT,
                                              capture_output=True, text=True, check=True).stdout.split('\0') if n]
    names, wrong = [n for n in names if n.exists()], []
    known = set(names) | {p for n in names for p in n.parents}
    pages = {n: n.read_text(encoding='utf-8') for n in names if n.suffix in ('.md', '.html')}
    used = set()
    for page, text in pages.items():
        for link in links(text):
            here = ROOT if HOME.match(link) else page.parent
            link = HOME.sub('', link)
            if re.match(r'[a-z]+:', link):
                continue
            path, _, anchor = link.partition('#')
            target = (here / path).resolve() if path else page
            used.add(target)
            if target not in known:
                wrong.append(f'{page.relative_to(ROOT)}: {link} does not exist')
            elif anchor and target in pages and anchor not in anchors(pages[target]):
                wrong.append(f'{page.relative_to(ROOT)}: {link} has no such heading')
    for n in names:
        data, name = n.read_bytes(), n.relative_to(ROOT)
        if n.suffix in PICTURES:
            if n.parts[-2] == 'images' and n not in used and 'docs' in n.parts:
                wrong.append(f'{name}: no page shows this picture')
        elif b'\0' in data:
            wrong.append(f'{name}: a binary file. See FIRMWARE-POLICY.md')
        if len(data) > MOST:
            wrong.append(f'{name}: {len(data)} bytes, larger than anything here should be')
    print(*wrong, f'{len(pages)} pages, {len(names)} files, {len(wrong)} problems', sep='\n')
    return bool(wrong)


if __name__ == '__main__':
    sys.exit(main())
