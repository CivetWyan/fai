#!/usr/bin/env python3
"""Resumable, revision-pinned public Factorio Wiki snapshot. Python stdlib only."""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE = 'https://wiki.factorio.com'
LANGUAGES = set('cs da de en es fr hu it ja ko ms nl pl pt-br pt-pt ru sv tr uk vi zh zh-tw'.split())
READER_NS = {0, 4, 12, 3000, 3004}
USER_AGENT = 'FactorioLocalKnowledge/1.0 (personal offline wiki archive; rate limited; public read-only API)'


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    tmp.replace(path)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def locale(title):
    suffix = title.rsplit('/', 1)[-1].lower()
    return suffix if '/' in title and suffix in LANGUAGES else 'en'


def reader_page(page):
    return page['ns'] in READER_NS and locale(page['title']) in {'en', 'zh', 'zh-tw'} and not page.get('redirect', False)


class Client:
    def __init__(self, root, interval=.35):
        self.root = root
        self.interval = interval
        self.lock = threading.Lock()
        self.next_request = 0
        self.requests = 0

    def throttle(self):
        with self.lock:
            delay = self.next_request - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.next_request = time.monotonic() + self.interval
            self.requests += 1

    def fetch(self, url, json_api=False):
        last_error = None
        for attempt in range(8):
            self.throttle()
            try:
                req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, 'Accept-Encoding': 'gzip'})
                with urllib.request.urlopen(req, timeout=90) as response:
                    raw = response.read()
                    if response.headers.get('Content-Encoding') == 'gzip':
                        raw = gzip.decompress(raw)
                if not json_api:
                    return raw
                data = json.loads(raw)
                if 'error' in data:
                    error = data['error']
                    if error.get('code') not in {'maxlag', 'ratelimited', 'readonly'}:
                        raise ValueError(f'API error: {error}')
                    raise OSError(f'Transient API error: {error}')
                return data
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                last_error = exc
                retry_after = 0
                if isinstance(exc, urllib.error.HTTPError):
                    if exc.code in {400, 401, 404}:
                        raise
                    try:
                        retry_after = float(exc.headers.get('Retry-After', 0))
                    except ValueError:
                        pass
                delay = max(retry_after, min(60, 2 ** (attempt + 1)))
                print(f'RETRY {attempt+1}/8 {str(exc)[:180]} wait={delay}s', flush=True)
                time.sleep(delay)
        raise RuntimeError(f'Failed after retries: {url}: {last_error}')

    def api(self, **params):
        params = {'format': 'json', 'formatversion': 2, 'maxlag': 5, **params}
        return self.fetch(BASE + '/api.php?' + urllib.parse.urlencode(params), json_api=True)


def inventory(client, refresh=False):
    meta = client.root / 'raw/meta'
    if refresh or not (meta / 'siteinfo.json').exists():
        info = client.api(action='query', meta='siteinfo', siprop='general|namespaces|statistics|rightsinfo')
        info['_fetched_at'] = now()
        atomic_json(meta / 'siteinfo.json', info)
    info = read_json(meta / 'siteinfo.json')
    if not (meta / 'robots.txt').exists():
        (meta / 'robots.txt').write_bytes(client.fetch(BASE + '/robots.txt'))
    pages = []
    namespaces = info['query']['namespaces']
    if isinstance(namespaces, dict):
        namespaces = namespaces.values()
    for namespace in namespaces:
        ns = namespace['id']
        if ns < 0:
            continue
        cache = meta / f'namespaces/{ns}.json'
        cached = read_json(cache)
        if not refresh and cached and cached.get('complete'):
            rows = cached['pages']
        else:
            # Every namespace is checkpointed only after exhausting the API continuation.
            rows, continuation = [], {}
            while True:
                response = client.api(action='query', generator='allpages', gapnamespace=ns,
                                      gaplimit=500, prop='info', **continuation)
                rows.extend(response.get('query', {}).get('pages', []))
                continuation = response.get('continue')
                if not continuation:
                    break
            atomic_json(cache, {'complete': True, 'fetched_at': now(), 'namespace': ns, 'pages': rows})
        pages.extend(rows)
        print(f'INVENTORY ns={ns} count={len(rows)} total={len(pages)}', flush=True)
    # Page ID dedup handles moves concurrent with namespace enumeration.
    pages = list({p['pageid']: p for p in pages}.values())
    atomic_json(meta / 'inventory.json', pages)
    atomic_json(meta / 'inventory_summary.json', {'completed_at': now(), 'pages': len(pages),
                'reader_pages': sum(map(reader_page, pages)), 'languages': ['en', 'zh', 'zh-tw'],
                'all_public_namespaces': True, 'revision_scope': 'one current revision per page at enumeration time'})
    return pages


def source_good(root, page):
    cached = read_json(root / 'raw/pages' / f"{page['pageid']}.json")
    if not cached:
        return False
    revisions = cached.get('revisions', [])
    if not revisions or revisions[0].get('revid') != page.get('lastrevid'):
        return False
    revision = revisions[0]
    slots = revision.get('slots', {})
    main = slots.get('main', {})
    if not isinstance(main.get('content'), str):
        return False
    sha1 = main.get('sha1') or (revision.get('sha1') if len(slots) == 1 else None)
    return not sha1 or hashlib.sha1(main['content'].encode('utf-8')).hexdigest() == sha1


