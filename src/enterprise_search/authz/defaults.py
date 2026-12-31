"""Every account joins the "everyone" group. New data sources are private: nobody sees them until Data security shares
them under Access policies.
"""
from sqlalchemy import Connection, text

EVERYONE = "everyone"


def everyone_group(conn: Connection) -> str:
    """The id of the "everyone" group, created on first use."""
    conn.execute(text("INSERT INTO acl_group (name, restricted) VALUES (:n, false) ON CONFLICT (name) DO NOTHING"), {"n": EVERYONE})
    return str(conn.execute(text("SELECT id FROM acl_group WHERE name=:n"), {"n": EVERYONE}).scalar_one())


def join_everyone(conn: Connection, account_id: str) -> None:
    conn.execute(text("INSERT INTO group_membership (account_id, group_id, source) VALUES (CAST(:a AS uuid), "
                      "CAST(:g AS uuid), 'platform') ON CONFLICT DO NOTHING"), {"a": account_id, "g": everyone_group(conn)})
