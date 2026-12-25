"""SQLite quadrant database compatible with cannoneyed/isometric-nyc schema v3."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from macao_iso.geo import (
    image_to_png_bytes,
    png_bytes_to_image,
    quadrant_to_tile_center,
)

SCHEMA_VERSION = 3


def init_db(generation_dir: Path | str, config: dict[str, Any]) -> tuple[Path, sqlite3.Connection]:
    """Ensure generation_dir/quadrants.db exists with isometric-nyc v3 schema."""
    gen_dir = Path(generation_dir)
    gen_dir.mkdir(parents=True, exist_ok=True)
    db_path = gen_dir / "quadrants.db"

    config_path = gen_dir / "generation_config.json"
    if not config_path.exists():
        with config_path.open("w", encoding="utf-8") as f:
            json.dump(config, f, indent=2, ensure_ascii=False)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS quadrants (
            quadrant_x INTEGER NOT NULL,
            quadrant_y INTEGER NOT NULL,
            lat REAL NOT NULL,
            lng REAL NOT NULL,
            tile_row INTEGER NOT NULL,
            tile_col INTEGER NOT NULL,
            quadrant_index INTEGER NOT NULL,
            render BLOB,
            generation BLOB,
            is_generated INTEGER GENERATED ALWAYS AS (generation IS NOT NULL) STORED,
            notes TEXT,
            PRIMARY KEY (quadrant_x, quadrant_y)
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_quadrants_coords ON quadrants (lat, lng)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_quadrants_tile ON quadrants (tile_row, tile_col)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_quadrants_generated ON quadrants (is_generated)"
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS metadata (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )
    cursor.execute(
        "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)",
        ("schema_version", str(SCHEMA_VERSION)),
    )
    cursor.execute(
        "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)",
        ("generation_config", json.dumps(config, ensure_ascii=False)),
    )
    conn.commit()
    return db_path, conn


def open_db(generation_dir: Path | str) -> sqlite3.Connection:
    """Open an existing generation_dir/quadrants.db read/write."""
    db_path = Path(generation_dir) / "quadrants.db"
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def get_stored_config(conn: sqlite3.Connection) -> dict[str, Any] | None:
    """Read stored generation_config JSON from metadata table."""
    row = conn.execute(
        "SELECT value FROM metadata WHERE key = 'generation_config'"
    ).fetchone()
    if row and row["value"]:
        return json.loads(row["value"])
    return None


def _tile_indices(qx: int, qy: int) -> tuple[int, int, int]:
    tile_col = qx // 2
    tile_row = qy // 2
    quadrant_index = (qy % 2) * 2 + (qx % 2)
    return tile_row, tile_col, quadrant_index


def upsert_quadrant_render(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    qx: int,
    qy: int,
    png_bytes: bytes,
) -> None:
    """Insert or update a quadrant's 3D render BLOB while preserving generation."""
    lat, lng = quadrant_to_tile_center(config, qx, qy)
    tile_row, tile_col, quadrant_index = _tile_indices(qx, qy)
    conn.execute(
        """
        INSERT INTO quadrants (
            quadrant_x, quadrant_y, lat, lng, tile_row, tile_col, quadrant_index, render
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(quadrant_x, quadrant_y) DO UPDATE SET
            lat = excluded.lat,
            lng = excluded.lng,
            tile_row = excluded.tile_row,
            tile_col = excluded.tile_col,
            quadrant_index = excluded.quadrant_index,
            render = excluded.render
        """,
        (qx, qy, lat, lng, tile_row, tile_col, quadrant_index, png_bytes),
    )


def upsert_quadrant_generation(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    qx: int,
    qy: int,
    png_bytes: bytes,
    notes: str | None = None,
) -> None:
    """Insert or update a quadrant's pixel-art generation BLOB while preserving render."""
    lat, lng = quadrant_to_tile_center(config, qx, qy)
    tile_row, tile_col, quadrant_index = _tile_indices(qx, qy)
    conn.execute(
        """
        INSERT INTO quadrants (
            quadrant_x, quadrant_y, lat, lng, tile_row, tile_col, quadrant_index, generation, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(quadrant_x, quadrant_y) DO UPDATE SET
            lat = excluded.lat,
            lng = excluded.lng,
            tile_row = excluded.tile_row,
            tile_col = excluded.tile_col,
            quadrant_index = excluded.quadrant_index,
            generation = excluded.generation,
            notes = excluded.notes
        """,
        (qx, qy, lat, lng, tile_row, tile_col, quadrant_index, png_bytes, notes),
    )


def get_quadrant(
    conn: sqlite3.Connection, qx: int, qy: int
) -> tuple[bytes | None, bytes | None]:
    """Return (render_bytes, generation_bytes) for (qx, qy), or (None, None)."""
    row = conn.execute(
        "SELECT render, generation FROM quadrants WHERE quadrant_x = ? AND quadrant_y = ?",
        (qx, qy),
    ).fetchone()
    if not row:
        return None, None
    return row["render"], row["generation"]


