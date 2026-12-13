# Scenario S05 · Electric Car Management

Draft for Academic Affairs. Follow the assessment instructions published by the Course Leader for the actual submission and controlled exam.

The source baseline is the IoT Lesson 11 practical at course repository commit `c12a023caf30fb917d59215850617c53470d53b1`. It supplies simulated devices, Gateway, ingestion, PostgreSQL, FastAPI and the web dashboard. The added files support Scenario S05 evidence and CI, and the optional broker overlay changes only the application-side MQTT connection and topic namespace. The [scenario](SCENARIO.md) identifies the prototype work.

## Start the stack

Run from this repository root. Use Docker with Compose v2, Python 3.12 and Node 22 for the supplied checks. The [Compose file](compose.yaml) builds the [simulator](Dockerfile), [API](backend-api/Dockerfile), [ingestion](ingestion/Dockerfile) and [frontend](frontend-web/Dockerfile). It starts the Gateway, simulator, local broker, PostgreSQL and web/API services. Published MQTT, API and web endpoints bind to loopback by default. [Group settings](group.yml) record the defaults and the [workflow guide](GITHUB-ACTIONS.md) gives the test commands. Keep the settings and documented commands aligned when customising the interface.

```sh
docker compose up --build --wait
docker compose ps
docker compose exec postgres pg_isready -U telemetry -d telemetry
docker compose exec public-broker mosquitto_pub -h localhost -t healthcheck -m ok
```

