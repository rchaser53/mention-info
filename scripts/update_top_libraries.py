"""手動実行専用: 8系統の上位100スナップショットを一括更新する。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mention_info.popularity import ECOSYSTEMS, METRIC, validate_catalog


def source_url(registry: str) -> str:
    return f"https://packages.ecosyste.ms/api/v1/registries/{registry}/packages?" + urlencode({
        "sort": METRIC, "order": "desc", "per_page": 100,
    })


def fetch_json(url: str):
    request = urllib.request.Request(url, headers={
        "User-Agent": "mention-info-catalog/0.1 (+https://github.com/rchaser53/mention-info)",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def build_catalog(fetch=fetch_json, *, snapshot_at: str | None = None):
    catalog = {
        "schema_version": 1,
        "snapshot_at": snapshot_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "metric": METRIC,
        "metric_label": "公開依存リポジトリ数",
        "scope": "ecosyste.msの収集範囲における採用数。利用率の百分率・全世界の利用数・直近ダウンロード数ではない。snapshot_atは取得日時で、提供元の集計基準日時ではない。",
        "source": "ecosyste.ms Packages",
        "source_url": "https://packages.ecosyste.ms/",
        "license": "CC-BY-SA-4.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
        "attribution_url": "https://github.com/ecosyste-ms/packages#license",
        "tie_policy": "同数は取得時のAPI掲載順で順位を固定する。",
        "ecosystems": {},
    }
    for ecosystem, (language, registry) in ECOSYSTEMS.items():
        url = source_url(registry)
        rows = fetch(url)
        if not isinstance(rows, list) or len(rows) != 100 or any(not isinstance(row, dict) for row in rows):
            raise ValueError(f"{ecosystem}のAPI応答が100件の配列ではありません")
        catalog["ecosystems"][ecosystem] = {
            "language": language, "registry": registry, "source_url": url,
            "packages": [{"rank": rank, "name": row.get("name"), "value": row.get(METRIC)}
                         for rank, row in enumerate(rows, 1)],
        }
    return validate_catalog(catalog)


def write_catalog(path: Path, catalog):
    # 一部の取得失敗・途中終了で、運用中の一覧を壊さない。
    validate_catalog(catalog)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=path.name + ".", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "src/mention_info/data/top_libraries.json")
    args = parser.parse_args()
    try:
        catalog = build_catalog()
        write_catalog(args.output, catalog)
    except (ValueError, OSError, urllib.error.URLError) as exc:
        print(f"一覧更新に失敗しました。既存ファイルは置換していません: {exc}", file=sys.stderr)
        return 2
    print(f"8系統×100件を保存しました: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
