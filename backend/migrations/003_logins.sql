-- Logins for hospital staff and ambulance drivers.
CREATE TABLE IF NOT EXISTS users (
    username      TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('staff', 'driver')),
    ambulance_id  UUID REFERENCES ambulances(id) ON DELETE CASCADE,
    push_token    TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((role = 'driver') = (ambulance_id IS NOT NULL))
);