Open [the API readiness endpoint](http://127.0.0.1:18000/api/v1/health) and [the dashboard](http://127.0.0.1:18080/).

If startup fails, check `docker compose ps` and `docker compose logs gateway ingestion postgres backend`. Check the port mappings and use the browser's API requests to distinguish an empty history from a failed read. Restart with `docker compose down` followed by the startup command. This retains SQL data. For a disposable test, start with `docker compose -p s05-replay up --build --wait` and finish with `docker compose -p s05-replay down --volumes`. This erases that test project's database.

## Seed synthetic data

These instructions exercise the Lesson 11 baseline.

PostgreSQL init and backend startup apply the [migrations](database/). Use **Device registration** to register `t1` and `ac1`. Wait for Gateway activation and temperature history.

To test ingestion at the Gateway output boundary, publish [the baseline temperature fixture](fixtures/baseline-temperature.json) using a fresh event UUID and current Unix timestamp in a temporary copy. On Linux or macOS a local MQTT client can publish using the following command. On Windows use the same client options with PowerShell syntax.

```sh
mosquitto_pub -h 127.0.0.1 -p 11883 -q 1 -t my-house/gw/out -f reading.json
```

## Inspect readings and actuator state

Use the dashboard ON/OFF controls to check the reported actuator state, freshness and Environment feedback. The [OpenAPI page](http://127.0.0.1:18000/api/doc) documents registration and actuator endpoints. Use `GET /api/v1/actuators` to inspect status and `POST /api/v1/actuators/ac1/commands` with `{"command":"set_power","value":true}` to send the baseline command.

```sh
docker compose exec postgres psql -U telemetry -d telemetry
```

In the SQL client, substitute the emitted UUID for the example UUID in both queries.

```sql
SELECT event_id, raw_event FROM telemetry_events
WHERE event_id = 'b57c2762-e14a-40c5-96b1-7dc765304841';
SELECT event_id, metric, numeric_value, unit, observed_at FROM telemetry_events
WHERE event_id = 'b57c2762-e14a-40c5-96b1-7dc765304841';
```

The baseline stores the raw JSON envelope and transformed fields on the same PostgreSQL row. Read history at `GET /api/v1/telemetry?device_id=synthetic-probe` and traces at `GET /api/v1/traces?event_id=<UUID>`. Refresh the dashboard and inspect the temperature history. The default history window is five minutes. To observe the end-to-end device path, register `t1` and use its Gateway-generated event ID from the history endpoint instead of injecting directly at the output.

## External MQTT baseline test

Use the provided [external overlay](compose.external.yaml) in a disposable project with simulated devices and synthetic readings. Use a fresh unpredictable alphanumeric run ID for each attempt. The Gateway, ingestion and control publisher use unique run-prefixed client IDs, broker `test.mosquitto.org:1883` and QoS 1. The application input and output are `iot-class/<run-id>/gw/in` and `iot-class/<run-id>/gw/out`. Keep credentials, protected data and physical equipment off the public broker. The public connection is a test transport.

Stop the default stack to free the ports. Run these POSIX shell commands, or set `$env:IOT_RUN_ID` to a random value in PowerShell and use the equivalent environment variable expansion.

```sh
export IOT_RUN_ID="$(python -c 'import uuid; print(uuid.uuid4().hex)')"
docker compose -p s05-external -f compose.yaml -f compose.external.yaml up --build --wait
mosquitto_sub -h test.mosquitto.org -p 1883 -i "observe-${IOT_RUN_ID}" -q 1 -t "iot-class/${IOT_RUN_ID}/gw/out" -v
```

With the independent subscriber running, register `t1` and wait for its telemetry envelope. Match an observed UUID to the raw JSON, typed SQL and dashboard API results using the queries above. In a second terminal, a direct ingestion probe can publish a fresh fixture with `mosquitto_pub -h test.mosquitto.org -p 1883 -i "inject-${IOT_RUN_ID}" -q 1 -t "iot-class/${IOT_RUN_ID}/gw/out" -f reading.json`. Identify which observations came from the Gateway and which came from the injector. Record broker, topic, UUID, raw/SQL/UI results and limitations in group-answer YAML. Stop the independent subscriber and run `docker compose -p s05-external -f compose.yaml -f compose.external.yaml down --volumes` at the end of this disposable test. The local CI run uses the local broker.

## Electric Car Management transport

For the assessed prototype, adapt the application-side transport to `test.mosquitto.org:1883` with QoS 1 and UTF-8 JSON. Set a fresh synthetic run ID and use `128-354/s05/{run_id}/telemetry/{device_id}`, `128-354/s05/{run_id}/command/{device_id}` and `128-354/s05/{run_id}/state/{device_id}`. Assign each participant a distinct `s05-{run_id}-{role}` client ID. Use the observer role to subscribe independently to the scoped topics and record topic, timestamp, payload and event ID. The external baseline above continues to use its `iot-class/<run-id>/gw/out` topic.

Document the prototype injection, raw and processed lookups, 390 px browser view, authorised command, separate reported state referencing the command ID, and run-scoped reset. Use the [synthetic cases](fixtures/scenario-cases.yml) and preserve the observables when adapting the baseline.

## Project materials

- [Simulator configuration](configurations/) and source for [devices](devices/), [sensors](sensors/), [actuators](actuators/), [Environment](environment/), [Gateway](gateway/), [ingestion](ingestion/), [API](backend-api/) and [dashboard](frontend-web/)

- [Student guide](STUDENT-GUIDE.md), [scenario stories](SCENARIO.md), [synthetic cases](fixtures/scenario-cases.yml) and [rubric](RUBRIC.md)
- [AI evidence guide](AI-EVIDENCE.md) and [YAML schemas and examples](template/)
- [GitHub Actions guide](GITHUB-ACTIONS.md), [PR workflow](.github/workflows/check-project.yml) and [merge workflow](.github/workflows/build-submission.yml)
- [Device dependencies](requirements.txt), [API dependencies](backend-api/requirements.txt), [ingestion dependencies](ingestion/requirements.txt), [CI dependencies](requirements-ci.txt) and [baseline tests](tests/)
- [Student validation](tools/validate.py) and [build, runtime and ZIP command](tools/project.py). The merge generates `evidence/run.yml`, `evidence/runtime.yml` and `evidence/tests.yml`.


## W5/W6 · Testing, recovery, cost and release

This section is the repeatable runbook for S05. It uses synthetic vehicle and charger IDs only. Do not put driver names, trip history, access tokens or credentials in MQTT payloads, screenshots or logs.

### Run a disposable S05 external-broker project

Keep the ordinary `lesson11` stack intact. Use a separate Compose project and separate host ports so this test gets its own database volume and does not take over the existing dashboard.

```sh
export S05_RUN_ID="$(cat /proc/sys/kernel/random/uuid | tr -d '-')"
export IOT_RUN_ID="$S05_RUN_ID"
export LESSON11_API_PORT=18100
export LESSON11_WEB_PORT=18180
export LESSON11_MQTT_PORT=18183
export S05_PROJECT="s05-$S05_RUN_ID"

docker compose -p "$S05_PROJECT" -f compose.yaml -f compose.external.yaml up --build --wait
```

The app-side MQTT clients connect to `test.mosquitto.org:1883` with QoS 1. The S05 telemetry filter is `128-354/s05/$S05_RUN_ID/telemetry/+`. The ingestion client ID is `s05-$S05_RUN_ID-ingestion-1`; the Gateway and API use `s05-$S05_RUN_ID-gateway` and `s05-$S05_RUN_ID-backend`. Use `s05-$S05_RUN_ID-observer` for the independent observer.

Start the observer in a second terminal before publishing:

```sh
docker run --rm -it eclipse-mosquitto:2 mosquitto_sub \
  -h test.mosquitto.org -p 1883 \
  -i "s05-$S05_RUN_ID-observer" -q 1 -v \
  -t "128-354/s05/$S05_RUN_ID/telemetry/+"
```

### S05-C20 · External MQTT to raw SQL to phone dashboard

The fixture's published case shape is normalised by ingestion into the typed telemetry envelope. The source `event_id`, `device_id`, `timestamp`, `value` and `unit` are retained. The assessment's `s05-trace-01` event ID is intentionally a text ID, not rewritten as a UUID.

```sh
docker compose -p "$S05_PROJECT" -f compose.yaml -f compose.external.yaml exec -T public-broker \
  mosquitto_pub -h test.mosquitto.org -p 1883 \
  -i "s05-$S05_RUN_ID-injector" -q 1 \
  -t "128-354/s05/$S05_RUN_ID/telemetry/CAR-01" \
  -m "{\"event_id\":\"s05-trace-01\",\"run_id\":\"$S05_RUN_ID\",\"device_id\":\"CAR-01\",\"timestamp\":\"2026-11-25T12:01:00Z\",\"value\":80,\"unit\":\"%\",\"sensor_field\":\"battery_charge\"}"
```

Inspect raw acceptance:

```sh
docker compose -p "$S05_PROJECT" -f compose.yaml -f compose.external.yaml exec -T postgres \
  psql -U telemetry -d telemetry -c \
  "SELECT event_id, device_id, received_at, raw_payload FROM raw_events WHERE event_id='s05-trace-01';"
```

Inspect the typed SQL row:

```sh
docker compose -p "$S05_PROJECT" -f compose.yaml -f compose.external.yaml exec -T postgres \
  psql -U telemetry -d telemetry -c \
  "SELECT event_id, device_id, metric, numeric_value, text_value, unit, observed_at FROM telemetry_events WHERE event_id='s05-trace-01';"
```

The expected typed result is one row: `s05-trace-01`, `CAR-01`, `battery_charge`, `80`, `%`. Open `http://127.0.0.1:18180/` and use the `CAR-01 / battery_charge` card; it should show the same source event ID, value and unit. Check the JSON endpoint at `http://127.0.0.1:18100/api/v1/telemetry/latest?device_id=CAR-01&metric=battery_charge`. Set the browser viewport to 390 px and record the screenshot or other permitted evidence. This verifies C20's telemetry path only; it does not prove EV commands, reported actuator state or reservation handling.

For the API/database migration on an existing database volume, run this once after the updated Compose file mounts the migration:

```sh
docker compose -p "$S05_PROJECT" -f compose.yaml -f compose.external.yaml exec -T postgres \
  psql -v ON_ERROR_STOP=1 -U telemetry -d telemetry -f /opt/s05/s05_upgrade.sql
```

Fresh disposable databases run the migration as part of initialisation. The migration changes event IDs to text so the exact published case ID can be stored; existing UUID event IDs continue to work as text.

### US-05 / S05-C22 · Command and separately reported state

The supplied snapshot does not yet implement the S05 `/command/{device_id}` and `/state/{device_id}` transport through an authorised backend control path. The existing Lesson 11 path uses its private `my-house/gw/{device_id}/command` topic and reports boolean actuator status on the legacy application topic. Do not claim S05-C22 passed or publish an unauthorised command directly to the anonymous public broker. W1/W4 must complete and verify the scoped S05 command, correlated state report and simulated effect before this acceptance criterion can be signed off.

### F-01 / S05-C23 · Duplicate event

Reset the disposable run first and verify the test ID is absent from both tables. Publish the exact same JSON and event ID twice to the same S05 telemetry topic. Query `raw_events` and `telemetry_events` by that ID. The expected count is one row in each table; the ingestion trace should include a `database_duplicate` stage for the second delivery. Do not use a different ID for the second publish.

### F-02 / S05-C24 · Failed processed SQL write

In the disposable database only, temporarily rename the processed table:

```sh
docker compose -p "$S05_PROJECT" -f compose.yaml -f compose.external.yaml exec -T postgres \
  psql -v ON_ERROR_STOP=1 -U telemetry -d telemetry -c \
  "ALTER TABLE telemetry_events RENAME TO telemetry_events_hold;"
```

Publish the fixed failed event fixture. Confirm the event exists in `raw_events`. The processed table is temporarily unavailable under its original name during the fault. Record the ingestion `database_write_failed` trace/log, then restore the table:

```sh
docker compose -p "$S05_PROJECT" -f compose.yaml -f compose.external.yaml exec -T postgres \
  psql -v ON_ERROR_STOP=1 -U telemetry -d telemetry -c \
  "ALTER TABLE telemetry_events_hold RENAME TO telemetry_events;"
```

After restoring the table, query the failed event ID and confirm that its processed row is absent. Unless an explicit documented replay is performed, record it as missed. Publish the fixture's separate fresh event ID and confirm one raw row and one processed row. The code does not claim automatic replay.

### F-03 / S05-C25 · Invalid numeric field

Publish the S05-X25 fixture unchanged. The subscriber should record a `message_rejected` stage with a validation reason. Query both `raw_events` and `telemetry_events` by the event ID; neither should contain a row. Do not edit the value into a valid number for this test.

### F-04 / S05-C26 · SQL read interruption

First store a valid event and verify the API can return it. In the disposable project, stop PostgreSQL:

```sh
docker compose -p "$S05_PROJECT" -f compose.yaml -f compose.external.yaml stop postgres
```

Request `/api/v1/telemetry/latest`. Record the HTTP 503 response and the safe error body, without exposing connection details. Restore PostgreSQL and wait for health:

```sh
docker compose -p "$S05_PROJECT" -f compose.yaml -f compose.external.yaml start postgres
docker compose -p "$S05_PROJECT" -f compose.yaml -f compose.external.yaml ps
```

Query the same event ID again and record whether it is readable after recovery.

### Run-scoped reset

Only after evidence is captured, remove the disposable test project and its own volume:

```sh
docker compose -p "$S05_PROJECT" -f compose.yaml -f compose.external.yaml down --volumes --remove-orphans
```

This command is scoped to the unique `S05_PROJECT`; never use `down --volumes` against the ordinary team project. Keep the run ID, observer output, queries and screenshots associated with that run.

### S05-C30 · Stopwatch cost comparison

Use the same operator, task presentation and stopwatch rules for both runs. Present: “CAR-01 and CAR-02 request CHARGER-01 for 10:00 UTC. CAR-01 confirms first. Which reservation is confirmed and which is rejected?” Start timing when the task is shown and stop when the operator gives both correct results. Record manual seconds, prototype seconds and `prototype - manual`. A negative difference means the prototype was faster; a positive difference means it was slower.

The prototype supports reservation conflict handling and
filtered SQL lookup. The measured C30 results are recorded
below. Annual savings and payback remain unknown.

### Release checks

From a Git checkout on the W5/W6 branch, install the declared dependencies and run the example validation, actual evidence validation and project checks:

```sh
python tools/project.py install
python tools/validate.py --examples
python tools/validate.py
python tools/project.py check
```

The actual evidence validation is expected to remain blocked until all five students have added their own AI-use and reflection files and the reflections have been reviewed and attested by their authors. The runtime build also needs the required live checks and a successful GitHub Actions run.

Before merge, every member must provide their own `evidence/ai-use/<student-id>.yml` and `evidence/individual-reflections/<student-id>.yml`. The final build workflow runs the isolated runtime probes and generates `evidence/run.yml`, `evidence/runtime.yml` and `evidence/tests.yml`; the ZIP is only ready after that workflow succeeds.


### W5/W6 observed verification results

- Local MQTT telemetry: one raw and one processed record.
- Mobile dashboard: CAR-01 battery charge displayed at 80%.
- F-01: Duplicate storage prevented.
- F-02: Raw data retained during an injected SQL write failure.
- F-03: Invalid numeric telemetry rejected.
- F-04: Safe HTTP 503 returned during PostgreSQL outage.
- Recovery: Original reading available after database restart.
- Automated tests: 112 passed, 9 skipped, 0 failed.
- External MQTT: Connection attempts failed; external acceptance remains pending.

### C30 measured reservation lookup

The manual booking log and prototype lookup identified
CAR-01 as confirmed and CAR-02 as rejected for CHARGER-01
at 10:00 UTC.

Run the local prototype lookup from the source repository:

    powershell -ExecutionPolicy Bypass -File tools/reservation-lookup.ps1

Alternatively, from the submission ZIP, run the following
against the running stack:

    docker compose exec -T postgres psql -U telemetry -d telemetry -c "SELECT charger_id, car_id, slot_time, status FROM reservations WHERE charger_id='CHARGER-01' AND slot_time='2026-11-25T10:00:00Z' ORDER BY reservation_id;"

The reservation records must be seeded before performing
the lookup.

Results:

- Manual lookup: 7.56 seconds.
- Prototype lookup: 3.16 seconds.
- Difference: -4.40 seconds.
- Observed time reduction: 58.2%.

Only one trial per method was performed. The operator knew
the expected answer. Annual savings and payback remain unknown.

### Actual F-02 fault injection

The recorded local investigation used a temporary CHECK
constraint instead of renaming the processed table.

Inject the failure:

    ALTER TABLE telemetry_events ADD CONSTRAINT f02_test_failure CHECK (event_id <> 's05-failure-02');

Remove the failure:

    ALTER TABLE telemetry_events DROP CONSTRAINT IF EXISTS f02_test_failure;

Publish the separate fresh event after removing the constraint.
The original failed event was not automatically replayed.

