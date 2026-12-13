-- Seed demo hospital and ambulances in Chennai for Phase 1 testing

INSERT INTO hospitals (id, name, phone_number, location, er_beds_available, icu_beds_available)
VALUES (
    '11111111-1111-1111-1111-111111111101',
    'Chennai Central Trauma & Emergency Hospital',
    '+914422220108',
    ST_SetSRID(ST_MakePoint(80.2707, 13.0827), 4326)::geography,
    8,
    4
)
ON CONFLICT (id) DO NOTHING;

INSERT INTO ambulances (
    id, hospital_id, vehicle_number, ambulance_type, driver_name, driver_phone,
    status, current_location, heading, speed_kmh, last_heartbeat_at
)
VALUES
    (
        '22222222-2222-2222-2222-222222222101',
        '11111111-1111-1111-1111-111111111101',
        'TN-01-EM-1081', 'ALS', 'Karthik R', '+919840011001',
        'AVAILABLE', ST_SetSRID(ST_MakePoint(80.2707, 13.0827), 4326)::geography, 90.0, 0.0, NOW()
    ),
    (
        '22222222-2222-2222-2222-222222222102',
        '11111111-1111-1111-1111-111111111101',
        'TN-01-EM-1082', 'BLS', 'Murugan S', '+919840011002',
        'AVAILABLE', ST_SetSRID(ST_MakePoint(80.2496, 13.0604), 4326)::geography, 180.0, 0.0, NOW()
    ),
    (
        '22222222-2222-2222-2222-222222222103',
        '11111111-1111-1111-1111-111111111101',
        'TN-01-EM-1083', 'ICU', 'Senthil K', '+919840011003',
        'AVAILABLE', ST_SetSRID(ST_MakePoint(80.2120, 13.0950), 4326)::geography, 45.0, 0.0, NOW()
    ),
    (
        '22222222-2222-2222-2222-222222222104',
        '11111111-1111-1111-1111-111111111101',
        'TN-01-EM-1084', 'ALS', 'Prakash V', '+919840011004',
        'AVAILABLE', ST_SetSRID(ST_MakePoint(80.2206, 13.0108), 4326)::geography, 0.0, 0.0, NOW()
    )
ON CONFLICT (vehicle_number) DO NOTHING;
