# -*- coding: utf-8 -*-
"""自制榜单的 SQLite 推荐存储、快照发布与 CMS 协议输出。"""
import contextlib
import datetime as dt
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading

import common

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("TVSOURCE_DATA_DIR", os.path.join(ROOT, "data"))
DEFAULT_DB = os.path.join(DATA_DIR, "rank.db")
DEFAULT_STATE = os.path.join(DATA_DIR, "rank-state.json")
DEFAULT_OUTPUT = os.environ.get(
    "TVSOURCE_RANK_OUTPUT", os.path.join(ROOT, "output", "rank.json")
)

CATEGORIES = [
    ("rank_tv", "剧集"),
    ("rank_movie", "电影"),
    ("rank_total", "热门"),
    ("rank_variety", "综艺"),
    ("rank_cn_anime", "国漫"),
    ("rank_anime", "动漫"),
    ("rank_short", "短剧"),
    ("rank_personal", "个人推荐"),
]
CATEGORY_IDS = [item[0] for item in CATEGORIES]
DEFAULT_CATEGORY = CATEGORY_IDS[0]
CATEGORY_NAMES = dict(CATEGORIES)
AUTOMATIC_IDS = CATEGORY_IDS[:-1]
PAGE_SIZE = 30


def now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def clean_text(value, limit):
    text = str(value or "").replace("\x00", "").strip()
    text = re.sub(r"[\x01-\x08\x0b\x0c\x0e-\x1f]", "", text)
    return text[:limit]


def title_key(title):
    normalized = clean_text(title, 160).casefold()
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", normalized, flags=re.UNICODE)


def normalize_poster(value):
    poster = clean_text(value, 1000)
    if not poster:
        return ""
    if poster.startswith("/") and not poster.startswith("//"):
        return poster
    parts = common.urllib.parse.urlsplit(poster)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("海报必须是 http(s) 地址或本站相对路径")
    return poster


def is_douban_poster_url(url):
    parts = common.urllib.parse.urlsplit(str(url or ""))
    hostname = (parts.hostname or "").lower()
    return (
        parts.scheme == "https"
        and (hostname == "doubanio.com" or hostname.endswith(".doubanio.com"))
    )


def poster_for_client(url):
    poster = clean_text(url, 1000)
    if not is_douban_poster_url(poster):
        return poster
    base = os.environ.get("TVSOURCE_BASE_URL", "").strip().rstrip("/")
    if base.endswith("/tv"):
        base = base[:-3]
    if not base:
        return poster
    return base + "/rank/poster?url=" + common.urllib.parse.quote(poster, safe="")


def hash_password(password, iterations=260000):
    if len(password) < 10:
        raise ValueError("后台密码至少需要 10 位")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    import base64

    return "pbkdf2_sha256${}${}${}".format(
        iterations,
        base64.urlsafe_b64encode(salt).decode().rstrip("="),
        base64.urlsafe_b64encode(digest).decode().rstrip("="),
    )


def verify_password(password, encoded):
    import base64

    try:
        algorithm, iterations, salt_text, digest_text = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations)
        salt = base64.urlsafe_b64decode(salt_text + "=" * (-len(salt_text) % 4))
        expected = base64.urlsafe_b64decode(digest_text + "=" * (-len(digest_text) % 4))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def validate_recommendation(data, partial=False):
    values = {}
    if not partial or "title" in data:
        title = clean_text(data.get("title"), 120)
        if not title:
            raise ValueError("片名不能为空")
        values["title"] = title
        values["title_key"] = title_key(title)
    for field, limit in (
        ("year", 16),
        ("remarks", 100),
        ("description", 3000),
        ("source", 40),
        ("source_ref", 240),
    ):
        if not partial or field in data:
            values[field] = clean_text(data.get(field), limit)
    if not partial or "poster" in data:
        values["poster"] = normalize_poster(data.get("poster"))
    if not partial or "enabled" in data:
        values["enabled"] = 1 if data.get("enabled", True) else 0
    if "source_snapshot" in data:
        snapshot = data.get("source_snapshot")
        if not isinstance(snapshot, dict):
            raise ValueError("来源快照格式不正确")
        values["source_snapshot"] = json.dumps(snapshot, ensure_ascii=False)[:20000]
    return values


