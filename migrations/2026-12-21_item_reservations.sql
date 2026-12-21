-- Gift in person: lets a gifter reserve a wish (see app/services/reservation_service.py).
-- Adds three nullable columns to items; existing rows are untouched (no reservation).
-- Safe to run more than once.
BEGIN;

ALTER TABLE items
    ADD COLUMN IF NOT EXISTS reserved_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS reserved_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS reserved_until TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS ix_items_reserved_by_id ON items (reserved_by_id);

COMMIT;

-- Undo:
-- ALTER TABLE items DROP COLUMN reserved_by_id, DROP COLUMN reserved_at, DROP COLUMN reserved_until;
