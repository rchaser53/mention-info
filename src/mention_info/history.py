"""サプライチェーン通知の投稿済み記事を永続化する。"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urldefrag


def history_path() -> Path:
    configured = os.environ.get("MENTION_INFO_HISTORY_PATH", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    state_home = os.environ.get("XDG_STATE_HOME", "").strip()
    root = Path(state_home).expanduser() if state_home else Path.home() / ".local" / "state"
    return root / "mention-info" / "posted-articles.json"


def article_key(url: str) -> str:
    # ページ内の見出しが変わっても同じ記事。クエリは別記事を識別し得るので保持する。
    return urldefrag(url)[0]


def load_history(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"schema_version": 1, "articles": {}}
    try:
        history = json.loads(text)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("投稿履歴JSONが壊れています。履歴を確認してください") from exc
    if not isinstance(history, dict) or history.get("schema_version") != 1:
        raise ValueError("投稿履歴JSONのschema_versionが不正です")
    articles = history.get("articles")
    if not isinstance(articles, dict) or any(
        not isinstance(key, str) or not isinstance(item, dict)
        or not all(isinstance(item.get(field), str) and item[field] for field in (
            "url", "title", "severity", "posted_at"
        ))
        or article_key(item["url"]) != key
        for key, item in articles.items()
    ):
        raise ValueError("投稿履歴JSONのarticlesが不正です")
    return history


def save_history(path: Path, history: dict[str, Any]) -> None:
    """同じディレクトリの一時ファイルを置換し、不完全なJSONを残さない。"""
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(history, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextmanager
def locked_history(path: Path) -> Iterator[dict[str, Any]]:
    # ロックファイルは削除しない。別inodeに分かれると相互排他が壊れる。
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + ".lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield load_history(path)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
