#!/usr/bin/env python3
"""Single-host durable video indexing supervisor. No paid infrastructure.

The operator explicitly chooses a private production DSN file. The DSN is not
passed to crawler subprocesses, logs, command-line arguments or environment.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import stat
import time
from urllib.parse import urlsplit, parse_qsl

from discover_video_publishers import atomic_write
from video_lifecycle import lifecycle

PRODUCTION_HOST = "ep-delicate-wind-bdusvfe1.c-8.us-east-2.aws.neon.tech"


def production_dsn(path):
    # Reject symlinks and group/world-accessible files.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "r", encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            raise ValueError("private owner-only DSN file required")
        value = stream.read(8193).strip()
    if len(value) > 8192:
        raise ValueError("invalid DSN length")
    try:
        parsed = urlsplit(value)
        options = parse_qsl(parsed.query, keep_blank_values=True)
        if (parsed.scheme not in {"postgres", "postgresql"} or
                parsed.hostname != PRODUCTION_HOST or parsed.port not in (None, 5432)
                or not parsed.username or not parsed.password or not parsed.path.strip("/")
                or parsed.fragment or len(dict(options)) != len(options)
                or any(k not in {"sslmode", "channel_binding"} for k, _ in options)
                or dict(options).get("sslmode") not in {"require", "verify-ca", "verify-full"}):
            raise ValueError()
    except ValueError:
        raise ValueError("expected direct production Neon DSN with TLS") from None
    return value


def supervise(binary, data, work, hosts, candidates, dsn_file, *,
              interval=1800, archive_parquet=(), once=False, lightweight_cdx=None,
              pages=150, seconds=300, backlog_delay=60, wat=False, federated=True,
              run=lifecycle, sleep=time.sleep, clock=time.time):
    if (not 900 <= interval <= 86400 or len(archive_parquet)>16 or
            not 1<=pages<=1000 or not 1<=seconds<=3600 or not 60<=backlog_delay<=interval):
        raise ValueError("invalid worker budget")
    data, work = Path(data).resolve(), Path(work).resolve()
    if data == work or data in work.parents:
        raise ValueError("work must be outside crawler data")
    work.mkdir(parents=True, exist_ok=True)
    status = work / "worker-status.json"
    with (work / ".worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous = json.loads(status.read_text()) if status.exists() else {}
        sequence = int(previous.get("sequence", 0))
        failures = int(previous.get("failures", 0))
        due = float(previous.get("next_due", 0))
        while not once and due > clock():
            sleep(min(due-clock(),21600))
        while True:
            selected = [archive_parquet[sequence % len(archive_parquet)]] if archive_parquet else []
            sequence += 1
            try:
                dsn = production_dsn(dsn_file) if dsn_file is not None else None
                result = run(binary, data, work, hosts, candidates, cycles=1,
                             interval=interval, pages=pages, seconds=seconds, max_maps=2,
                             dsn=dsn, auto_discover=True, archive_parquet=selected, federated=federated,
                             lightweight_cdx=lightweight_cdx, wat=wat)
                failures = 0
                delay = interval
                record = {"status":"ok", "publication":bool(result.get("database_applied")),
                          "eligible":result.get("eligible"),
                          "exported_records":result.get("exported_records"),
                          "exported_shards":result.get("exported_shards"),
                          "seed_acknowledgements":result.get("seed_acknowledgements"),
                          "frontier":result.get("frontier"),
                          "wat_candidates":result.get("wat_candidates"),
                          "wat_acknowledged":result.get("wat_acknowledged")}
                # Drain a productive backlog without waiting through a full
                # discovery interval. Per-origin schedules remain authoritative.
                frontier=record["frontier"] or {}
                prior=previous.get("frontier") or {}
                progress=(frontier.get("done",0)>prior.get("done",0) or
                          frontier.get("failed",0)>prior.get("failed",0) or
                          frontier.get("pending",0)<prior.get("pending",0) or
                          (not prior and (record["seed_acknowledgements"] or 0)>0))
                # Repeated acknowledgements can refer to already known seeds;
                # they alone must not keep a stalled worker in fast mode.
                if frontier.get("ready",0)>0 and progress:
                    delay=backlog_delay
                record["next_reason"]="ready_backlog" if delay==backlog_delay else "normal_interval"
            except Exception as exc:
                failures += 1
                delay = max(interval, min(21600, 900 * 2**min(failures,5)))
                record = {"status":"error","error_type":type(exc).__name__}
            record.update(sequence=sequence, failures=failures, next_due=int(clock()+delay))
            previous=record
            atomic_write(status, json.dumps(record).encode())
            print(json.dumps(record), flush=True)
            if once:
                return record
            sleep(delay)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary",type=Path,required=True)
    p.add_argument("--data",type=Path,required=True)
    p.add_argument("--work",type=Path,required=True)
    p.add_argument("--approved-hosts",type=Path,help="optional initial publisher seed file")
    p.add_argument("--candidates",type=Path,action="append",default=[])
    p.add_argument("--archive-parquet",type=Path,action="append",default=[])
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--production-dsn-file",type=Path)
    mode.add_argument("--local-only",action="store_true",help="index locally without database publication")
    p.add_argument("--wat",action=argparse.BooleanOptionalAction,default=True,help="independent WAT discovery (enabled by default)")
    p.add_argument("--no-federated",action="store_true",help="disable optional federated catalogue and topic discovery")
    p.add_argument("--lightweight-cdx",help="optional public CDX sampling: latest or collection ID")
    p.add_argument("--interval",type=int,default=1800)
    p.add_argument("--pages",type=int,default=150)
    p.add_argument("--seconds",type=int,default=300)
    p.add_argument("--backlog-delay",type=int,default=60)
    p.add_argument("--once",action="store_true")
    a=p.parse_args()
    if len(a.candidates)>8: p.error("at most eight candidate files")
    result=supervise(a.binary,a.data,a.work,a.approved_hosts,a.candidates,
                     a.production_dsn_file,interval=a.interval,
                     archive_parquet=a.archive_parquet,once=a.once,lightweight_cdx=a.lightweight_cdx,
                     pages=a.pages,seconds=a.seconds,backlog_delay=a.backlog_delay,
                     wat=a.wat,federated=not a.no_federated)
    if a.once and result["status"]!="ok":
        raise SystemExit(1)

if __name__=="__main__":
    main()