class RankStore:
    def __init__(self, db_path=DEFAULT_DB, state_path=DEFAULT_STATE, output_path=DEFAULT_OUTPUT):
        self.db_path = os.path.abspath(db_path)
        self.state_path = os.path.abspath(state_path)
        self.output_path = os.path.abspath(output_path)
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
        os.makedirs(os.path.dirname(self.output_path), exist_ok=True)
        self._local = threading.local()
        self.init_schema()

    def connect(self):
        connection = sqlite3.connect(self.db_path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=15000")
        return connection

    def init_schema(self):
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS recommendations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    title_key TEXT NOT NULL,
                    year TEXT NOT NULL DEFAULT '',
                    poster TEXT NOT NULL DEFAULT '',
                    remarks TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'manual',
                    source_ref TEXT NOT NULL DEFAULT '',
                    source_snapshot TEXT NOT NULL DEFAULT '{}',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
                    deleted_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_recommendations_enabled_order
                    ON recommendations(enabled, sort_order, id);
                CREATE INDEX IF NOT EXISTS idx_recommendations_title_key
                    ON recommendations(title_key);
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL DEFAULT '',
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    ip_hash TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

    @contextlib.contextmanager
    def publication_lock(self):
        lock_path = self.db_path + ".publish.lock"
        with open(lock_path, "a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def load_state(self):
        try:
            with open(self.state_path, encoding="utf-8") as handle:
                state = json.load(handle)
            if isinstance(state.get("categories"), dict):
                return state
        except (FileNotFoundError, ValueError, OSError):
            pass
        return {"categories": {}}

    def save_state(self, state):
        common.atomic_write(self.state_path, json.dumps(state, ensure_ascii=False, indent=2))

    def merge_automatic(self, results):
        with self.publication_lock():
            state = self.load_state()
            categories = state.setdefault("categories", {})
            fetched_at = now_iso()
            for category, result in results.items():
                if category not in AUTOMATIC_IDS:
                    continue
                previous = categories.get(category) or {}
                current = dict(previous)
                current["fetched_at"] = fetched_at
                if result.get("items"):
                    current.update(
                        {
                            "source": result.get("source") or previous.get("source") or "unknown",
                            "items": result["items"],
                            "last_success_at": fetched_at,
                            "last_error": "",
                            "last_warning": clean_text(result.get("warning"), 500),
                            "consecutive_failures": 0,
                        }
                    )
                else:
                    current["source"] = result.get("source") or previous.get("source") or "unknown"
                    current["last_error"] = clean_text(result.get("error"), 500) or "未获取到有效条目"
                    current["last_warning"] = ""
                    current["consecutive_failures"] = int(previous.get("consecutive_failures", 0)) + 1
                    current["items"] = previous.get("items") or []
                categories[category] = current
            state["updated_at"] = fetched_at
            self.save_state(state)
            self._publish_locked(state)

    def _recommendation_rows(self, enabled_only=False):
        query = "SELECT * FROM recommendations WHERE deleted_at IS NULL"
        params = []
        if enabled_only:
            query += " AND enabled=1"
        query += " ORDER BY sort_order ASC, id ASC"
        with self.connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _to_vod(item, category):
        remarks = clean_text(item.get("remarks"), 100)
        if category != CATEGORY_IDS[-1] and item.get("rank"):
            rank_text = "No.{}".format(int(item["rank"]))
            remarks = rank_text + (" · " + remarks if remarks else "")
        return {
            "vod_id": str(item.get("id") or item.get("source_ref") or item.get("title_key")),
            "vod_name": clean_text(item.get("title"), 120),
            "vod_pic": item.get("poster") or "",
            "vod_remarks": remarks,
            "vod_year": item.get("year") or "",
            "vod_content": item.get("description") or "",
            "type_id": category,
        }

    def _publish_locked(self, state=None):
        state = state or self.load_state()
        generated_at = now_iso()
        output_categories = {}
        statuses = {}
        for category, _ in CATEGORIES:
            if category == "rank_personal":
                items = self._recommendation_rows(enabled_only=True)
                source = "manual"
                last_success_at = generated_at
                failures = 0
            else:
                record = state.get("categories", {}).get(category) or {}
                items = record.get("items") or []
                source = record.get("source") or "unknown"
                last_success_at = record.get("last_success_at")
                failures = int(record.get("consecutive_failures", 0))
            output_categories[category] = [self._to_vod(item, category) for item in items]
            statuses[category] = {
                "source": source,
                "item_count": len(output_categories[category]),
                "last_success_at": last_success_at,
                "consecutive_failures": failures,
            }
        payload = {
            "version": 1,
            "generated_at": generated_at,
            "class": [{"type_id": key, "type_name": name} for key, name in CATEGORIES],
            "categories": output_categories,
            "status": statuses,
        }
        common.atomic_write(self.output_path, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        os.chmod(self.output_path, 0o644)
        return payload

    def publish(self):
        with self.publication_lock():
            return self._publish_locked()

    def snapshot(self):
        try:
            with open(self.output_path, encoding="utf-8") as handle:
                payload = json.load(handle)
            if isinstance(payload.get("categories"), dict):
                return payload
        except (FileNotFoundError, ValueError, OSError):
            pass
        return self.publish()

    def cms_payload(self, category=None, page=1, ac="detail"):
        snapshot = self.snapshot()
        if category not in CATEGORY_IDS:
            category = DEFAULT_CATEGORY
        items = snapshot.get("categories", {}).get(category) or []
        total = len(items)
        page = max(1, int(page or 1))
        pagecount = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(page, pagecount)
        start = (page - 1) * PAGE_SIZE
        page_items = []
        for item in items[start:start + PAGE_SIZE]:
            client_item = dict(item)
            client_item["vod_pic"] = poster_for_client(client_item.get("vod_pic"))
            page_items.append(client_item)
        return {
            "code": 1,
            "msg": "ok",
            "page": page,
            "pagecount": pagecount,
            "limit": PAGE_SIZE,
            "total": total,
            "class": snapshot.get("class") or [
                {"type_id": key, "type_name": name} for key, name in CATEGORIES
            ],
            "list": page_items,
        }

    def health(self):
        snapshot = self.snapshot()
        statuses = snapshot.get("status") or {}
        now = dt.datetime.now().astimezone()
        result = {}
        overall = "ok"
        for category, name in CATEGORIES:
            record = dict(statuses.get(category) or {})
            last_success = record.get("last_success_at")
            freshness = "missing"
            if last_success:
                try:
                    age = (now - dt.datetime.fromisoformat(last_success)).total_seconds()
                    freshness = "ok" if age <= 12 * 3600 else "stale"
                except ValueError:
                    freshness = "unknown"
            if record.get("consecutive_failures"):
                freshness = "degraded" if freshness == "ok" else freshness
            if freshness in ("stale", "missing"):
                overall = "degraded" if overall == "ok" else overall
            result[category] = {"name": name, "freshness": freshness, **record}
        return {"ok": True, "status": overall, "generated_at": snapshot.get("generated_at"), "categories": result}

    def recommendations(self, keyword="", enabled="all", page=1, page_size=100):
        rows = self._recommendation_rows()
        keyword = clean_text(keyword, 100).casefold()
        if keyword:
            rows = [row for row in rows if keyword in row["title"].casefold()]
        if enabled in ("0", "1", 0, 1):
            wanted = int(enabled)
            rows = [row for row in rows if int(row["enabled"]) == wanted]
        total = len(rows)
        page = max(1, int(page or 1))
        page_size = min(200, max(1, int(page_size or 100)))
        start = (page - 1) * page_size
        return {"total": total, "page": page, "pagecount": max(1, (total + page_size - 1) // page_size), "list": rows[start:start + page_size]}

    def get_recommendation(self, recommendation_id):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM recommendations WHERE id=? AND deleted_at IS NULL",
                (recommendation_id,),
            ).fetchone()
        if not row:
            raise KeyError("推荐条目不存在")
        result = dict(row)
        result["source_snapshot"] = json.loads(result.get("source_snapshot") or "{}")
        return result

    def add_recommendation(self, data, ip_hash=""):
        values = validate_recommendation(data)
        timestamp = now_iso()
        with self.publication_lock():
            with self.connect() as connection:
                next_order = connection.execute(
                    "SELECT COALESCE(MAX(sort_order), 0) + 10 FROM recommendations WHERE deleted_at IS NULL"
                ).fetchone()[0]
                if data.get("top"):
                    connection.execute(
                        "UPDATE recommendations SET sort_order=sort_order+10 WHERE deleted_at IS NULL"
                    )
                    next_order = 10
                columns = list(values) + ["sort_order", "created_at", "updated_at"]
                placeholders = ",".join("?" for _ in columns)
                cursor = connection.execute(
                    "INSERT INTO recommendations ({}) VALUES ({})".format(",".join(columns), placeholders),
                    [values[column] for column in values] + [next_order, timestamp, timestamp],
                )
                recommendation_id = cursor.lastrowid
                self._audit(connection, "create", "recommendation", recommendation_id, values, ip_hash)
            self._publish_locked()
        return self.get_recommendation(recommendation_id)

    def update_recommendation(self, recommendation_id, data, ip_hash=""):
        values = validate_recommendation(data, partial=True)
        if not values:
            raise ValueError("没有需要更新的字段")
        values["updated_at"] = now_iso()
        with self.publication_lock():
            with self.connect() as connection:
                cursor = connection.execute(
                    "UPDATE recommendations SET {} WHERE id=? AND deleted_at IS NULL".format(
                        ",".join(column + "=?" for column in values)
                    ),
                    list(values.values()) + [recommendation_id],
                )
                if cursor.rowcount != 1:
                    raise KeyError("推荐条目不存在")
                self._audit(connection, "update", "recommendation", recommendation_id, values, ip_hash)
            self._publish_locked()
        return self.get_recommendation(recommendation_id)

    def delete_recommendation(self, recommendation_id, ip_hash=""):
        with self.publication_lock():
            with self.connect() as connection:
                cursor = connection.execute(
                    "UPDATE recommendations SET deleted_at=?, enabled=0, updated_at=? WHERE id=? AND deleted_at IS NULL",
                    (now_iso(), now_iso(), recommendation_id),
                )
                if cursor.rowcount != 1:
                    raise KeyError("推荐条目不存在")
                self._audit(connection, "delete", "recommendation", recommendation_id, {}, ip_hash)
            self._publish_locked()

    def reorder_recommendations(self, ordered_ids, ip_hash=""):
        try:
            requested = [int(value) for value in ordered_ids]
        except (TypeError, ValueError):
            raise ValueError("排序 ID 格式不正确")
        if len(requested) != len(set(requested)):
            raise ValueError("排序 ID 不能重复")
        with self.publication_lock():
            with self.connect() as connection:
                rows = connection.execute(
                    "SELECT id FROM recommendations WHERE deleted_at IS NULL ORDER BY sort_order,id"
                ).fetchall()
                existing = [row["id"] for row in rows]
                if any(value not in existing for value in requested):
                    raise ValueError("排序中包含不存在的推荐条目")
                remaining = [value for value in existing if value not in requested]
                ordered = requested + remaining
                for index, recommendation_id in enumerate(ordered, start=1):
                    connection.execute(
                        "UPDATE recommendations SET sort_order=?, updated_at=? WHERE id=?",
                        (index * 10, now_iso(), recommendation_id),
                    )
                self._audit(connection, "reorder", "recommendation", "", {"ordered_ids": ordered}, ip_hash)
            self._publish_locked()

    def _audit(self, connection, action, entity_type, entity_id, detail, ip_hash=""):
        safe_detail = dict(detail or {})
        for key in ("password", "cookie", "token", "csrf"):
            safe_detail.pop(key, None)
        connection.execute(
            "INSERT INTO audit_log(action,entity_type,entity_id,detail_json,ip_hash,created_at) VALUES(?,?,?,?,?,?)",
            (
                action,
                entity_type,
                str(entity_id),
                json.dumps(safe_detail, ensure_ascii=False)[:20000],
                ip_hash,
                now_iso(),
            ),
        )

    def audit_logs(self, limit=100):
        limit = min(300, max(1, int(limit or 100)))
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id,action,entity_type,entity_id,detail_json,created_at FROM audit_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def export_recommendations(self):
        return {
            "version": 1,
            "exported_at": now_iso(),
            "list": self._recommendation_rows(),
        }
