# Running the collection server on its own small machine

One script turns a fresh Ubuntu 22.04 or 24.04 machine into the endpoint the page's Send button talks to. The smallest size any cloud offers is enough.

```bash
# on the machine, with this repo checked out or these two files copied over (deploy/setup.sh and app.py)
sudo ./setup.sh audit-collect.example.com ops@example.com
```

Point the domain's DNS at the machine first: the script requests a certificate for it.

## What you get

- `https://<domain>/submit` accepts the numbers block and nothing else. `/health` answers `ok`.
- Submissions are appended to `/var/lib/praxos-audit/submissions.jsonl`, one line each: the UTC day and the validated numbers.
- nginx limits each address to 6 requests a minute, counted in memory. Its access log is off, and the app is never told the client's address, so no address is written to disk anywhere on the machine.
- A cap of 5,000 accepted submissions a day (`PRAXOS_AUDIT_DAILY_CAP`), so a flood cannot fill the disk.
- Security updates install themselves. The firewall allows SSH, 80 and 443.

## Using what it collects

```bash
scp <machine>:/var/lib/praxos-audit/submissions.jsonl .
praxos-audit --build-cohort submissions.jsonl --out cohort.json
```

## Things to know

- The file is the only copy. Back it up, or pull it down on a schedule.
- With no identifier stored, the same person sending twice counts twice.
- To change what is accepted, change `validate_numbers` in the package, release it, and re-run the script with `PRAXOS_AUDIT_VERSION=<new version>`.
- Run once on a real machine (Ubuntu 24.04 on Azure, December 2026). Later edits to the script have been syntax-checked only.
