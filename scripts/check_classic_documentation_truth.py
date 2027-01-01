"""Check maintained Classic documentation against implementation and hardcut absence."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path


def check_truth(root: Path) -> list[str]:
    issues: list[str] = []
    manifest = json.loads((root / 'docs/reference/documentation/hardcut-20261002.json').read_text())
    for path in manifest['deleted_paths']:
        if (root / path).exists():
            issues.append(f'retired documentation restored: {path}')
    for old, new in manifest['moved_contracts'].items():
        if (root / old).exists() or not (root / new).is_file():
            issues.append(f'contract disposition drift: {old} -> {new}')

    demand = json.loads((root / '.rcc/workload-demands.json').read_text())
    execution = (root / 'docs/current/ci-max-execution.md').read_text()
    rows = dict(re.findall(r'^\| `\.github/workflows/([^`]+)` \| `([^`]+)` \|', execution, re.M))
    if rows != demand['workflow_demands']:
        issues.append('documented workflow demand differs from RCC consumer declaration')
    if set(rows) != {p.name for p in (root / '.github/workflows').glob('*.yml')}:
        issues.append('documented workflows differ from repository workflows')

    package = json.loads((root / 'frontend/control-center/package.json').read_text())
    architecture = (root / 'docs/current/architecture.md').read_text()
    if 'react' in package['dependencies'] and 'React' not in architecture:
        issues.append('React implementation missing from current architecture')
    scope = (root / 'docs/current/SOCIAL.md').read_text(encoding='utf-8')
    diagrams = (root / 'docs/current/system-diagrams.md').read_text(encoding='utf-8')
    for token in ('## U5', '## A6', 'JAP Classic Preview', '14 days', '500 MB', '2 GB',
                  r'C:\Development\Applications\JAP', r'C:\Development\Runtime\JAP',
                  *(f'- P{i}.' for i in range(1, 7))):
        if token not in scope:
            issues.append(f'missing SOCIAL requirement: {token}')
    if 'Acceptance A6' not in architecture or 'JAP Classic Preview' not in diagrams:
        issues.append('missing Preview architecture or launch diagram')
    desktop_version = (root / 'windows/JAP.ControlCenter.Desktop/VERSION').read_text().strip()
    readme = (root / 'README.md').read_text()
    if f'Desktop product version: **{desktop_version}**' not in readme:
        issues.append('README desktop version differs from desktop VERSION')
    maintained = [root / 'README.md', root / '.github/RELEASE_MANAGEMENT.md']
    maintained += list((root / 'docs/current').glob('*.md'))
    maintained += list((root / 'docs/guides').glob('*.md'))
    forbidden = (
        r'Jinja2 is the current',
        r'uses Jinja2 as a server-rendered',
        r'runs on GitHub-hosted `windows-latest`',
        r'No active publisher exists',
        r'JAP has exactly two RCC workload targets',
        r'1\.2\.2 is the current',
        r'temporary full-repository ZIP review, and later MCP-backed state',
    )
    for p in maintained:
        text = p.read_text()
        for pattern in forbidden:
            if re.search(pattern, text, re.I):
                issues.append(f'obsolete current claim: {p.relative_to(root)}: {pattern}')
    return issues


def check_authority(root: Path) -> list[str]:
    """Fail closed on unknown maintained inputs and unreviewed content."""
    register = 'docs/current/authority.json'
    try:
        index = json.loads((root / register).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        return [f'{register}: {error}']
    if not isinstance(index, dict) or index.get('default') != 'reference-only':
        return ['unlisted artifacts must be reference-only']
    files = index.get('files')
    if not isinstance(files, dict):
        return ['invalid authority register']
    required = {
        'AGENTS.md': 'workflow',
        'PROJECT_CHARACTER.md': 'constraint',
        'PROJECT-REENTRY.json': 'constraint',
        'PROJECT-LOCAL-WORKSPACE.json': 'constraint',
        'PROJECT-HYGIENE.json': 'constraint',
        'PROJECT-DRJ.json': 'constraint',
        'docs/current/SOCIAL.md': 'scope',
        'docs/current/REENTRY.md': 'workflow',
        'docs/current/FREEZE-II-CONNECTOR-ACTIVATION-AUTHORITY.md': 'constraint',
        'docs/current/system-diagrams.md': 'explanation',
        'docs/current/architecture.md': 'baseline',
        'docs/current/social-research.md': 'baseline',
        'docs/decisions/adr/039_social_local.md': 'decision',
        'docs/decisions/adr_status_table.md': 'decision',
        'docs/planning/active/roadmap.md': 'plan',
        'docs/guides/development-workflow.md': 'workflow',
        'README.md': 'entry',
        'docs/README.md': 'entry',
    }
    issues = []
    policy = root / 'docs/current/FREEZE-II-CONNECTOR-ACTIVATION-AUTHORITY.md'
    if policy.is_file() and not policy.is_symlink():
        scope = policy.read_text(encoding='utf-8')
        for field, value in {'activation_allowed':'false','production_allowed':'false',
                             'rcc_allowed':'false','local_preview_scope':'classic-social-readonly-v1',
                             'preview_policy_pilot':'offline-fixtures-only','pilot_live_access':'false',
                             'alternative_identity_mode':'isolated-evidence-only'}.items():
            if re.findall(r'^[ \t]*'+field+r'[ \t]*:[ \t]*(.*)$',scope,re.M|re.I) != [value]:
                issues.append('invalid activation boundary: '+field)
    for path, role in required.items():
        if not isinstance(files.get(path), dict) or files[path].get('use') != role:
            issues.append(f'expected {role}: {path}')
    for path in (root / 'docs/current').rglob('*'):
        key = path.relative_to(root).as_posix()
        if path.is_file() and key != register and key not in files:
            issues.append(f'unclassified: {key}')
    for key, row in files.items():
        path = root / key
        if not path.resolve().is_relative_to(root.resolve()) or not path.is_file() or path.is_symlink():
            issues.append(f'missing or unsafe: {key}')
            continue
        role = row.get('use') if isinstance(row, dict) else None
        if key not in required and role not in ('entry', 'constraint', 'baseline', 'historical', 'reference-only'):
            issues.append(f'invalid use: {key}')
            continue
        if not role:
            continue
        digest = hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest()
        if digest != row.get('sha256'):
            issues.append(f'review required: {key} {digest}')
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('.'))
    args = parser.parse_args()
    issues = check_authority(args.root.resolve())
    if not issues:
        issues = check_truth(args.root.resolve())
    print(json.dumps({'status': 'fail' if issues else 'pass', 'issues': issues}, indent=2))
    return 1 if issues else 0


if __name__ == '__main__':
    raise SystemExit(main())
