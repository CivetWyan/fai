#!/usr/bin/env python3
"""Verify the acquired snapshot, database lineage and JSONL exports offline."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from urllib.parse import quote

if __package__:
    from .sync_wiki import audit, atomic_json, read_json
else:
    from sync_wiki import audit, atomic_json, read_json


def verify(root):
    acquisition = audit(root)
    checks = []

    def check(name, actual, expected):
        checks.append({'name': name, 'passed': actual == expected, 'actual': actual, 'expected': expected})

    check('acquisition_complete', acquisition['complete'], True)
    inventory = read_json(root / 'raw/meta/inventory.json', [])
    expected_revisions = {p['pageid']: p['lastrevid'] for p in inventory}
    db = sqlite3.connect(f"file:{quote(str((root / 'wiki.sqlite').resolve()))}?mode=ro", uri=True)
    check('sqlite_integrity', db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
    counts = {name: db.execute(f'SELECT count(*) FROM {name}').fetchone()[0]
              for name in ['pages', 'entities', 'entity_attributes', 'recipes', 'relations', 'translations', 'media', 'page_tables', 'chunks']}
    check('source_page_count', counts['pages'], len(inventory))
    db_revisions = dict(db.execute('SELECT page_id,revision_id FROM pages'))
    check('source_revision_mismatches', sum(db_revisions.get(k) != v for k, v in expected_revisions.items()), 0)
    check('unexpected_database_pages', len(set(db_revisions) - set(expected_revisions)), 0)
    rendered = db.execute("SELECT count(*) FROM pages WHERE is_target=1 AND is_redirect=0 AND text_source='rendered_html'").fetchone()[0]
    check('rendered_reader_count', rendered, acquisition['reader_pages'])
    check('missing_source_text', db.execute('SELECT count(*) FROM pages WHERE wikitext IS NULL').fetchone()[0], 0)
    check('empty_reader_text', db.execute("SELECT count(*) FROM pages WHERE is_target=1 AND is_redirect=0 AND length(trim(text))=0").fetchone()[0], 0)
    check('invalid_chunks', db.execute('SELECT count(*) FROM chunks WHERE length(text)>2000 OR length(trim(text))=0').fetchone()[0], 0)
    for table in ['entities', 'entity_attributes', 'recipes', 'relations', 'translations']:
        invalid = db.execute(f'''SELECT count(*) FROM {table} AS child LEFT JOIN pages AS p
            ON p.page_id=child.source_page_id
            WHERE p.page_id IS NULL OR child.source_revision_id IS NOT p.revision_id''').fetchone()[0]
        check(table + '_source_lineage_errors', invalid, 0)
    for table in ['chunks', 'page_tables']:
        invalid = db.execute(f'''SELECT count(*) FROM {table} AS child LEFT JOIN pages AS p
            ON p.page_id=child.page_id
            WHERE p.page_id IS NULL OR child.revision_id IS NOT p.revision_id''').fetchone()[0]
        check(table + '_source_lineage_errors', invalid, 0)
    media_inventory = read_json(root / 'raw/meta/media_inventory.json', [])
    db_media = {r[0]: r[1:] for r in db.execute('SELECT name,sha1,size,local_path FROM media')}
    check('media_row_count', counts['media'], len(media_inventory))
    check('media_mapping_errors', sum(db_media.get(m['name']) != (m['sha1'], m['size'], m['local_path']) for m in media_inventory), 0)
    export_expectations = {
        'pages': db.execute('SELECT count(*) FROM pages WHERE is_target=1').fetchone()[0],
        **{name: counts[name] for name in ['entities', 'relations', 'translations', 'chunks']},
    }
    exports = {}
    for name, expected in export_expectations.items():
        path = root / 'exports' / f'{name}.jsonl'
        digest, count, lineage_errors = hashlib.sha256(), 0, 0
        with path.open('rb') as stream:
            for line in stream:
                digest.update(line)
                record = json.loads(line)
                count += 1
                page_id = record.get('source_page_id', record.get('page_id'))
                revision_id = record.get('source_revision_id', record.get('revision_id'))
                if page_id not in expected_revisions or revision_id != expected_revisions[page_id]:
                    lineage_errors += 1
        check(name + '_export_rows', count, expected)
        check(name + '_export_lineage_errors', lineage_errors, 0)
        exports[name] = {'path': str(path.relative_to(root)), 'rows': count, 'bytes': path.stat().st_size, 'sha256': digest.hexdigest()}
    structure_report = read_json(root / 'structure_report.json', {})
    for name in ['missing_source_content', 'target_missing_render', 'render_revision_mismatches', 'stale_source_revisions', 'inventory_missing_page_ids']:
        check('structure_' + name, len(structure_report.get(name, [])), 0)
    db.close()
    report = {'verified_at': datetime.now(timezone.utc).isoformat(), 'passed': all(c['passed'] for c in checks),
              'checks': checks, 'counts': counts, 'exports': exports}
    atomic_json(root / 'validation_report.json', report)
    print(json.dumps({'passed': report['passed'], 'checks': len(checks), 'failed': [c for c in checks if not c['passed']], 'counts': counts}, ensure_ascii=False))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=Path(__file__).resolve().parents[1] / 'data')
    args = parser.parse_args()
    raise SystemExit(0 if verify(args.data_dir)['passed'] else 2)
