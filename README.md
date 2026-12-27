# EMCA: AI emergency voice agent with ambulance dispatch

A caller reports a road crash in Tamil, English or Hindi. The agent answers at once, finds the place from what the
caller says, offers the job to the nearest free ambulance and reads the vehicle number back on the same call.

This is a prototype. It does not replace 108.

## Theme and problem

**Theme:** _[add the theme name from the challenge: post-crash emergency response]_

**Problem:** After a road crash, the people at the scene are frightened, often cannot describe where they are, and do
not know whether help is coming. Every minute spent repeating details or finding the spot delays the ambulance and
first aid.

## Road users and place

| Who | Figure for India, 2024 |
|---|---|
| Two-wheeler users | 46.2% of road deaths |
| Pedestrians | 20.6% of road deaths |
| People aged 18 to 45 | 66.1% of road deaths |
| People on rural roads and areas | 70.8% of road deaths |

**When:** 18:00 to 21:00 is the worst three hours, with 21.1% of all crashes.

**Where this prototype is set up:** Chennai and its surroundings, in Tamil Nadu.

## Evidence of harm

From [Road Accidents in India 2024](http://morth.gov.in/backend/documents/uploaded/1781177676_V1gUW8tJWT.pdf),
Ministry of Road Transport and Highways:

- India: 4,87,707 crashes and 1,77,175 deaths.
- Tamil Nadu: 67,526 crashes, the most of any state, and 18,449 deaths, second only to Uttar Pradesh.

Delay in reaching care: in a [study of 626 crash victims in Puducherry](https://pmc.ncbi.nlm.nih.gov/articles/PMC8719542),
only 55% reached a health facility within the first hour.

We have not done our own field observation.

## Solution overview

| User | What they use | What they get |
|---|---|---|
| Caller | An ordinary phone call, no app | An answer in their language, calm first-aid prompts, the ambulance number |
| Ambulance driver | Web page (Android app in the code, not yet built or tested) | The job, the place, distance, accept or decline |
| Hospital desk | Desktop app | Live calls, transcript, map, ambulance progress, urgent alerts |

## Novelty

Compared with a phone line where a person takes the call and then arranges an ambulance:

- The call is answered without waiting for a free call-taker (not yet load tested).
- The place is worked out from spoken words such as "near Maduravoyal bridge", without an app or a link.
- The agent does not say an ambulance is coming until a driver has accepted.
- A person takes over when the agent cannot help, for example when no place is found after six tries.

We have not surveyed every existing emergency system, so we do not claim that no one else does this.

## How it works

```
Caller --phone--> Exotel --audio--> Voice agent (FastAPI, :8080)
                                      | speech to text, replies, voice: Sarvam
                                      v
                                    Dispatch API (FastAPI, :8081) --> PostgreSQL + PostGIS, Redis
                                      | place name: OpenStreetMap   road time: OSRM
                                      |--> Driver page or app (job, accept, live position)
                                      '--> Hospital desktop app (map, transcript, alerts)
```

1. The call starts in Tamil. It switches to English or Hindi when the caller asks or speaks a full sentence in it.
2. The agent answers when the caller pauses. Speaking over it stops it (`stopReason: INTERRUPTED`).
3. A separate request picks out the area and landmark, which are looked up on the map near the hospital.
4. The nearest free ambulance with a recent position is offered the job. The driver has 30 seconds to accept.
5. The agent gives the vehicle number, driver and estimated minutes, then ends the call. It stays on the line if the
   patient is not breathing.

**Safety rules in the code:** no promise of help before an ambulance is assigned; three or more injured alerts the
desk to send more and tells the caller to ring 108; failures are logged and shown, never replaced by made-up results.

## Road safety impact

**Target:** less time between a crash call and an ambulance starting towards the right place.

| Measure | How we measure it | Status |
|---|---|---|
| Call answered to driver accepted | Time stamps on each incident and job offer | No baseline yet |
| Calls placed on the map without a person | Incidents with a location / all calls | Not yet measured on real callers |
| Location error | Distance between matched point and where the crew found the patient | Not yet measured |
| Calls passed to the desk | Handovers / all calls | Not yet measured |

## Data and components

| Item | Use | Cost |
|---|---|---|
| Sarvam | Speech to text, replies, voice | About ₹5 for a 3-minute call (our estimate from listed rates) |
| Exotel | Phone number and call audio | Trial account now; paid rate not yet confirmed |
| OpenStreetMap, OSRM public servers | Place search and road time | Free for light testing; host our own for real use |
| Server for both APIs and the database | Hosting | A laptop with public tunnels now; a small cloud server later (not priced) |
| Driver's Android phone | Job alerts and position | Uses an existing phone |

No training data is used. The ambulances in the database are sample records.

## Results

| Test | Conditions | Result | Limit of the test |
|---|---|---|---|
| Automated tests | Outside services faked | 36 voice agent and 12 dispatch tests passed | Says nothing about speech accuracy |
| Crash to accepted job | Typed replay of a real call, live language model and map search, test database | Ambulance assigned, vehicle number announced | Text, not phone audio |
| Language switch | Computer-generated speech at phone quality | Switched from Tamil to English, and answered Hindi in Hindi | Not real voices or noise |
| Phone calls | Real calls through an Exotel trial number | Reached the agent and got replies; faults found there were fixed | Latest changes not yet confirmed on a call |

**Where it fails**

- A landmark often matches only the area, which can be a kilometre or more off. The driver should call the caller.
- A place that is not on the map gets no ambulance automatically.
- Speech recognition mishears names on noisy lines.
- Only one ambulance is sent automatically, even for many injured.
- Location SMS and the caller's tracking page are off: SMS needs telecom (DLT) registration.
- A medical professional has not reviewed the first-aid wording.

## Feasibility

**Who deploys it:** a hospital with its own ambulances, or a district emergency control room, with a staffed desk
behind the agent.

**Needed before real use:** verified telephony account and number, DLT registration for SMS, own map and routing
servers, hosting with monitoring and backups, medical review, and a supervised pilot alongside the existing line.

## Setup and run

1. Copy `.env.example` to `.env` and fill it in. Each server lists any missing setting and refuses to start.
2. `docker compose -f infra/docker-compose.yml up -d postgres redis`
3. Dispatch API, from `backend/dispatch-api`: `pip install -r requirements.txt`, then `uvicorn app.main:app --port 8081`
4. Voice agent, from the repo root: `pip install -r backend/voice-orchestrator/requirements.txt`, then `python run_voice_agent.py`
5. Create logins (below).
6. Test call: http://127.0.0.1:8080, sign in as staff, press "Check services".
7. Hospital dashboard, from `frontend/hospital-desktop`: `npm install`, `npm run dev`

### Logins

From `backend/dispatch-api` (in production: `docker compose ... exec dispatch-api` and the same command):

    python -m app.manage add-staff <name>
    python -m app.manage add-driver <name> <vehicle-number>
    python -m app.manage remove <name>

A database created before logins existed needs `backend/migrations/003_logins.sql` run once.
The migrations seed sample ambulances. Replace them with real vehicles and driver numbers.

### Exotel call flow

1. Voicebot applet with URL `wss://<EXOTEL_STREAM_USER>:<EXOTEL_STREAM_PASSWORD>@<VOICE_DOMAIN>/ws/exotel`
2. Passthru applet, synchronous, with URL `https://<VOICE_DOMAIN>/api/v1/exotel/next`: on 200 go to step 3, on 302 go to Hangup.
3. **Connect applet that rings the staffed desk.** Failed and handed-over calls arrive here. Without it they just end.

### Demo mode (no driver needed)

Set `DISPATCH_AUTO_ACCEPT_SECONDS=5` and restart the dispatch API. Each job is accepted after 5 seconds, ambulances
stay free for the next call and their stored positions are used. Place names are matched loosely (Overpass, then all of
India), and places far from Chennai are timed as if an ambulance were nearby. **No real ambulance moves**, so set it back to `0`
after the demo.

### Driver page and app

The driver web page is served by the dispatch API at `/driver/`. It shares location only while the page is open with
the screen on, and only over HTTPS or on `localhost`.

The phone app, from `frontend/ambulance-driver-mobile`, has no such limit. Background location and push do not work
in Expo Go, so build it:

1. Set your dispatch address in `eas.json`.
2. `npx eas-cli login`, then `npx eas-cli init` (adds the project ID that push needs).
3. For Android push, add a Firebase (FCM) key with `npx eas-cli credentials`.
4. `npx eas-cli build -p android --profile apk`

### Hospital desktop installer

From `frontend/hospital-desktop`: `npm install`, then `npm run dist`. The installer is written to
`release/EmergencyDesk-Setup-<version>.exe`. It is not code-signed, so Windows SmartScreen warns on first run
(More info, then Run anyway). Enter the dispatch server address on the sign-in screen.

### Production

Point both domain names at the server, set the "Production only" values and `PUBLIC_BASE_URL=https://<VOICE_DOMAIN>`
in `.env`, then from the repo root:

    docker compose --env-file .env -f infra/docker-compose.yml -f infra/docker-compose.prod.yml up -d --build

This adds HTTPS, restarts after crashes, a daily database dump in `backups/` (kept 14 days; copy it off the server)
and a monitor. Set `ALERT_WEBHOOK_URL` or alerts only appear in the logs. The monitor runs on the same server, so
also use an outside uptime check. Set `POSTGRES_PASSWORD` before the database is first created.

### Tests

Run `python -m pytest` in each folder under `backend/`.

More detail: [docs/CHANGES.md](docs/CHANGES.md) and `MEDICAL_VOICE_AGENT_BLUEPRINT.md`.

## Demo and pitch links

- Demo video (2 minutes at most, Google Drive with view access): _[add link]_
- Pitch deck (PDF or PPT, 10 slides or fewer): _[add link]_

## Team

| Name | What they built |
|---|---|
| _[add]_ | _[add]_ |