def run_jobs(name, jobs, worker, workers, total=None):
    failures = []
    total = total if total is not None else len(jobs)
    print(f'{name} pending={total} workers={workers}', flush=True)
    completed = 0
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(worker, job): job for job in jobs}
        for future in cf.as_completed(futures):
            job = futures[future]
            try:
                future.result()
            except Exception as exc:
                failures.append({'job': job, 'error': str(exc), 'at': now()})
                print(f'{name} ERROR {str(job)[:120]}: {str(exc)[:240]}', flush=True)
            completed += 1
            if completed % 20 == 0 or completed == total:
                print(f'{name} completed={completed}/{total} errors={len(failures)} at={now()}', flush=True)
    return failures


def sources(client, pages, workers):
    pending = [p for p in pages if not source_good(client.root, p)]
    batches = [pending[i:i+50] for i in range(0, len(pending), 50)]

    def download(batch):
        received, continuation = {}, {}
        while True:
            response = client.api(action='query', revids='|'.join(str(p['lastrevid']) for p in batch),
                                  prop='revisions', rvprop='ids|timestamp|user|comment|sha1|content|contentmodel',
                                  rvslots='*', **continuation)
            for page in response.get('query', {}).get('pages', []):
                if page.get('revisions'):
                    received[page['pageid']] = page
            continuation = response.get('continue')
            if not continuation:
                break
        missing = []
        for original in batch:
            page = received.get(original['pageid'])
            revision = (page.get('revisions') or [{}])[0] if page else {}
            if revision.get('revid') != original['lastrevid'] or 'content' not in revision.get('slots', {}).get('main', {}):
                missing.append(original)
                continue
            result = {**original, **page, '_fetched_at': now(), '_source_url': BASE + '/?curid=' + str(page['pageid'])}
            atomic_json(client.root / 'raw/pages' / f"{page['pageid']}.json", result)
        if missing:
            if len(batch) > 1:
                # Oversized API results may omit revision contents; retry smaller batches.
                midpoint = max(1, len(missing) // 2)
                download(missing[:midpoint])
                if missing[midpoint:]:
                    download(missing[midpoint:])
            else:
                raise ValueError('Missing revision contents: ' + repr([p['title'] for p in missing]))

    errors = run_jobs('SOURCES', batches, download, workers)
    atomic_json(client.root / 'raw/meta/source_errors.json', errors)


def render_good(root, page):
    cached = read_json(root / 'raw/rendered' / f"{page['pageid']}.json")
    return bool(cached and cached.get('parse', {}).get('revid') == page.get('lastrevid') and
                isinstance(cached.get('parse', {}).get('text'), str))


def renders(client, pages, workers, refresh=False):
    # HTML is derived from the atomic JSON cache and can be repaired without HTTP.
    for page in pages:
        if reader_page(page) and render_good(client.root, page):
            path = client.root / 'html' / f"{page['pageid']}.html"
            cached = read_json(client.root / 'raw/rendered' / f"{page['pageid']}.json")
            if not path.exists() or path.read_text(encoding='utf-8', errors='replace') != cached['parse']['text']:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(cached['parse']['text'], encoding='utf-8')
    pending = [p for p in pages if reader_page(p) and (refresh or not render_good(client.root, p))]

    def download(page):
        response = client.api(action='parse', oldid=page['lastrevid'],
                              prop='text|categories|links|templates|images|sections|displaytitle|properties|parsewarnings',
                              disablelimitreport=1)
        response['_fetched_at'] = now()
        response['_request'] = {'oldid': page['lastrevid']}
        if response.get('parse', {}).get('revid') != page['lastrevid']:
            raise ValueError('Rendered revision mismatch')
        atomic_json(client.root / 'raw/rendered' / f"{page['pageid']}.json", response)
        html = response['parse']['text']
        path = client.root / 'html' / f"{page['pageid']}.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding='utf-8')

    errors = run_jobs('RENDER', pending, download, workers)
    atomic_json(client.root / 'raw/meta/render_errors.json', errors)


def media_inventory(client, refresh=False):
    cache = client.root / 'raw/meta/media_inventory.json'
    if cache.exists() and not refresh:
        return read_json(cache)
    rows, continuation = [], {}
    while True:
        response = client.api(action='query', list='allimages', ailimit=500,
                              aiprop='timestamp|url|size|sha1|mime|mediatype|user|comment|extmetadata', **continuation)
        rows.extend(response.get('query', {}).get('allimages', []))
        continuation = response.get('continue')
        if not continuation:
            break
    for row in rows:
        ext = Path(urllib.parse.unquote(urllib.parse.urlparse(row['url']).path)).suffix.lower()
        ext = ext if re.fullmatch(r'\.[a-z0-9]{1,10}', ext) else '.bin'
        row['local_path'] = f"media/{row['sha1'][:2]}/{row['sha1']}{ext}"
    atomic_json(cache, rows)
    print(f"MEDIA INVENTORY count={len(rows)} bytes={sum(r['size'] for r in rows)}", flush=True)
    return rows


def file_good(path, item, full=False):
    if not path.exists() or path.stat().st_size != item['size']:
        return False
    if full:
        return hashlib.sha1(path.read_bytes()).hexdigest() == item['sha1']
    return True


def media(client, items, workers):
    unique = {r['local_path']: r for r in items}
    pending = [r for r in unique.values() if not file_good(client.root / r['local_path'], r, full=True)]

    def download(item):
        url = item['url']
        if urllib.parse.urlparse(url).hostname != 'wiki.factorio.com':
            raise ValueError('Unexpected media host: ' + url)
        raw = client.fetch(url)
        if len(raw) != item['size'] or hashlib.sha1(raw).hexdigest() != item['sha1']:
            raise ValueError('Media size or SHA-1 mismatch: ' + item['name'])
        path = client.root / item['local_path']
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + '.part')
        tmp.write_bytes(raw)
        tmp.replace(path)

    errors = run_jobs('MEDIA', pending, download, workers)
    atomic_json(client.root / 'raw/meta/media_errors.json', errors)


