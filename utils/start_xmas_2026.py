"""
Start the xmas_2026 Last Person Standing competition for the remaining
Premier League rounds.

What it does (no schema changes):
  1. Backs up the database file.
  2. Deactivates every existing competition.
  3. Inserts a new LEAGUE competition 'xmas_2026' with API code 'PL'
     (the code is what the football-data.org sync uses).
  4. Creates the new competition's gameweeks from the next round whose
     deadline is still in the future, copying deadlines from the previous
     Premier League competition. That first round is marked current.
  5. Re-links the fixtures of those rounds to the new competition so the
     app works straight away (the regular sync does the same for the rest).
  6. Gives every non-admin player a PENDING status. The admin activates
     each player from the admin page once they have paid.

Usage:
  vpython utils/start_xmas_2026.py [--db lms.db] [--entry-fee 10] [--start-gw 15] [--dry-run]
"""
import argparse
import os
import shutil
import sqlite3
from datetime import datetime, timezone

COMP_NAME = "xmas_2026"
COMP_CODE = "PL"
COMP_TYPE = "LEAGUE"


def parse_utc(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_db(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S.%f") + "+00:00"


def main():
    parser = argparse.ArgumentParser(description=f"Start the {COMP_NAME} competition")
    parser.add_argument("--db", default="lms.db", help="Path to the SQLite database")
    parser.add_argument("--entry-fee", type=float, default=None,
                        help="Entry fee. Defaults to the previous PL competition's fee")
    parser.add_argument("--start-gw", type=int, default=None,
                        help="First round. Defaults to the next round whose deadline is in the future")
    parser.add_argument("--dry-run", action="store_true", help="Show what would happen and change nothing")
    args = parser.parse_args()

    if not os.path.exists(args.db):
        raise SystemExit(f"Error: database {args.db} not found.")

    conn = sqlite3.connect(args.db)
    cur = conn.cursor()

    if cur.execute("SELECT id FROM competition WHERE name = ?", (COMP_NAME,)).fetchone():
        raise SystemExit(f"Error: a competition named {COMP_NAME} already exists. Nothing changed.")

    # The previous Premier League competition provides the round deadlines and default fee.
    prev = cur.execute(
        "SELECT id, name, entry_fee FROM competition WHERE code = ? ORDER BY is_active DESC, id DESC LIMIT 1",
        (COMP_CODE,),
    ).fetchone()
    if not prev:
        raise SystemExit(f"Error: no previous {COMP_CODE} competition found to copy rounds from.")
    prev_id, prev_name, prev_fee = prev
    entry_fee = args.entry_fee if args.entry_fee is not None else prev_fee

    prev_gws = [
        (gid, num, parse_utc(deadline))
        for gid, num, deadline in cur.execute(
            "SELECT id, number, deadline FROM gameweek WHERE competition_id = ? ORDER BY number", (prev_id,)
        ).fetchall()
    ]
    now = datetime.now(timezone.utc)
    if args.start_gw is not None:
        start_gw = args.start_gw
    else:
        upcoming = [num for _, num, dl in prev_gws if dl > now]
        if not upcoming:
            raise SystemExit("Error: no future rounds found. Pass --start-gw explicitly.")
        start_gw = upcoming[0]

    rounds = [(gid, num, dl) for gid, num, dl in prev_gws if num >= start_gw]
    players = cur.execute("SELECT id, name FROM user WHERE is_admin = 0 ORDER BY name").fetchall()

    print(f"Previous competition : {prev_name} (id {prev_id})")
    print(f"New competition      : {COMP_NAME} code={COMP_CODE} type={COMP_TYPE} entry_fee={entry_fee}")
    print(f"First round          : GW{start_gw} deadline {to_db(rounds[0][2]) if rounds else 'n/a'}")
    print(f"Rounds created       : GW{rounds[0][1]}-GW{rounds[-1][1]} ({len(rounds)})" if rounds else "Rounds created: 0")
    print(f"Players set PENDING  : {len(players)}")

    if args.dry_run:
        print("Dry run: nothing changed.")
        conn.close()
        return

    backup = f"{args.db}.pre_{COMP_NAME}_{now.strftime('%Y%m%d%H%M%S')}.bak"
    conn.close()
    shutil.copy2(args.db, backup)
    print(f"Backup written       : {backup}")

    conn = sqlite3.connect(args.db)
    cur = conn.cursor()
    try:
        cur.execute("BEGIN TRANSACTION;")

        cur.execute("UPDATE competition SET is_active = 0")
        cur.execute(
            "INSERT INTO competition (name, code, is_active, type, entry_fee) VALUES (?, ?, 1, ?, ?)",
            (COMP_NAME, COMP_CODE, COMP_TYPE, entry_fee),
        )
        comp_id = cur.lastrowid

        moved = 0
        for old_gw_id, num, deadline in rounds:
            cur.execute(
                """INSERT INTO gameweek (number, competition_id, deadline, is_current, is_processed, re_entry_allowed, is_rollover)
                   VALUES (?, ?, ?, ?, 0, 0, 0)""",
                (num, comp_id, to_db(deadline), 1 if num == start_gw else 0),
            )
            new_gw_id = cur.lastrowid
            cur.execute(
                "UPDATE fixture SET gameweek_id = ?, competition_id = ? WHERE gameweek_id = ?",
                (new_gw_id, comp_id, old_gw_id),
            )
            moved += cur.rowcount

        for user_id, _ in players:
            cur.execute(
                """INSERT INTO usercompetitionstatus
                   (user_id, competition_id, status, is_active, eligible_for_rebuy, number_of_re_entries,
                    number_of_rollovers, last_re_entry_gw_id, has_paid_reentry, paid)
                   VALUES (?, ?, 'PENDING', 0, 0, 0, 0, 0, 0, 0)""",
                (user_id, comp_id),
            )

        conn.commit()
        print(f"Created {COMP_NAME} with id {comp_id}. Fixtures re-linked: {moved}.")
    except Exception as e:
        conn.rollback()
        raise SystemExit(f"Error: {e}. All changes rolled back.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
