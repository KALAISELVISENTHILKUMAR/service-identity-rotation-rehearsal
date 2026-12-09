# Service Identity Rotation Rehearsal

Check fictional client-to-service trust continuity before a planned token/certificate identity rollover. Unlike build provenance verification, this asks whether client requirements remain reachable throughout an operational change. It never opens credentials, generates keys, reads trust stores, or contacts any service.

## Run the demo

Python 3.10+, standard library only:

```sh
python rehearsal.py schedule.json --fail-on-gap
python rehearsal.py schedule.json --include-emergency --fail-on-gap
python -m unittest -v
```

The planned overlap keeps both clients connected to checkout. With an emergency revocation at 10:05 UTC, both lose their checkout path until the replacement activates at 10:10. The worker's separate metrics path stays available. The last healthy checkout identity cannot be used as rollback evidence because it was revoked.

A valid evaluation returns 0 by default. `--fail-on-gap` returns 1 on a gap in any selected timeline. Invalid input returns 2 and no JSON.

## Model and evidence

- The directed graph models which fictional client/trust nodes can reach which anchor labels. A client may require multiple services. An active identity provides evidence only if the client has a path to that identity's anchor.
- Start/end, event times, and hard identity cutoffs must be explicit-offset timestamps. Coverage is evaluated at every state-transition boundary; between boundaries the graph and active identities are constant by definition. At the same instant, hard cutoffs run first, then planned events in order, then emergency events. Each instant is atomic; no intra-instant propagation gap is modeled.
- Planned events can activate or retire. With the emergency flag, the independent second timeline overlays irreversible fictional revocations; it never allows reactivation of a revoked identity. A reported interval ending null indicates a gap at the last observed instant, not indefinite future outage.
- For each reachable requirement, the report shows one deterministic shortest path and the selected identity. At a gap, the rollback preview recomputes paths from the last healthy state, excluding any identities now cut off or revoked. A positive preview is only evidence inside the model; validate any real rollback outside this tool.

## Limits

An edge represents an assumption, not cryptographic validation. The static graph and instantaneous transitions do not model cache TTL, clocks, rollout lag, policies, mutual authentication, or outage telemetry. No production or actual identity claims. Synthetic example, AI-assisted implementation, tested locally.

## Continuous local gate

Versioned abstract rotation schedules can be evaluated by one long-running subprocess. Send one UTF-8 JSON
object per line: `{"request_id":"run-1","model":{...}}`. The model is the same
object accepted by the original file CLI. A record is limited to 128 KiB
including its newline; IDs allow 1–64 ASCII letters, digits, dots, underscores,
or hyphens. Duplicate keys and non-finite JSON numbers are rejected.

```sh
python3 -c 'import json; print(json.dumps(dict(request_id="run-1",model=json.load(open("schedule.json")))))' | python3 stream.py --include-emergency
python3 -m unittest discover -v
```

Each line produces one flushed JSON response with its request ID (when readable)
and `pass`, `block`, or `invalid`. Successful evaluations include the full
evidence report and a canonical SHA-256 model fingerprint for correlating a
decision to its input. This fingerprint is neither a signature nor a release
approval. Read each response before deciding whether to proceed. Once the
producer closes stdin, the exit status is 2 for any invalid record or no input,
1 if there were blocks but no invalid records, otherwise 0. The process is
stateless between requests; use unique IDs in the caller. No files are written,
no system settings are changed, and no credentials or external endpoints are
needed. For automation apply a caller timeout, read stdout continuously, and
keep the declaration and the emitted evidence together. The live pipe integration test uses POSIX select; on Windows run the test suite in WSL. Do not expose the gate
as an anonymous network service.

**Interview demo:** Compare the planned rotation with an emergency revocation using the same schedule. Coverage is modeled from topology and abstract labels; do not send credential material. Deadlines come from the schedule, not a wall-clock monitor.
