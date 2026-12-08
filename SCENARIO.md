# S05 ? Electric Car Management

Scenario ID: S05

At a fleet depot, staff need to finish a charge at the agreed target and spot chargers drawing too much power or running hot. They also need to know who has a charger booked and whether it is safe to release the connector.

Extend a Lesson 11 starter with one reusable car and charger model, charge and power readings, charger temperature and connector state. Simulate charging, power limiting, cooling and connector locking. Include reservation conflicts and charging-session transitions. In `evidence/group-answer.yml`, explain what your chosen starter does with the same input and demonstrate what you added.

Use the seven US codes in the [group-answer record](template/group-answer.schema.yml), and cite the scenario case, requirement and fixture IDs in the [synthetic case matrix](fixtures/scenario-cases.yml).

## User stories and acceptance criteria

Use the [test cases and fixtures](fixtures/scenario-cases.yml) to run the examples from a known state. Record case and event IDs, run namespace, expected and actual results and the relevant raw record, SQL row, dashboard view and logs. Use fresh event IDs except where the case calls for reusing one. Marks apply to the required behaviours.

## US-01 — Read current conditions from a phone

As a fleet charging coordinator, I want to see the latest readings on my phone so that I can decide where to act first.

Trace `S05-C20` ? `S05-R20` ? `S05-X20`.

```gherkin
Scenario: AC-01 S05-C20
  Given a clean SQL store and a battery charge reading of 80%
  When I publish the fixture through the external MQTT broker and observe it on a separate subscriber
  Then one raw record and one processed SQL row match `s05-trace-01`. The phone browser shows the same source event ID, value and unit and any status in the fixture.
```

## US-02 — Keep charging within limits

As a fleet charging coordinator, I want charging to stop at the target and respond to high power or temperature so that I can supervise a session from the desk.

Trace `S05-C01` ? `S05-R01` ? `S05-X01`.

```gherkin
Scenario: AC-02 S05-C01
  Given CAR-01 reaches 80% charge
  When I send a stop command
  Then the switch reports off and charge remains at 80%. SQL and the browser show that reading with its event ID.
```
Trace `S05-C02` ? `S05-R02` ? `S05-X02`.

```gherkin
Scenario: AC-03 S05-C02
  Given the charger draws 8 kW, above the 7 kW limit
  When I send a power-limit command
  Then the controller reports limited and power falls to 7 kW. SQL and the browser show the original 8 kW with its event ID.
```
Trace `S05-C03` ? `S05-R03` ? `S05-X03`.

```gherkin
Scenario: AC-04 S05-C03
  Given the charger reaches 45 °C, above 40 °C
  When I request cooling
  Then the fan reports on and the temperature falls to 42 °C. SQL and the browser show the original 45 °C with its event ID.
```
Trace `S05-C05` ? `S05-R05` ? `S05-X05`.

```gherkin
Scenario: AC-05 S05-C05
  Given the battery reaches 80%
  When the target rule runs
  Then the charging switch turns off.
```
Trace `S05-C06` ? `S05-R06` ? `S05-X06`.

```gherkin
Scenario: AC-06 S05-C06
  Given charging power exceeds 7 kW
  When the power rule runs
  Then the controller limits the draw to 7 kW.
```
Trace `S05-C07` ? `S05-R07` ? `S05-X07`.

```gherkin
Scenario: AC-07 S05-C07
  Given temperature rises above 40 °C
  When the cooling rule runs
  Then the fan switches on.
```

## US-03 — Allocate one charger slot

As a fleet charging coordinator, I want the confirmed reservation to hold its slot so that only one vehicle is assigned the charger at a time.

Trace `S05-C08` ? `S05-R08` ? `S05-X08`.

```gherkin
Scenario: AC-08 S05-C08
  Given CAR-01 has the first confirmed 10:00 UTC reservation for CHARGER-01
  When CAR-02 requests the same slot
  Then the first reservation holds and the second is rejected.
```

## US-04 — Lock and release the connector

As a fleet charging coordinator, I want the connector held while a session is active and released at completion so that its state matches the session.

Trace `S05-C04` ? `S05-R04` ? `S05-X04`.

```gherkin
Scenario: AC-09 S05-C04
  Given CAR-01 is connected and charging
  When I send the connector lock command
  Then the lock reports locked and the connector cannot be removed in the simulation. SQL and the browser show the original connected reading with its event ID.
```
Trace `S05-C09` ? `S05-R09` ? `S05-X09`.

```gherkin
Scenario: AC-10 S05-C09
  Given a connected session is active
  When it transitions to complete
  Then the connector is locked during charging and unlocks after completion.
```

For the rule cases, compare the raw record, reported state, SQL and browser results as applicable. Check that SQL and the browser agree on the source event ID and status. Reset before checking the adjacent condition or boundary.

## US-05 — Confirm the result of a remote command

As a fleet charging coordinator, I want a state report from the device so that I can verify the effect of an accepted command.

Trace `S05-C22` ? `S05-R22` ? `S05-X22`.

```gherkin
Scenario: AC-11 S05-C22
  Given an authorised operator and the simulated device in the fixture
  When I send the stop-charging command for CAR-01 over MQTT
  Then the charging switch reports off and the battery remains at 80%. The separate state report identifies the command it answers.
```

## US-06 — Trace a reading and verify recovery

As a system operator, I want to find where a reading failed so that I can explain what happened and check that service has recovered.

Trace `S05-C21` ? `S05-R21` ? `S05-X21`.

```gherkin
Scenario: AC-12 S05-C21
  Given a reading with a missing required numeric value
  When I publish the malformed fixture
  Then validation rejects it and neither raw storage nor SQL contains the event ID.
```
### F-01 ? Reliability investigation

