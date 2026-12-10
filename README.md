# IT Health Check

A small Python automation that replaces manual "is everything up?" checks. It reads a JSON
config, tests hosts and services, checks disk space, writes a timestamped JSON report, and
exits non-zero on failure so schedulers and monitoring can react.

**Stdlib only. No dependencies. Python 3.8+.**

## What it checks
- **Host reachability** via ping (optional per host, since many cloud hosts block ICMP)
- **Service ports** via TCP connect (SSH, HTTP, DNS, databases, etc.)
- **HTTP status** of web endpoints: expected status code and response time, so a web server that is up but returning errors is caught (a port check alone would pass)
- **Local disk usage** against a configurable threshold
- **Alerting:** optional email via SMTP environment variables

## Usage
```bash
python3 health_check.py                       # uses ./config.json
python3 health_check.py -c prod.json -t 90    # custom config, 90% disk threshold
python3 health_check.py -v                    # debug output
```

| Exit code | Meaning |
|---|---|
| 0 | all checks passed |
| 1 | one or more checks failed |
| 2 | config could not be loaded |

## Config
Copy the example and edit it for your own hosts:
```bash
cp config.example.json config.json
```
`config.json` is git-ignored so your real addresses stay private.
```json
{
  "hosts": [
    {"name": "web-01", "address": "10.0.0.5", "ports": [22, 443]},
    {"name": "my-ec2", "address": "203.0.113.10", "ports": [22], "check_ping": false}
  ],
  "http_checks": [
    {"name": "website", "url": "http://203.0.113.10/", "expected_status": 200, "timeout": 5}
  ],
  "disk_paths": ["/", "/var"]
}
```

## Email alerts (optional)
```bash
export SMTP_HOST=smtp.gmail.com SMTP_USER=you@example.com
export SMTP_PASSWORD=app-password ALERT_TO=ops@example.com
```
Use an app password, never your real account password, and never commit credentials.

## Schedule it
**Linux (cron, daily at 05:00 UTC):**
```
0 5 * * * cd /home/ubuntu/it-health-check && /usr/bin/python3 health_check.py >> cron.out 2>&1
```
Note: cron servers usually run in UTC. Adjust the hour for your timezone.

**Windows:** Task Scheduler, action `python.exe health_check.py`, trigger daily.

## Sample output
```
INFO my-ec2        ping=None  ports={'9999': False} -> FAIL
INFO http website  status=200 (28 ms) expected=200 -> OK
INFO disk /        30.5% used,   4.6 GB free -> OK
INFO Report written to reports/report_20261103_131237.json
WARNING FAILED: my-ec2
```

## Tested on
Ubuntu on an AWS EC2 `t3.micro` instance, Python 3, scheduled with cron.

## Output
Each run writes `reports/report_YYYYMMDD_HHMMSS.json` and appends to `reports/health_check.log`.

## Ideas for extending it
- Alert on slow responses (e.g. over 2000 ms)
- Check remote disk usage over SSH (paramiko)
- Post results to Slack/Teams via webhook (requests)
- Query AWS with boto3 to check instance state
