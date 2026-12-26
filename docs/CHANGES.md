# Changes

What changed since commit `2d536fa` ("Add frontend applications"). Written 26 December 2026. Nothing here is committed yet.

## Real services only, no substitutes

- Removed the fallbacks. When speech, language model, voice, SMS, routing or the database fails, it is logged and shown on the live screens.
- Missing settings stop the server at startup.
- Removed `cli.py`, `legacy_ws.py`, `web/location_page.py`, `web/voice_console.py` and four old test files.
- The database is Postgres with PostGIS in Docker.

## Sign-in and security

- Every request needs a staff or driver login, or the service key. Public: health checks, sign-in pages, the caller's location link and the SMS status webhook.
- Drivers can only act for their own ambulance.
- Passwords are hashed (scrypt) and repeated wrong attempts are blocked. Accounts: `python -m app.manage add-staff|add-driver|remove`.
- The Exotel call connection needs its own username and password.
- New table `users` (`backend/migrations/003_logins.sql`).

## Voice agent

- Speaks as one person, "Priya", in everyday Tamil, with shorter and warmer replies.
- Tamil voice: Sarvam `bulbul:v4-flash`, speaker `nila_ta_customer` (set in `.env`). Hindi and English use Amazon Polly.
- **Urgent mode** (not breathing, not responding, heavy bleeding): instruction first, faster speech.
- A critical call with no location pin puts an URGENT line on the hospital screen.
- Waits 1.4 s of quiet before replying, holds a reply if the caller is still talking, and needs half a second of speech to be interrupted.
- Longer silence before "are you there?" (about 12 s once the caller has spoken).
- Told not to repeat answered questions or claim an ambulance was sent before one is assigned.
- Asks the language model once more if it returns an empty reply.
- If the agent cannot work (speech, model or voice failure), a phone call is released to the desk.

## Location SMS

- Exotel can accept a message and reject it a moment later. The agent now checks, stops asking the caller to tap a link, asks for an address and notes it on the hospital screen.
- A rejected SMS no longer counts as the agent failing. Before this fix it could release a live phone call.

## Calls without SMS (current setting)

`LOCATION_SMS_ENABLED=false` turns the location SMS off until DLT registration is done.

- The agent asks for the area and a well-known place. A separate language-model request reads them from the caller's words and gives the map spelling.
- They are looked up on OpenStreetMap within about 40 km of the hospital. A landmark is searched only within about 2 km of the named area, and a name found in several places is not guessed.
- Three or more injured marks the call critical, tells the desk to send more ambulances (only one is sent automatically) and has the agent tell the caller to also ring 108.
- While no ambulance is assigned, sentences saying help is coming are removed.
- A match is used only if its name contains what the caller said. If only the area matches, the hospital screen and driver see "area only, confirm the spot".
- When the driver accepts, the agent tells the caller not to worry and reads out the vehicle number, driver and minutes.
- The public OpenStreetMap search allows light use only. Set `GEOCODER_URL` to your own service before real traffic.
- Fixed: the driver page now reports position every 10 seconds. A parked ambulance was being skipped after 30 seconds.
- Sentences about breathing are removed once breathing is confirmed, and sentences about SMS are removed while SMS is off.

## When no place can be got

After 6 caller turns without a place on the map, the agent says so, tells the caller to ring 108 if the call cuts,
and passes the call to the desk (the Connect applet). The questions are now shorter and about the place first.

## Languages

Every call starts in Tamil. It switches to English or Hindi when the caller asks ("English please") or speaks a
sentence of four or more words in that language. All three now run on Sarvam (speech, replies and voice); AWS
Bedrock and Polly are no longer used on calls, because the AWS account is blocked by an organization policy.

## Waiting for the caller

Barge-in: speaking over the agent for half a second stops its audio and records `agent.interrupted` with
`stopReason: INTERRUPTED`. Turn-taking: `TURN_SENSITIVITY` is HIGH (0.8s), MEDIUM (1.2s, default) or LOW (1.8s). This deployment uses HIGH.
On phone calls the first sentence of a reply is sent while the rest is still being voiced.
The agent answers after that much quiet, ignores clicks, fillers such as "ஆ" and echo of its own voice, and
checks in only after 9 seconds (16 once the caller has spoken).

## Safety and dispatch fixes

- A chest-compression order is replaced with a breathing check unless the patient is reported not breathing.
- If no driver takes a job, the search repeats every 10 seconds for 10 minutes. A driver who rejected it is not asked again.
- An area matches only a place with that name, not any street containing the word.

## Ending the call

Once a driver accepts, the agent gives the vehicle number, driver and minutes, says goodbye and hangs up after
3 seconds of quiet (45 seconds at most). It stays on the line if the patient is not breathing.
The Exotel flow needs a Passthru applet so a finished call is not sent to the desk (see README).

## Ambulance allocation and tracking

- Allocation is automatic once a location arrives: available ambulances nearby, ranked by road time (advanced life support first for critical cases), offered to one driver at a time.
- Drivers now have 30 seconds to answer (was 15).
- **Caller:** the SMS link now shows the trip: minutes to arrival, progress, a live map and a button to call the driver. It works after the call ends and after a voice server restart. The ambulance position is hidden once the patient is handed over.
- **Hospital:** live minutes, distance, trip progress and a line on the map from the ambulance to where it is heading. The line is straight, not the road route.
- **Driver:** shows distance to the patient.
- New: `GET /api/v1/incidents/{id}/tracking`; `tracking` in `GET /api/v1/location-link/{token}`; `app/services/tracking.py`.

## Screens

- One look across the caller page, hospital app, driver page and test console: navy, signal red, hi-vis yellow, Anek fonts.
- Hospital desktop app with sign-in and a server address field. Installer: `frontend/hospital-desktop/release/EmergencyDesk-Setup-0.1.0.exe` (not code-signed).
- Driver web page (prototype) at `/driver/`.
- Test console is hands-free.
- The driver phone app has sign-in, background location and push notifications. It has not been run on a phone.

## Deployment

- Fixed Docker images that did not start.
- `infra/docker-compose.prod.yml`: HTTPS (Caddy), daily backup and a monitor.

## How this was checked

- Automated tests: 29 voice agent, 12 dispatch.
- A typed replay of a real call with SMS off: place found, driver offered and accepting, vehicle number announced.
- A full trip on a throwaway database with real routing: location, automatic offer, accept, movement, arrival, hand-over, with screenshots of each web page.
- Real phone calls through Exotel reached the agent and got replies.

## Not working or not yet checked

| Item | State |
|---|---|
| Location SMS | Turned off. Needs Exotel KYC, DLT registration and a permanent domain |
| Caller tracking page | Needs the SMS link, so callers cannot see it while SMS is off |
| Place names | An area match can be a kilometre or more off; the driver should call the caller |
| Hindi and English | Untested: the AWS access key ID is missing |
| Public address | Temporary Cloudflare tunnels that change on restart and stop when the laptop does |
| Place not found on the map | No ambulance is sent automatically; the agent asks again and critical calls alert the desk |
| First-aid wording | Needs review by someone medically qualified |
| Emotion in the voice | Sarvam has no emotion setting |
| Driver phone app | Never run on a phone |
| Keys shared in chat | Replace them before real use |
