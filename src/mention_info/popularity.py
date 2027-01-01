"""手動更新する言語別上位100一覧を、ネットワークを使わず照合する。"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from functools import lru_cache
from importlib.resources import files
from typing import Any

CATALOG_NAME = "data/top_libraries.json"
METRIC = "dependent_repos_count"
ECOSYSTEMS = {
    "npm": ("JavaScript/TypeScript", "npmjs.org"),
    "PyPI": ("Python", "pypi.org"),
    "Maven": ("Java", "repo1.maven.org"),
    "NuGet": ("C#", "nuget.org"),
    "Go": ("Go", "proxy.golang.org"),
    "crates.io": ("Rust", "crates.io"),
    "Packagist": ("PHP", "packagist.org"),
    "RubyGems": ("Ruby", "rubygems.org"),
}
ALIASES = {key.lower(): key for key in ECOSYSTEMS}
ALIASES.update({"cargo": "crates.io", "composer": "Packagist"})


def canonical_ecosystem(value: str) -> str:
    return ALIASES.get(value.strip().lower(), value.strip())


def package_key(ecosystem: str, name: str) -> str:
    """レジストリの同一性規則だけを適用し、近似名・部分一致は使わない。"""
    if ecosystem == "PyPI":
        return re.sub(r"[-_.]+", "-", name).lower()
    if ecosystem == "NuGet":
        return name.lower()
    if ecosystem == "crates.io":
        return name.lower().replace("_", "-")
    if ecosystem == "Packagist":
        return name.lower()
    return name


def validate_catalog(catalog: Any) -> dict[str, Any]:
    """更新データが不完全なら誤った圏外判定に使わず失敗させる。"""
    if not isinstance(catalog, dict) or type(catalog.get("schema_version")) is not int or catalog["schema_version"] != 1:
        raise ValueError("上位100一覧のschema_versionが不正です")
    if catalog.get("metric") != METRIC:
        raise ValueError("上位100一覧の指標はdependent_repos_countにしてください")
    snapshot = catalog.get("snapshot_at")
    try:
        parsed = datetime.fromisoformat(snapshot.replace("Z", "+00:00"))
        if parsed.utcoffset() is None:
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        raise ValueError("上位100一覧のsnapshot_atにはタイムゾーン付き取得日時が必要です") from None
    rankings = catalog.get("ecosystems")
    if not isinstance(rankings, dict) or set(rankings) != set(ECOSYSTEMS):
        raise ValueError("上位100一覧には対象8系統をすべて指定してください")
    for ecosystem, (language, registry) in ECOSYSTEMS.items():
        ranking = rankings[ecosystem]
        if not isinstance(ranking, dict) or ranking.get("language") != language or ranking.get("registry") != registry:
            raise ValueError(f"{ecosystem}の言語・レジストリが不正です")
        if not isinstance(ranking.get("source_url"), str) or not ranking["source_url"].startswith("https://"):
            raise ValueError(f"{ecosystem}の出典URLが必要です")
        packages = ranking.get("packages")
        if not isinstance(packages, list) or len(packages) != 100:
            raise ValueError(f"{ecosystem}の上位100一覧は正確に100件必要です")
        seen = set()
        previous = None
        for rank, package in enumerate(packages, 1):
            if not isinstance(package, dict):
                raise ValueError(f"{ecosystem}の順位データが不正です")
            name, value = package.get("name"), package.get("value")
            if not isinstance(name, str) or not name.strip() or name != name.strip():
                raise ValueError(f"{ecosystem}のパッケージ名が不正です")
            key = package_key(ecosystem, name)
            if key in seen or type(package.get("rank")) is not int or package["rank"] != rank:
                raise ValueError(f"{ecosystem}に重複名または順位の欠番があります")
            if type(value) is not int or value <= 0 or (previous is not None and value > previous):
                raise ValueError(f"{ecosystem}の依存リポジトリ数は正の整数の降順にしてください")
            seen.add(key)
            previous = value
    return catalog


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    try:
        data = files("mention_info").joinpath(CATALOG_NAME).read_text(encoding="utf-8")
        return validate_catalog(json.loads(data))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("上位100一覧を読み込めません。インストールとデータを確認してください") from exc


def assess_packages(packages: Any, *, catalog: dict[str, Any] | None = None) -> tuple[list[dict[str, str]], dict[str, Any]]:
    if not isinstance(packages, list):
        raise ValueError("packagesはecosystemとnameを持つオブジェクトの配列にしてください")
    normalized = []
    seen = set()
    for package in packages:
        if not isinstance(package, dict):
            raise ValueError("packagesの各項目はオブジェクトにしてください")
        ecosystem, name = package.get("ecosystem"), package.get("name")
        if not isinstance(ecosystem, str) or not ecosystem.strip() or not isinstance(name, str) or not name.strip():
            raise ValueError("packagesの各項目にecosystemとnameが必要です")
        ecosystem, name = canonical_ecosystem(ecosystem), name.strip()
        key = (ecosystem, package_key(ecosystem, name))
        if key not in seen:
            normalized.append({"ecosystem": ecosystem, "name": name})
            seen.add(key)
    if not normalized:
        return [], {"status": "unknown", "reason": "packages_missing", "results": []}
    catalog = catalog if catalog is not None else load_catalog()
    results = []
    for package in normalized:
        ecosystem, name = package["ecosystem"], package["name"]
        ranking = catalog["ecosystems"].get(ecosystem)
        if ranking is None:
            results.append({**package, "status": "unknown", "reason": "unsupported_ecosystem"})
            continue
        key = package_key(ecosystem, name)
        match = next((p for p in ranking["packages"] if package_key(ecosystem, p["name"]) == key), None)
        results.append({
            **package,
            "status": "top100" if match else "outside_top100",
            "rank": match["rank"] if match else None,
            "value": match["value"] if match else None,
            "canonical_name": match["name"] if match else name,
            "language": ranking["language"],
            "metric": catalog["metric"],
            "snapshot_at": catalog["snapshot_at"],
            "source_url": ranking["source_url"],
        })
    statuses = {r["status"] for r in results}
    status = "top100" if "top100" in statuses else ("outside_top100" if statuses == {"outside_top100"} else "unknown")
    return normalized, {"status": status, "results": results}


def format_popularity(assessment: dict[str, Any] | None) -> str:
    if not assessment or not assessment.get("results"):
        return "判定不能（パッケージ情報なし）"
    descriptions = []
    for result in assessment["results"]:
        prefix = f"{result['ecosystem']} / {result['name']}"
        if result["status"] == "unknown":
            descriptions.append(f"{prefix}: 判定不能（対象外のエコシステム）")
            continue
        status = f"上位100内・{result['rank']}位" if result["status"] == "top100" else "一覧外"
        value = f"、依存リポジトリ{result['value']:,}件" if result["value"] is not None else ""
        descriptions.append(
            f"{prefix}: {status}（{result['language']}{value}、一覧取得{result['snapshot_at']}、"
            f"<{result['source_url']}|出典: ecosyste.ms>）"
        )
    return " / ".join(descriptions)


def enrich_main() -> int:
    """全重要度のレポートを付加情報付きJSONにし、通知サービスは呼ばない。"""
    from mention_info.cli import validate_report

    try:
        report = json.load(sys.stdin)
        validated = validate_report(report)
        # 元レポートの追加フィールドを保持し、照合結果だけは必ず再計算する。
        enriched = {**report, "findings": [
            {**original, "packages": item["packages"], "library_popularity": item["library_popularity"]}
            for original, item in zip(report["findings"], validated["findings"])
        ]}
        print(json.dumps(enriched, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2