def has_quadrant_render(conn: sqlite3.Connection, qx: int, qy: int) -> bool:
    """Return True if quadrant (qx, qy) already has a non-null render BLOB."""
    row = conn.execute(
        "SELECT 1 FROM quadrants WHERE quadrant_x = ? AND quadrant_y = ? AND render IS NOT NULL",
        (qx, qy),
    ).fetchone()
    return row is not None


def list_quadrants_summary(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return lightweight metadata list for all stored quadrants."""
    rows = conn.execute(
        """
        SELECT
            quadrant_x,
            quadrant_y,
            lat,
            lng,
            render IS NOT NULL AS has_render,
            generation IS NOT NULL AS has_generation
        FROM quadrants
        ORDER BY quadrant_y, quadrant_x
        """
    ).fetchall()
    return [
        {
            "qx": int(r["quadrant_x"]),
            "qy": int(r["quadrant_y"]),
            "lat": float(r["lat"]),
            "lng": float(r["lng"]),
            "has_render": bool(r["has_render"]),
            "has_generation": bool(r["has_generation"]),
        }
        for r in rows
    ]


def get_bounds(conn: sqlite3.Connection) -> dict[str, int] | None:
    """Return bounding box over all quadrants in the database."""
    row = conn.execute(
        """
        SELECT
            MIN(quadrant_x) AS x_min,
            MIN(quadrant_y) AS y_min,
            MAX(quadrant_x) AS x_max,
            MAX(quadrant_y) AS y_max
        FROM quadrants
        """
    ).fetchone()
    if not row or row["x_min"] is None:
        return None
    x_min = int(row["x_min"])
    y_min = int(row["y_min"])
    x_max = int(row["x_max"])
    y_max = int(row["y_max"])
    return {
        "x_min": x_min,
        "y_min": y_min,
        "x_max": x_max,
        "y_max": y_max,
        "width_q": x_max - x_min + 1,
        "height_q": y_max - y_min + 1,
    }


def get_stats(conn: sqlite3.Connection) -> dict[str, int]:
    """Return counts of total, rendered, and generated quadrants."""
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN render IS NOT NULL THEN 1 ELSE 0 END) AS rendered,
            SUM(CASE WHEN generation IS NOT NULL THEN 1 ELSE 0 END) AS generated
        FROM quadrants
        """
    ).fetchone()
    return {
        "total": int(row["total"] or 0),
        "rendered": int(row["rendered"] or 0),
        "generated": int(row["generated"] or 0),
    }


def get_detailed_stats(conn: sqlite3.Connection) -> dict[str, int]:
    """Return total, rendered, generated, procedural_water, and ai_generated counts."""
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN render IS NOT NULL THEN 1 ELSE 0 END) AS rendered,
            SUM(CASE WHEN generation IS NOT NULL THEN 1 ELSE 0 END) AS generated,
            SUM(CASE WHEN generation IS NOT NULL AND notes = 'procedural_water' THEN 1 ELSE 0 END) AS procedural_water,
            SUM(CASE WHEN generation IS NOT NULL AND COALESCE(notes, '') != 'procedural_water' THEN 1 ELSE 0 END) AS ai_generated
        FROM quadrants
        """
    ).fetchone()
    return {
        "total": int(row["total"] or 0),
        "rendered": int(row["rendered"] or 0),
        "generated": int(row["generated"] or 0),
        "procedural_water": int(row["procedural_water"] or 0),
        "ai_generated": int(row["ai_generated"] or 0),
    }


def get_ai_generated_bounds(conn: sqlite3.Connection) -> dict[str, int] | None:
    """Return bounding box over AI-generated quadrants (excluding procedural_water)."""
    row = conn.execute(
        """
        SELECT
            MIN(quadrant_x) AS x_min,
            MIN(quadrant_y) AS y_min,
            MAX(quadrant_x) AS x_max,
            MAX(quadrant_y) AS y_max
        FROM quadrants
        WHERE generation IS NOT NULL
          AND COALESCE(notes, '') != 'procedural_water'
        """
    ).fetchone()
    if not row or row["x_min"] is None:
        return None
    x_min = int(row["x_min"])
    y_min = int(row["y_min"])
    x_max = int(row["x_max"])
    y_max = int(row["y_max"])
    return {
        "x_min": x_min,
        "y_min": y_min,
        "x_max": x_max,
        "y_max": y_max,
        "width_q": x_max - x_min + 1,
        "height_q": y_max - y_min + 1,
    }


__all__ = [
    "SCHEMA_VERSION",
    "init_db",
    "open_db",
    "get_stored_config",
    "upsert_quadrant_render",
    "upsert_quadrant_generation",
    "get_quadrant",
    "has_quadrant_render",
    "list_quadrants_summary",
    "get_bounds",
    "get_ai_generated_bounds",
    "get_stats",
    "get_detailed_stats",
    "image_to_png_bytes",
    "png_bytes_to_image",
]