Trace `S05-C23` ? `S05-R23` ? `S05-X23`.

```gherkin
Scenario: AC-13 S05-C23
  Given an event ID absent from raw storage and SQL
  When I publish the same event twice
  Then there is one raw record and one SQL row. The duplicate is recorded and the effect occurs only once.
```
### F-02 ? Reliability investigation

Trace `S05-C24` ? `S05-R24` ? `S05-X24`.

```gherkin
Scenario: AC-14 S05-C24
  Given a clean run with the failed and follow-up IDs absent from storage
  When I force a SQL write failure for the first event
  Then the accepted raw record remains and its SQL row is absent. After restoring writes, query the failed ID again. Record it as missed unless a documented retry or replay recovers it. Publish a fresh event and verify that it produces one raw record and one SQL row.
```
### F-03 ? Reliability investigation

Trace `S05-C25` ? `S05-R25` ? `S05-X25`.

```gherkin
Scenario: AC-15 S05-C25
  Given a clean run
  When I publish the invalid numeric field
  Then validation records the rejection reason and neither raw storage nor SQL contains the event ID.
```
### F-04 ? Reliability investigation

Trace `S05-C26` ? `S05-R26` ? `S05-X26`.

```gherkin
Scenario: AC-16 S05-C26
  Given a stored reading
  When I interrupt SQL reads
  Then the API returns a safe HTTP 503 and the browser shows a retrieval error. After restoring reads, the same event is readable.
```

Assign the four investigations to different workstreams. Record the trigger, observations, diagnosis, recovery and clean rerun in a GitHub issue or pull request. Capture the relevant MQTT observation, event-ID queries, service status and safe API response. For the failed write, include the write error, restore action, both event IDs and any replay command. Restore services and reset only the synthetic run using the documented seed.

## US-07 — Measure the time saved on a routine check

As a team lead, I want to compare the manual task with the prototype so that I can judge whether the change saves staff time.

Trace `S05-C30` ? `S05-R30` ? `S05-X30`.

```gherkin
Scenario: AC-17 S05-C30
  Given CAR-01 and CAR-02 request CHARGER-01 for 10:00 UTC and CAR-01 confirms first
  When the same operator performs the manual lookup and the prototype lookup under identical conditions
  Then both runs identify CAR-01 as the confirmed reservation and CAR-02 as the rejected request. Time each run from task presentation to the correct answer using the same stopwatch procedure. Record both times in seconds and the prototype time minus the baseline time, even if the prototype is slower.
```

Record the observed results for `S05-R30`, evidence references and each cost input’s source and type in `evidence/cost-benefit.yml`. Record the group’s actual development hours and cite a supplier quote if you deploy paid hardware or hosting. Use YAML `null` for timings and their difference until measured. Leave unsupported annual net savings and payback as `null` and explain which frequency or cost inputs are missing.

## What to document and demonstrate

Trace a synthetic reading through an external MQTT broker, validation, raw storage and processing into Docker-managed SQL, then to the SQL-backed dashboard at a 390 px phone viewport. Demonstrate authorised and denied control. Follow the command, the separately reported state and the simulated effect.

Connect to `test.mosquitto.org:1883` using QoS 1 and UTF-8 JSON with an `event_id` field. Use the namespace `128-354/s05/{run_id}` and client IDs `s05-{run_id}-{role}`. The topic suffixes are `/telemetry/{device_id}`, `/command/{device_id}` and `/state/{device_id}`. Use a separate subscriber to capture topic, timestamp, payload and event ID.

In your project `README.md`, document the simulator CLI command or local HTTP POST for injecting a case and fixture with its device and event IDs. Give read-only queries for the raw payload and timestamp and the processed SQL value, unit, status and timestamp. Identify how to find the same event in the browser and document the command payload, state payload, reset procedure and timeouts. Follow the [student guide](STUDENT-GUIDE.md) for startup, ZIP, Canvas and the controlled session. The [rubric](RUBRIC.md) describes the marks.

Use fictional vehicle, charger and reservation IDs. Keep driver identities and trip history out of public MQTT topics and restrict charging commands to authorised roles. Keep credentials out of files, MQTT payloads and logs. In `evidence/group-answer.yml`, explain data collection, access, retention, deletion, command permissions and PDPA rights. Use safe errors and run-scoped logs. Attribute and verify material WebChat use in your individual `evidence/ai-use/<student-id>.yml`.

## Six workstreams

Each student links their substantive issues, pull requests, commits, reviews or reruns and explains their work in the individual viva.

| Workstream | Handoff | Verification |
| --- | --- | --- |
| W1 · Device and gateway | Reusable simulator publishes typed readings and reports the state of addressed devices. | S05-C01, S05-C23 (F-01 lead) |
| W2 · Ingestion and raw storage | External MQTT subscriber validates readings and stores accepted events under their original IDs. | S05-C02, S05-C24 (F-02 lead) |
| W3 · Processing and SQL | Rules turn accepted raw events into typed results in Docker-managed SQL. | S05-C03, S05-C25 (F-03 lead) |
| W4 · Dashboard and control | The phone-responsive Python dashboard reads SQL and shows permissions, reported state and effect. | S05-C04, S05-C26 (F-04 lead) |
| W5 · Failure and recovery | A runbook makes the four investigations and scoped resets repeatable. | S05-C20, S05-C30 |
| W6 · Reproducibility and cost | Two clean runs, responsible data and AI evidence, the cost comparison and the submitted ZIP. | S05-C20, S05-C30 |


## Test cases and fixtures

The [synthetic case matrix](fixtures/scenario-cases.yml) lists each published requirement, fixture, workstream and expected result. Record your own observed results.
