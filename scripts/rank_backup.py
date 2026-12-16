# -*- coding: utf-8 -*-
"""使用 SQLite Backup API 做一致性备份，并保留最近 14 份。"""
import argparse
import datetime as dt
import os
import sqlite3

import rank_store


def create_backup(db_path=rank_store.DEFAULT_DB, backup_dir="", keep=14):
    backup_dir = backup_dir or os.path.join(os.path.dirname(db_path), "backups")
    os.makedirs(backup_dir, exist_ok=True)
    timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    target_path = os.path.join(backup_dir, "rank-{}.db".format(timestamp))
    source = sqlite3.connect(db_path, timeout=15)
    target = sqlite3.connect(target_path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    os.chmod(target_path, 0o600)
    backups = sorted(
        [os.path.join(backup_dir, name) for name in os.listdir(backup_dir) if name.startswith("rank-") and name.endswith(".db")],
        key=os.path.getmtime,
        reverse=True,
    )
    for old_path in backups[keep:]:
        os.unlink(old_path)
    return target_path


def main():
    parser = argparse.ArgumentParser(description="备份自制榜单推荐数据库")
    parser.add_argument("--db", default=rank_store.DEFAULT_DB)
    parser.add_argument("--backup-dir", default="")
    parser.add_argument("--keep", type=int, default=14)
    args = parser.parse_args()
    path = create_backup(args.db, args.backup_dir, max(1, args.keep))
    print("榜单数据库已备份：" + path)


if __name__ == "__main__":
    main()
