"""Rehearse fictional service identity rollover without touching trust stores."""
import argparse
from collections import deque
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

NAME = re.compile(r"[a-z][a-z0-9-]{0,63}")
ISO = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:Z|[+-]\d\d:\d\d)")


def shape(value, fields):
    if not isinstance(value, dict) or set(value) != set(fields.split()):
        raise ValueError(f"expected fields: {fields}")


def name(value):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError(f"invalid fictional label: {value!r}")
    return value


def collection(value):
    if not isinstance(value, list):
        raise ValueError("expected label array")
    mapped = list(map(name, value))
    if len(set(mapped)) != len(mapped):
        raise ValueError("duplicate label")
    return set(mapped)


def stamp(value):
    if not isinstance(value, str) or not ISO.fullmatch(value):
        raise ValueError("explicit-offset timestamp required")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def parse(data):
    shape(data, "start end graph services clients planned emergency")
    start, end = stamp(data["start"]), stamp(data["end"])
    if end <= start:
        raise ValueError("end must follow start")
    graph, services, clients = data["graph"], data["services"], data["clients"]
    if not all(isinstance(row, dict) and row for row in (graph, services, clients)):
        raise ValueError("graph, services and clients must be nonempty objects")
    for node, targets in graph.items():
        if collection(targets) - graph.keys():
            raise ValueError(f"unknown graph target for {node}")
        name(node)
    identities = {}
    active = set()
    for service, row in services.items():
        name(service)
        shape(row, "identities initial")
        initial = collection(row["initial"])
        if not isinstance(row["identities"], dict) or not row["identities"] or initial - row["identities"].keys():
            raise ValueError(f"{service}: invalid catalog or initial identities")
        for identity, meta in row["identities"].items():
            name(identity)
            shape(meta, "anchor cutoff")
            anchor, cutoff = name(meta["anchor"]), stamp(meta["cutoff"])
            if anchor not in graph or (identity in initial and cutoff <= start):
                raise ValueError(f"{service}/{identity}: invalid anchor or elapsed cutoff")
            identities[(service, identity)] = (anchor, cutoff)
        active.update((service, identity) for identity in initial)
    for client, row in clients.items():
        name(client)
        shape(row, "node requires")
        if name(row["node"]) not in graph or not collection(row["requires"]) or set(row["requires"]) - services.keys():
            raise ValueError(f"{client}: missing node or unknown/empty service requirements")
    events = []
    for category in ("planned", "emergency"):
        if not isinstance(data[category], list):
            raise ValueError(f"{category} must be an event array")
        previous = start
        for row in data[category]:
            shape(row, "at action service identity")
            at = stamp(row["at"])
            key = name(row["service"]), name(row["identity"])
            if not previous <= at <= end or at == start:
                raise ValueError(f"{category}: events must be ordered and after start through end")
            if key not in identities:
                raise ValueError(f"{category}: unknown service identity")
            allowed = ("activate", "retire") if category == "planned" else ("revoke",)
            if row["action"] not in allowed:
                raise ValueError(f"{category}: invalid action")
            events.append((category, at, row["action"], key))
            previous = at
    return start, end, graph, clients, identities, active, events


def routes(graph, start):
    """Find a deterministic shortest route to every reachable node."""
    queue = deque([start])
    paths = {start: [start]}
    while queue:
        node = queue.popleft()
        for neighbor in sorted(graph[node]):
            if neighbor not in paths:
                paths[neighbor] = [*paths[node], neighbor]
                queue.append(neighbor)
    return paths


def coverage(active, clients, identities, route_cache):
    paths, gaps = [], []
    for client, row in sorted(clients.items()):
        available = route_cache[row["node"]]
        for service in sorted(row["requires"]):
            eligible = [(ident, available[anchor]) for owner, ident in active if owner == service
                        for anchor, _ in [identities[owner, ident]] if anchor in available]
            if not eligible:
                gaps.append({"client": client, "service": service})
                continue
            identity, path = min(eligible, key=lambda item: (len(item[1]), item[0], item[1]))
            paths.append({"client": client, "service": service, "identity": identity, "path": path})
    return {"paths": paths, "gaps": gaps}


def run_timeline(model, emergency=False):
    start, end, graph, clients, identities, baseline, events = model
    by_time = {}
    for category, at, action, key in events:
        if category == "planned" or emergency:
            by_time.setdefault(at, []).append((category, action, key))
    cutoffs = {}
    for key, (_, cutoff) in identities.items():
        if start < cutoff <= end:
            cutoffs.setdefault(cutoff, set()).add(key)
    moments = sorted({start, end, *by_time, *cutoffs})
    route_cache = {node: routes(graph, node) for node in {row["node"] for row in clients.values()}}
    states, revoked = set(baseline), set()
    timeline, last_full = [], None
    for now in moments:
        notes = []
        for key in sorted(cutoffs.get(now, set())):
            if key in states:
                states.remove(key)
                notes.append({"action": "cutoff", "service": key[0], "identity": key[1]})
        # Process planned entries in listed order, then emergency revocations at each instant.
        for category, action, key in by_time.get(now, []):
            if action == "activate":
                if now >= identities[key][1] or key in states:
                    raise ValueError(f"cannot activate {key[0]}/{key[1]}: active or cut off")
                if key not in revoked:
                    states.add(key)
                else:
                    action = "activation-blocked-by-revocation"
            elif action == "retire":
                if key not in states and (not emergency or key not in revoked):
                    raise ValueError(f"cannot retire inactive {key[0]}/{key[1]}")
                states.discard(key)
            else:
                if key in revoked:
                    raise ValueError(f"repeated emergency revocation for {key[0]}/{key[1]}")
                revoked.add(key)
                states.discard(key)
            notes.append({"action": action, "service": key[0], "identity": key[1]})
        record = {"at": now.isoformat(), "changes": notes, **coverage(states, clients, identities, route_cache)}
        if record["gaps"] and last_full is not None:
            then, known_good = last_full
            candidate = {key for key in known_good - revoked if identities[key][1] > now}
            checked = coverage(candidate, clients, identities, route_cache)
            record["rollback_preview"] = {"prior_healthy_at": then.isoformat(), "gaps": checked["gaps"],
                "would_restore_all_paths": not checked["gaps"],
                "excluded_by_cutoff_or_revocation": [list(key) for key in sorted(known_good - candidate)]}
        elif not record["gaps"]:
            last_full = (now, set(states))
        timeline.append(record)
    gap_intervals = []
    for index, row in enumerate(timeline):
        if row["gaps"]:
            until = timeline[index + 1]["at"] if index + 1 < len(timeline) else None
            gap_intervals.append({"from": row["at"], "until": until, "affected": row["gaps"]})
    return {"all_clients_covered": not gap_intervals, "gap_intervals": gap_intervals, "timeline": timeline}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("schedule")
    p.add_argument("--include-emergency", action="store_true")
    p.add_argument("--fail-on-gap", action="store_true")
    args = p.parse_args()
    try:
        data = json.loads(Path(args.schedule).read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
        model = parse(data)
        output = {"planned": run_timeline(model)}
        if args.include_emergency:
            output["emergency"] = run_timeline(model, emergency=True)
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        print(f"Cannot rehearse rotation: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(output, indent=2, sort_keys=True))
    return int(args.fail_on_gap and not all(row["all_clients_covered"] for row in output.values()))


if __name__ == "__main__":
    sys.exit(main())
