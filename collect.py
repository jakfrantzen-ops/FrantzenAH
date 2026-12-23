"""Collect hourly WoW Forever AH snapshots from Blizzard's official API.

Targets EU PvP Alliance (ruleset=1, house_id=110) by default using Python
standard library only. Saves gzipped JSON snapshots either to weekly GitHub
Releases (for 24/7 GitHub Actions runs) or to a local directory (--local-dir).

Never prints BLIZZARD_CLIENT_SECRET, OAuth tokens, or GITHUB_TOKEN.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import email.utils
import gzip
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_REGION = "eu"
DEFAULT_NAMESPACE = "dynamic-forever-eu"
DEFAULT_RULESET_ID = 1
DEFAULT_HOUSE_ID = 110
DEFAULT_HOUSE_SLUG = "eu-pvp-a"
RETRY_STATUSES = {429, 500, 502, 503, 504}
RETRY_DELAYS = (5, 15)


def load_dotenv(path: pathlib.Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: int = 120,
    allow_statuses: set[int] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    req_headers = dict(headers or {})
    if method == "GET" and "Accept-Encoding" not in req_headers:
        req_headers["Accept-Encoding"] = "gzip"

    attempt = 0
    while True:
        req = urllib.request.Request(url, data=data, method=method, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                raw = resp.read()
                if method == "GET" and (
                    resp_headers.get("content-encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b"
                ):
                    raw = gzip.decompress(raw)
                return resp.status, resp_headers, raw
        except urllib.error.HTTPError as exc:
            resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            raw = exc.read() if exc.fp else b""
            if raw[:2] == b"\x1f\x8b":
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    pass
            if exc.code in RETRY_STATUSES and attempt < len(RETRY_DELAYS):
                delay = RETRY_DELAYS[attempt]
                attempt += 1
                print(f"HTTP {exc.code} on {method} request; retrying in {delay}s ({attempt}/{len(RETRY_DELAYS)})...")
                time.sleep(delay)
                continue
            if allow_statuses and exc.code in allow_statuses:
                return exc.code, resp_headers, raw
            raise RuntimeError(f"HTTP {exc.code} for {method} {urllib.parse.urlsplit(url).path}: {raw[:300].decode('utf-8', errors='replace')}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt < len(RETRY_DELAYS):
                delay = RETRY_DELAYS[attempt]
                attempt += 1
                print(f"Network error ({type(exc).__name__}); retrying in {delay}s ({attempt}/{len(RETRY_DELAYS)})...")
                time.sleep(delay)
                continue
            raise RuntimeError(f"Network error for {method} {urllib.parse.urlsplit(url).path}: {exc}") from exc


def fetch_blizzard_token(client_id: str, client_secret: str, region: str) -> str:
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
    body = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode("utf-8")
    token_urls = (
        "https://oauth.battle.net/token",
        f"https://{region}.battle.net/oauth/token",
    )
    last_err: Exception | None = None
    for url in token_urls:
        try:
            _, _, raw = http_request(
                url,
                method="POST",
                headers={
                    "Authorization": f"Basic {basic}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data=body,
                timeout=30,
            )
            payload = json.loads(raw.decode("utf-8"))
            token = payload.get("access_token")
            if not token:
                raise RuntimeError(f"OAuth response from {url} lacked access_token")
            print(f"Authenticated with Blizzard OAuth ({url}, expires_in={payload.get('expires_in')}s).")
            return token
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            print(f"OAuth attempt via {url} failed ({type(exc).__name__}); trying fallback...")
    raise RuntimeError(f"Failed to obtain Blizzard OAuth token: {last_err}")


def parse_last_modified(header_val: str | None) -> dt.datetime:
    if header_val:
        try:
            parsed = email.utils.parsedate_to_datetime(header_val)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            return parsed.astimezone(dt.timezone.utc)
        except Exception:  # noqa: BLE001
            pass
    return dt.datetime.now(dt.timezone.utc)


def gh_headers(token: str, accept: str = "application/vnd.github+json") -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "forever-ah-collector/1.0",
    }


def ensure_github_release(repo: str, token: str, tag: str) -> dict:
    url = f"https://api.github.com/repos/{repo}/releases/tags/{urllib.parse.quote(tag)}"
    status, _, raw = http_request(url, headers=gh_headers(token), allow_statuses={404}, timeout=30)
    if status == 200:
        return json.loads(raw.decode("utf-8"))
    create_url = f"https://api.github.com/repos/{repo}/releases"
    payload = json.dumps(
        {
            "tag_name": tag,
            "name": f"WoW Forever AH Scans ({tag})",
            "body": "Automated hourly EU PvP Alliance AH snapshots.",
            "draft": False,
            "prerelease": False,
        }
    ).encode("utf-8")
    _, _, created = http_request(
        create_url,
        method="POST",
        headers={**gh_headers(token), "Content-Type": "application/json"},
        data=payload,
        timeout=30,
    )
    print(f"Created GitHub release {tag}.")
    return json.loads(created.decode("utf-8"))


def upload_github_asset(release: dict, token: str, asset_name: str, gz_bytes: bytes) -> None:
    upload_base = re.sub(r"\{[^}]*\}$", "", release["upload_url"])
    upload_url = f"{upload_base}?name={urllib.parse.quote(asset_name)}"
    http_request(
        upload_url,
        method="POST",
        headers={**gh_headers(token), "Content-Type": "application/gzip"},
        data=gz_bytes,
        timeout=180,
    )


def fetch_endpoint(url: str, token: str) -> tuple[dt.datetime, str | None, int, bytes]:
    _, headers, raw = http_request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        },
        timeout=120,
    )
    data = json.loads(raw.decode("utf-8"))
    aucts = data.get("auctions") or []
    lm_header = headers.get("last-modified")
    lm_dt = parse_last_modified(lm_header)
    gz_bytes = gzip.compress(raw, compresslevel=6)
    return lm_dt, lm_header, len(aucts), gz_bytes


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect hourly WoW Forever AH snapshots.")
    parser.add_argument("--local-dir", type=pathlib.Path, default=None, help="Save snapshots locally instead of GitHub Releases.")
    parser.add_argument("--env-file", type=pathlib.Path, default=None, help="Optional .env file to load before reading environment variables.")
    parser.add_argument("--no-gear", action="store_true", help="Skip gear dump and fetch commodities only.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.env_file is not None:
        load_dotenv(args.env_file)

    client_id = os.environ.get("BLIZZARD_CLIENT_ID", "").strip()
    client_secret = os.environ.get("BLIZZARD_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        print("Error: BLIZZARD_CLIENT_ID and BLIZZARD_CLIENT_SECRET must be set.")
        sys.exit(1)

    region = os.environ.get("REGION", DEFAULT_REGION).strip() or DEFAULT_REGION
    namespace = os.environ.get("NAMESPACE", DEFAULT_NAMESPACE).strip() or DEFAULT_NAMESPACE
    ruleset_id = int(os.environ.get("RULESET_ID", str(DEFAULT_RULESET_ID)))
    house_id = int(os.environ.get("HOUSE_ID", str(DEFAULT_HOUSE_ID)))
    house_slug = os.environ.get("HOUSE_SLUG", DEFAULT_HOUSE_SLUG).strip() or DEFAULT_HOUSE_SLUG
    include_gear = (not args.no_gear) and os.environ.get("INCLUDE_GEAR", "1").strip().lower() not in {"0", "false", "no"}

    local_dir: pathlib.Path | None = args.local_dir
    gh_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    if local_dir is None and (not gh_repo or not gh_token):
        print("Error: GITHUB_REPOSITORY and GITHUB_TOKEN are required when --local-dir is not specified.")
        sys.exit(1)

    base = f"https://{region}.api.blizzard.com/data/wow/ruleset/{ruleset_id}/auctions/{house_id}"
    targets: list[tuple[str, str]] = [("comm", f"{base}/commodities?namespace={namespace}")]
    if include_gear:
        targets.append(("gear", f"{base}?namespace={namespace}"))

    blizz_token = fetch_blizzard_token(client_id, client_secret, region)
    release_cache: dict[str, tuple[dict, set[str]]] = {}

    now_utc = dt.datetime.now(dt.timezone.utc)
    manifest: dict = {
        "house_slug": house_slug,
        "region": region,
        "namespace": namespace,
        "ruleset_id": ruleset_id,
        "house_id": house_id,
        "updated_utc_day": now_utc.strftime("%Y-%m-%d"),
    }

    for kind, url in targets:
        lm_dt, lm_header, count, gz_bytes = fetch_endpoint(url, blizz_token)
        iso_year, iso_week, _ = lm_dt.isocalendar()
        release_tag = f"scans-{iso_year}-W{iso_week:02d}"
        ts_str = lm_dt.strftime("%Y-%m-%dT%H%M%SZ")
        asset_name = f"{house_slug}_{ts_str}_{kind}.json.gz"
        uploaded = False

        if local_dir is not None:
            dest_dir = local_dir / release_tag
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest_path = dest_dir / asset_name
            if dest_path.exists():
                print(f"[{kind}] {asset_name} already exists, skipping (count={count}, gz={len(gz_bytes)/1024:.0f}KB).")
            else:
                tmp_path = dest_path.with_suffix(dest_path.suffix + ".tmp")
                tmp_path.write_bytes(gz_bytes)
                os.replace(tmp_path, dest_path)
                uploaded = True
                print(f"[{kind}] saved {dest_path} (count={count}, gz={len(gz_bytes)/1024:.0f}KB, LM={lm_header}).")
        else:
            if release_tag not in release_cache:
                rel = ensure_github_release(gh_repo, gh_token, release_tag)
                existing = {a["name"] for a in rel.get("assets") or []}
                release_cache[release_tag] = (rel, existing)
            rel, existing = release_cache[release_tag]
            if asset_name in existing:
                print(f"[{kind}] {asset_name} already exists, skipping (count={count}, gz={len(gz_bytes)/1024:.0f}KB).")
            else:
                upload_github_asset(rel, gh_token, asset_name, gz_bytes)
                existing.add(asset_name)
                uploaded = True
                print(f"[{kind}] uploaded {asset_name} to {release_tag} (count={count}, gz={len(gz_bytes)/1024:.0f}KB, LM={lm_header}).")

        manifest[kind] = {
            "last_modified": lm_header or lm_dt.strftime("%a, %d %b %Y %H:%M:%S GMT"),
            "timestamp": ts_str,
            "asset": asset_name,
            "release": release_tag,
            "count": count,
            "gz_bytes": len(gz_bytes),
            "uploaded": uploaded,
        }

    latest_path = (local_dir / "latest.json") if local_dir is not None else pathlib.Path("latest.json")
    latest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {latest_path}.")


if __name__ == "__main__":
    main()