def audit(root):
    pages = read_json(root / 'raw/meta/inventory.json', [])
    items = read_json(root / 'raw/meta/media_inventory.json', [])
    selected = [p for p in pages if reader_page(p)]
    missing_sources = [p['pageid'] for p in pages if not source_good(root, p)]
    missing_renders = [p['pageid'] for p in selected if not render_good(root, p)]
    bad_media = [r['name'] for r in items if not file_good(root / r['local_path'], r, full=True)]
    stage_errors = {stage: len(read_json(root / f'raw/meta/{stage}_errors.json', []))
                    for stage in ['source', 'render', 'media']}
    namespaces, languages = {}, {}
    for p in pages:
        namespaces[str(p['ns'])] = namespaces.get(str(p['ns']), 0) + 1
        languages[locale(p['title'])] = languages.get(locale(p['title']), 0) + 1
    report = {'audited_at': now(), 'source': BASE, 'total_pages': len(pages),
              'reader_pages': len(selected), 'reader_languages': {lang: sum(locale(p['title']) == lang for p in selected) for lang in ['en','zh','zh-tw']},
              'media_files': len(items), 'media_bytes': sum(r['size'] for r in items),
              'missing_sources': missing_sources, 'missing_renders': missing_renders,
              'missing_or_corrupt_media': bad_media, 'pages_by_namespace': namespaces,
              'stage_errors': stage_errors,
              'pages_by_language': languages,
              'complete': bool(pages and items) and not (missing_sources or missing_renders or bad_media or any(stage_errors.values())),
              'scope': {'raw': 'all enumerated public namespaces and languages, current revision per page',
                        'rendered': 'nonredirect English, Simplified Chinese and Traditional Chinese pages in namespaces 0,4,12,3000,3004',
                        'media': 'all currently published original uploads; SHA-1 and size verified',
                        'excluded': ['deleted or private content', 'full revision histories', 'old file versions', 'external linked sites'],
                        'consistency': 'revision IDs pinned per namespace enumeration; rendered templates reflect render-time versions, not an atomic server dump'}}
    atomic_json(root / 'manifest.json', report)
    print(json.dumps({k:v for k,v in report.items() if k not in {'pages_by_namespace','pages_by_language','scope'}}, ensure_ascii=False), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['all', 'inventory', 'sources', 'render', 'media', 'audit'])
    parser.add_argument('--data-dir', type=Path, default=Path(__file__).resolve().parents[1] / 'data')
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--interval', type=float, default=.35, help='Global minimum seconds between requests')
    parser.add_argument('--refresh-inventory', action='store_true')
    parser.add_argument('--refresh-rendered', action='store_true', help='Re-render unchanged articles to refresh shared templates')
    args = parser.parse_args()
    if args.workers < 1 or args.workers > 6 or args.interval < .2:
        parser.error('workers must be 1..6; interval must be >=0.2 seconds')
    root = args.data_dir
    (root / 'raw/meta').mkdir(parents=True, exist_ok=True)
    client = Client(root, args.interval)
    if args.stage in {'all','inventory'}:
        pages = inventory(client, args.refresh_inventory)
    else:
        pages = read_json(root / 'raw/meta/inventory.json')
        if pages is None:
            parser.error('Run inventory first')
    if args.stage in {'all','sources'}:
        sources(client, pages, args.workers)
    if args.stage in {'all','render'}:
        renders(client, pages, args.workers, refresh=args.refresh_rendered or args.refresh_inventory)
    if args.stage in {'all','media'}:
        items = media_inventory(client, args.refresh_inventory)
        media(client, items, args.workers)
    if args.stage in {'all','audit'}:
        report = audit(root)
        if not report['complete']:
            raise SystemExit(2)


if __name__ == '__main__':
    main()
