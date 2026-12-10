#!/usr/bin/env python3
"""
IT Health Check - automates routine infrastructure checks.

Checks, driven by a JSON config file:
  1. Host reachability (ping)
  2. Service ports (TCP connect)
  3. HTTP status of web endpoints (expected status code, response time)
  4. Local disk usage against a threshold

Writes a timestamped JSON report plus a log file, and exits non-zero if any
check fails, so it can run unattended from cron / Task Scheduler.
Optional email alert via SMTP settings in environment variables.
"""
import argparse
import json
import logging
import os
import platform
import shutil
import smtplib
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from email.message import EmailMessage

log = logging.getLogger("health_check")


def ping(host: str, timeout: int = 2) -> bool:
    """Return True if the host answers one ICMP echo request."""
    flag = "-n" if platform.system().lower() == "windows" else "-c"
    cmd = ["ping", flag, "1", host]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout + 3)
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        log.debug("ping failed for %s: %s", host, exc)
        return False


def port_open(host: str, port: int, timeout: float = 3.0) -> bool:
    """Return True if a TCP connection to host:port succeeds."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def http_check(url: str, expected_status: int = 200, timeout: float = 5.0) -> dict:
    """GET a URL and compare the HTTP status code with the expected one.

    A TCP port check only proves something is listening; this proves the
    application actually answers correctly (e.g. 200, not 500 or 404).
    """
    result = {"url": url, "expected": expected_status, "status": None,
              "ms": None, "error": None, "ok": False}
    request = urllib.request.Request(url, headers={"User-Agent": "it-health-check/1.0"})
    start = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result["status"] = response.status
    except urllib.error.HTTPError as exc:   # server answered with 4xx/5xx
        result["status"] = exc.code
    except (urllib.error.URLError, OSError) as exc:  # refused, DNS, timeout
        result["error"] = str(getattr(exc, "reason", exc))
        return result
    result["ms"] = round((time.monotonic() - start) * 1000)
    result["ok"] = result["status"] == expected_status
    return result


def disk_check(path: str, threshold_pct: int) -> dict:
    """Report disk usage for a path and flag it if above the threshold."""
    usage = shutil.disk_usage(path)
    used_pct = round(usage.used / usage.total * 100, 1)
    return {
        "path": path,
        "used_pct": used_pct,
        "free_gb": round(usage.free / 1024**3, 1),
        "ok": used_pct < threshold_pct,
    }


def run_checks(config: dict, disk_threshold: int) -> dict:
    results = {"timestamp": datetime.now().isoformat(timespec="seconds"),
               "hosts": [], "http": [], "disks": []}

    for host in config.get("hosts", []):
        name, addr = host["name"], host["address"]
        # Many cloud hosts (e.g. AWS) block ICMP by default, so ping is optional.
        check_ping = host.get("check_ping", True)
        reachable = ping(addr) if check_ping else None
        ports = {str(p): port_open(addr, p) for p in host.get("ports", [])}
        ok = (reachable is not False) and all(ports.values())
        results["hosts"].append(
            {"name": name, "address": addr, "ping": reachable,
             "ports": ports, "ok": ok})
        log.info("%-20s ping=%-5s ports=%s -> %s",
                 name, reachable, ports, "OK" if ok else "FAIL")

    for check in config.get("http_checks", []):
        h = http_check(check["url"], check.get("expected_status", 200),
                       check.get("timeout", 5.0))
        h["name"] = check.get("name", check["url"])
        results["http"].append(h)
        detail = f"status={h['status']} ({h['ms']} ms)" if h["error"] is None \
            else f"error={h['error']}"
        log.info("http %-15s %s expected=%s -> %s",
                 h["name"], detail, h["expected"], "OK" if h["ok"] else "FAIL")

    for path in config.get("disk_paths", ["/"]):
        d = disk_check(path, disk_threshold)
        results["disks"].append(d)
        log.info("disk %-15s %5.1f%% used, %5.1f GB free -> %s",
                 d["path"], d["used_pct"], d["free_gb"],
                 "OK" if d["ok"] else "FAIL")

    failures = [h["name"] for h in results["hosts"] if not h["ok"]]
    failures += [h["name"] for h in results["http"] if not h["ok"]]
    failures += [d["path"] for d in results["disks"] if not d["ok"]]
    results["failures"] = failures
    return results


def send_alert(results: dict) -> None:
    """Email a summary if SMTP_* environment variables are set."""
    required = ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "ALERT_TO")
    if not all(os.getenv(k) for k in required):
        log.info("SMTP not configured; skipping email alert.")
        return
    msg = EmailMessage()
    msg["Subject"] = f"[ALERT] {len(results['failures'])} health check failure(s)"
    msg["From"] = os.environ["SMTP_USER"]
    msg["To"] = os.environ["ALERT_TO"]
    msg.set_content("Failed checks:\n- " + "\n- ".join(results["failures"]))
    with smtplib.SMTP_SSL(os.environ["SMTP_HOST"],
                          int(os.getenv("SMTP_PORT", "465"))) as smtp:
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(msg)
    log.info("Alert email sent to %s", os.environ["ALERT_TO"])


def main() -> int:
    parser = argparse.ArgumentParser(description="Run IT infrastructure health checks.")
    parser.add_argument("-c", "--config", default="config.json",
                        help="path to JSON config (default: config.json)")
    parser.add_argument("-o", "--output-dir", default="reports",
                        help="directory for JSON reports and logs")
    parser.add_argument("-t", "--disk-threshold", type=int, default=85,
                        help="disk usage %% that counts as a failure (default: 85)")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(),
                  logging.FileHandler(os.path.join(args.output_dir, "health_check.log"))],
    )

    try:
        with open(args.config) as f:
            config = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        log.error("Could not load config %s: %s", args.config, exc)
        return 2

    results = run_checks(config, args.disk_threshold)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = os.path.join(args.output_dir, f"report_{stamp}.json")
    with open(report_path, "w") as f:
        json.dump(results, f, indent=2)
    log.info("Report written to %s", report_path)

    if results["failures"]:
        log.warning("FAILED: %s", ", ".join(results["failures"]))
        send_alert(results)
        return 1
    log.info("All checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
