# Rigzy — AWS deployment report (P13)

Date: 2026-12-14
Region: us-east-1
Deployment commit: `a15331f5a7e5a421560e87c76b37bf4929c98022` (`a15331f`)
Branch: `main` (Azeru548/rigzy, public clone over HTTPS)

Backend is deployed and verified. No ingestion cycle was requested. No application code,
Dockerfile, `start.sh` or `fly.toml` change was made. Nothing was committed or pushed.

The API is now served over HTTPS at `https://api.kennedyazeru.space` by Caddy with a
Let's Encrypt certificate (§11).

---

## 1. Public API

| Item | Value |
| --- | --- |
| Public API base URL | **`https://api.kennedyazeru.space`** |
| Health check | `https://api.kennedyazeru.space/healthz` → **HTTP 200** |
| Ingestion health | `https://api.kennedyazeru.space/health/ingestion` → **HTTP 503** (`failing`, expected: no ingestion has run) |
| OpenAPI docs | `https://api.kennedyazeru.space/docs` → 200, `/openapi.json` → 200 |
| Plain HTTP | `http://api.kennedyazeru.space/healthz` → **308** to the HTTPS URL |
| Direct instance address | `http://52.86.100.23:8000` is **no longer reachable**: port 8000 is closed in the security group and the container listens on `127.0.0.1:8000` only |

HTTPS is terminated by Caddy on the instance and forwarded to the API on `127.0.0.1:8000`.
The certificate is issued by Let's Encrypt and renewed automatically (see §11).

---

## 2. Phase 1 — account and cost checks

### 2.1 Authentication

`aws sts get-caller-identity`:

```
Account: 491085413533
Arn:     arn:aws:iam::491085413533:root
```

The CLI session had expired and was re-established with `aws login` (AWS Management Console
credentials, `aws-cli/2.38.4`). **The session is the root user.** A scoped IAM user is
recommended before any further automation (see §8).

### 2.2 Existing resources found before provisioning

| Resource | State |
| --- | --- |
| EC2 instances | none |
| EBS volumes | none |
| Key pairs | none |
| Security groups | only `default` (`sg-04dcd895b3fa32f02`) |
| VPC | one default VPC `vpc-06fd6d7fd643f2bb5` (172.31.0.0/16) |
| Subnets | six default subnets, all public (`MapPublicIpOnLaunch=true`), 4091 free IPs each |
| Elastic IPs | none |
| EBS snapshots | none |
| Budgets | none |
| NAT gateway, ALB, RDS, ECS, EKS | none, and none created |

### 2.3 Region and instance availability

* `us-east-1` enabled; zones a–f all `available`.
* `t3.micro` offered in `us-east-1`: 2 vCPU, 1024 MiB.
* No EC2 entry in the Free Tier usage list, so **no free EC2 hours apply** — EC2, EBS and
  IPv4 are billed from the first hour.

### 2.4 Budget alerts

Budget `rigzy-monthly` created: monthly **COST** budget, limit **$25**, with four ACTUAL
notifications at **$5, $10, $20 and $25** (absolute value), each with an EMAIL subscriber
`pixelpro548@gmail.com` (the repository owner's address from this repo's Git config).

Verified with `describe-budgets` (limit 25.0) and `describe-notifications-for-budget`
(thresholds 5, 10, 20, 25).

**The SNS email subscription must be confirmed from the AWS email before alerts can be
delivered.** Until then the alerts change state in the console only.

### 2.5 Credit position — limitation

No credit balance or credit expiry is exposed to this session:

* `aws budgets describe-budgets` — no account-wide credit data.
* Cost Explorer for 2026-09-01 → 2026-12-14 returns an unblended cost of **$0.00** (a few
  micro-dollars of rounding), and no `Credit` record type appears.
* `aws support describe-services` → `SubscriptionRequiredException` (no Support plan, so the
  billing/credit APIs behind Support are unavailable).

**Therefore credit coverage could not be established.** The requirement was "existing AWS
credits only; no intentional out-of-pocket spending". Cost is now accruing at the rate in §6
and the four budget alerts are the only guard rail. Confirm the credit balance in
**Billing and Cost Management → Credits** before leaving this running. If credits do not
cover $11.88/month, stop the instance (§9) or terminate it.

---

## 3. Phase 2 — resources created

| Resource | ID | Notes |
| --- | --- | --- |
| EC2 instance | `i-0a4b919f1b8bcaf15` | `t3.micro`, `us-east-1a`, state `running`, termination protection **enabled** |
| AMI | `ami-0a084a1652a5603a3` | `ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-20261211` |
| Root EBS volume | `vol-04b1005ab5be402cf` | 8 GiB **gp3**, **encrypted**, `DeleteOnTermination=false`, `/dev/sda1` |
| Elastic IP | `eipalloc-0297fa57091179f00` | `52.86.100.23`, association `eipassoc-05e071f19006faddc` |
| Security group | `sg-0f99048a8b2ba8e4d` | `rigzy-api-sg` in `vpc-06fd6d7fd643f2bb5` |
| Key pair | `key-00903b4b528425a09` | `rigzy-deploy`, ed25519, fingerprint `hBClp1LBQwkLIv/58LelT0jpQxKENZ1NsNJ+4DXru/4=` |
| Subnet used | `subnet-080f788d4ba9e03a7` | default VPC, `us-east-1a`, public |
| Budget | `rigzy-monthly` | $25/month, alerts at 5/10/20/25 |

Security group ingress:

| Port | Source | Purpose |
| --- | --- | --- |
| 22/tcp | `102.205.192.254/32` (operator IP) | SSH |
| 80/tcp | `0.0.0.0/0` | HTTP; Caddy uses it for the ACME challenge and to redirect to HTTPS |
| 443/tcp | `0.0.0.0/0` | HTTPS, terminated by Caddy |

Port 8000 was open to `0.0.0.0/0` in the first phase. The rule `sgr-0ca14dd29a3c7a731` was
removed when HTTPS went live (§11.5). The API now listens on `127.0.0.1:8000` only.

Instance launch options: IMDSv2 required (`HttpTokens=required`), root volume encrypted,
instance and volume tagged `Project=rigzy`, termination protection on.

The Elastic IP was added because the automatic public IPv4 changes on every stop/start and the
Vercel `API_BASE_URL` must not move. An attached Elastic IP costs the same $0.005/hour as the
automatic public IPv4 it replaces, so it adds no cost.

No NAT gateway, load balancer, RDS, ECS, EKS, Route 53 zone or snapshot was created.

---

## 4. Phase 3 — backend deployment

### 4.1 Host preparation (cloud-init user data)

Ubuntu 24.04 LTS. Installed `ca-certificates`, `curl`, `git`, `docker.io` (29.1.3).
`systemctl enable --now docker`. `ubuntu` added to the `docker` group. Created
`/opt/rigzy` and `/data` + `/data/backups` owned by uid/gid **10001** (the image's `rigzy`
user, so the bind mount is writable by the non-root container user).

### 4.2 Code

```
/opt/rigzy  git clone https://github.com/Azeru548/rigzy.git
            git checkout a15331f
HEAD        a15331f5a7e5a421560e87c76b37bf4929c98022  Harden the Fly deployment and ignore local tool artefacts
```

Working tree clean. The repository is public, so no GitHub credential was placed on the host.

### 4.3 Image

```
docker build -t rigzy-api:a15331f -f backend/Dockerfile .
```

Built in 23 s from the reviewed `backend/Dockerfile`; image id `ff30945ba699`. No change to
the Dockerfile, to `backend/start.sh` or to `requirements.txt`.

### 4.4 Schema

Run before the server started, against the persistent volume:

```
docker run --rm -v /data:/data -e DB_PATH=/data/rigzy.db rigzy-api:a15331f \
  python -m backend.db.migrate --check
```

```
db            : /data/rigzy.db
journal_mode  : wal
foreign_keys  : 1
version       : 4 (user_version 4)
applied now   : [1, 2, 3, 4]
pending       : none
objects       : 14 tables, 14 indexes, 3 views
ledger        : {1: 'initial_schema', 2: 'cohort_snapshot', 3: 'candle_metrics', 4: 'forward_observations'}
invariants    : ok
```

This is a fresh database on the EBS root volume. The local database and backups were not
copied, migrated or touched.

### 4.5 Container

```
docker run -d --name rigzy-api --restart unless-stopped \
  --log-opt max-size=10m --log-opt max-file=3 \
  -p 127.0.0.1:8000:8000 \
  -e DB_PATH=/data/rigzy.db -e BACKUP_DIR=/data/backups \
  -v /data:/data \
  rigzy-api:a15331f
```

`-p 127.0.0.1:8000:8000` is the current form. The first deployment published on all
interfaces (`-p 8000:8000`) because there was no proxy yet; §11.5 recreates the container with
the loopback-only binding.

* `CMD` is the reviewed `sh /app/backend/start.sh`: API (`python -m backend.app`) and the
  scheduler (`python -m backend.jobs.schedule --tick 60`) in one container, exactly as the
  Fly design intends.
* `--restart unless-stopped` plus `systemctl enable docker` makes the stack come back after
  a reboot.
* Log rotation capped at 3 × 10 MB so a failing scheduler cannot fill the 8 GiB volume.
* Port 80 was not used inside the container: the image runs as uid 10001, which cannot bind a
  privileged port. Caddy, running as root, owns ports 80 and 443 on the host and forwards to
  the API on 8000.
* No secret was invented. `COINGECKO_API_KEY` and `CORS_ALLOW_ORIGINS` are **not set**
  (see §8).

### 4.6 Processes

Inside the container, read from `/proc`:

```
1  sh /app/backend/start.sh
7  python -m backend.app --db /data/rigzy.db --host 0.0.0.0 --port 8000
8  sh /app/backend/start.sh                     (scheduler subshell)
9  python -m backend.jobs.schedule --db /data/rigzy.db --backup-dir /data/backups --tick 60
```

---

## 5. Phase 4 — verification

| Check | Result |
| --- | --- |
| `GET /healthz` from the public internet | **200** in 0.44 s, body `{"ok":true,"status":"live","version":"0.1.0","db":{"ok":true,...}}` |
| `GET /docs`, `GET /openapi.json` | 200 |
| `GET /api/tokens/{mint}` for an unobserved mint | 404 `TOKEN_NOT_OBSERVED` (correct contract, not an error) |
| `GET /health/ingestion` | 503 `failing` — no run has produced data yet, which is correct for a release with no ingestion |
| SQLite `PRAGMA integrity_check` | `ok` |
| Schema version | 4, `pending: none`, invariants ok |
| Journal mode | `wal`, `foreign_keys=1` |
| Container restart (`docker restart rigzy-api`) | healthy again in **2 s**, container and host `/healthz` both 200 |
| Data after container restart | `/data/rigzy.db` and `/data/backups/rigzy-20261214.db` unchanged; a marker file written before the restart was still present |
| Full instance reboot (`aws ec2 reboot-instances`) | API back in about **30 s** at HTTP 200; Docker restarted at boot (`ActiveEnterTimestamp 11:11:15Z`) and started the container automatically |
| Scheduler running without ingestion | scheduler process present (`pid 9`), one cycle per 60 s, each cycle stops at `discover` with `client: MissingApiKey` — no provider request is made and `hour_used`/`day_used` stay 0 |
| Backups | `backup written /data/backups/rigzy-20261214.db` on the first cycle |
| HTTPS after the TLS change | `https://api.kennedyazeru.space/healthz` → 200; certificate chain verifies (`return code: 0`); `/docs` and `/openapi.json` → 200 |
| HTTP redirect | `http://api.kennedyazeru.space/healthz` → **308** `https://api.kennedyazeru.space/healthz` |
| Container bound to loopback | `127.0.0.1:8000->8000/tcp`; the listener is `127.0.0.1:8000`, not `0.0.0.0:8000` |
| Public port 8000 | closed: `curl http://52.86.100.23:8000/healthz` times out (exit 28) |
| Reboot with HTTPS | after `aws ec2 reboot-instances`, Caddy and Docker both `enabled` and `active`, container `healthy`, `/healthz` 200 over HTTPS in about 35 s |
| Database after reboot | same SHA-256 `208b12ed…d46448`, 159,744 bytes, 15 tables, `integrity_check ok`, journal `wal`; the backup file is unchanged |

Resource use on the instance after deployment:

| Metric | Value |
| --- | --- |
| Memory | 432 MiB used of 909 MiB; container 57–83 MiB (≈6–9 %) |
| CPU | container 0.16–0.19 %; host load average 0.41 / 0.27 / 0.12 |
| Disk | 2.8 GiB used of 6.8 GiB on `/` (42 %); database 156 KiB |
| Swap | none |

The 8 GiB root volume has about 4.0 GiB free. That is enough for one image plus rotation-capped
logs, and nothing else. A second image build (for example after a code change) adds roughly
200 MB per build until `docker image prune` runs.

---

## 6. Costs

Prices confirmed from the AWS Price List API on 2026-12-14 for us-east-1:

| Component | Unit price | Quantity (730 h month) | Monthly |
| --- | --- | --- | --- |
| t3.micro on-demand, Linux | $0.0104/hour | 730 hours | **$7.59** |
| EBS gp3 root volume | $0.08/GiB-month | 8 GiB | **$0.64** |
| Public IPv4 (Elastic IP attached) | $0.005/hour | 730 hours | **$3.65** |
| **Total** | | | **≈ $11.88 / month** |

Not included: data transfer out (the API responses are small; well under 1 GB/month at normal
traffic), EBS snapshots (none taken), and any instance-hours beyond 730 in a long month.

Actual spend recorded so far: **$0.00** (Cost Explorer, 2026-12-01 → 2026-12-14, and for
2026-12-14 alone). AWS billing data lags by up to about 24 hours, so today's instance has not
appeared in Cost Explorer yet. The first cost for this deployment will show up under
`EC2-Instance`, `EC2-Other` (EBS) and `VPC` (public IPv4).

Budget alerts are at 5 / 10 / 20 / 25 USD. At $11.88/month the $20 and $25 alerts only fire if
something changes the shape (extra volume, snapshot growth, a second instance).

---

## 7. Deployment commit

`a15331f` — the release commit reviewed in P12, unchanged:

```
a15331f5a7e5a421560e87c76b37bf4929c98022
Harden the Fly deployment and ignore local tool artefacts
```

Image tag `rigzy-api:a15331f`; `/healthz` reports `version 0.1.0`.

---

## 8. Outstanding manual steps

1. **Confirm the SNS e-mail subscription** for `pixelpro548@gmail.com` so the budget alerts at
   $5/$10/$20/$25 are delivered (check the inbox for "AWS Notification - Subscription
   Confirmation").
2. **Establish credit coverage.** The session cannot read the credit balance (§2.5). Confirm
   in Billing → Credits that credits cover ≈ $11.88/month, or stop the instance.
3. **Set `COINGECKO_API_KEY`.** Without it the scheduler fails every cycle
   (`client: MissingApiKey`) and the API serves an empty database. The previous report notes
   the key expires 2026-12-31. Add it by recreating the container with
   `-e COINGECKO_API_KEY=...` (or an `--env-file`), then confirm the first real cycle. This was
   not done because no key is available here and inventing one is not allowed.
4. **Set `CORS_ALLOW_ORIGINS`** to the deployed Vercel origin (for example
   `https://<project>.vercel.app`). It is unset, so only the localhost defaults apply and the
   Vercel frontend will be blocked by CORS.
5. **Configure Vercel** (not done — no Vercel credentials were available in this session):
   `API_BASE_URL = https://api.kennedyazeru.space` in the Production environment, then redeploy
   the frontend.
6. ~~**Add TLS**~~ — **done** (§11). Caddy on the instance terminates HTTPS on port 443 with a
   Let's Encrypt certificate for `api.kennedyazeru.space` and renews it automatically. Port 80
   redirects to HTTPS. No ACM certificate or CloudFront was needed.
7. **Replace the root session with an IAM user** limited to EC2/CloudWatch/Budgets, and store
   its key with `aws configure`. Every command in this deployment ran as root.
8. **Keep the SSH key safe.** Private key: `C:\Users\User\.ssh\rigzy-aws-deploy` (permissions
   restricted to the user with `icacls`). It is not in the repository and was never printed.
   Copy it to a backup location; there is no other way onto the host.
9. **Docker cleanup habit.** After each code change, run `docker image prune -f` on the host
   (4.0 GiB free on the root volume).
10. **Do not run a second instance.** SQLite has one writer; the root volume attaches to this
    instance only.

---

## 9. Operations

```bash
# health
curl -s https://api.kennedyazeru.space/healthz

# ssh (operator IP only)
ssh -i ~/.ssh/rigzy-aws-deploy ubuntu@52.86.100.23

# TLS proxy
sudo systemctl status caddy
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo journalctl -u caddy -f
sudo tail -f /var/lib/caddy/access.log

# logs
docker logs -f --tail 100 rigzy-api

# redeploy after a push to main (example commit abc1234)
ssh -i ~/.ssh/rigzy-aws-deploy ubuntu@52.86.100.23 '
  cd /opt/rigzy && git fetch && git checkout abc1234 &&
  docker build -t rigzy-api:abc1234 -f backend/Dockerfile . &&
  docker rm -f rigzy-api &&
  docker run -d --name rigzy-api --restart unless-stopped \
    --log-opt max-size=10m --log-opt max-file=3 \
    -p 127.0.0.1:8000:8000 -e DB_PATH=/data/rigzy.db -e BACKUP_DIR=/data/backups \
    -v /data:/data rigzy-api:abc1234'

# schema check
docker run --rm -v /data:/data -e DB_PATH=/data/rigzy.db rigzy-api:a15331f \
  python -m backend.db.migrate --check

# stop billing without losing data (termination protection stays on)
aws ec2 stop-instances --region us-east-1 --instance-ids i-0a4b919f1b8bcaf15
aws ec2 start-instances --region us-east-1 --instance-ids i-0a4b919f1b8bcaf15

# full teardown, in this order
aws ec2 modify-instance-attribute --region us-east-1 --instance-id i-0a4b919f1b8bcaf15 \
  --no-disable-api-termination
aws ec2 terminate-instances --region us-east-1 --instance-ids i-0a4b919f1b8bcaf15
aws ec2 release-address --region us-east-1 --allocation-id eipalloc-0297fa57091179f00
aws ec2 delete-security-group --region us-east-1 --group-id sg-0f99048a8b2ba8e4d
aws ec2 delete-key-pair --region us-east-1 --key-name rigzy-deploy
```

`DeleteOnTermination=false` on the root volume means `terminate-instances` leaves
`vol-04b1005ab5be402cf` behind ($0.64/month). Delete it explicitly if a full teardown is
wanted.

---

## 10. Limitations and risks

1. **No credit visibility** — the spend constraint cannot be proven from this session; see §2.5.
   This is the main open risk.
2. **No ingestion.** The scheduler is running, but every cycle stops at `discover` with
   `MissingApiKey`, so the database holds only the empty schema and `/health/ingestion` reports
   `failing`. The product is deployed, not yet populated.
3. **Domain and certificate depend on DNS.** The API is served at `https://api.kennedyazeru.space`.
   If the A record is removed, the certificate renewal in February 2027 fails and HTTPS stops
   after the current certificate expires (2027-03-14). The DNS zone is at Namecheap and is not
   managed by this deployment.
4. **CORS not configured** for the Vercel origin (§8.4).
5. **Root credentials** were used for every API call in this deployment.
6. **Single instance, single copy of data.** No snapshot schedule exists. The application writes
   its own daily SQLite backup to `/data/backups` (kept 7 days by `BACKUP_KEEP`), which protects
   against a bad write but not against losing the instance or the volume.
7. **Memory headroom is thin.** 909 MiB total, the API idles at 57–83 MiB. A large ingestion
   cycle plus a page of parallel reads should fit, but a second image build needs the docker
   layer cache pruned.
8. **`flock`-free single writer.** Nothing prevents an operator from starting a second container
   against `/data/rigzy.db`. The restart policy and the `docker rm -f` in the redeploy recipe are
   the only guard.

---

## 11. HTTPS, DNS and reverse proxy (P14)

Goal: serve the existing API over HTTPS at `https://api.kennedyazeru.space` with a free,
renewing Let's Encrypt certificate, without a load balancer, a new instance, a new instance type
or a paid AWS service. No application code changed. No ingestion was triggered.

### 11.1 DNS

`kennedyazeru.space` is registered at Namecheap and uses its BasicDNS nameservers:

```
NS   kennedyazeru.space  →  dns1.registrar-servers.com, dns2.registrar-servers.com
A    kennedyazeru.space  →  216.198.79.1        (Vercel, unchanged)
```

Before this work there was **no record** for `api.kennedyazeru.space` (the authoritative servers
returned `NXDOMAIN`). The operator added this record in the Namecheap panel:

| Type | Host | Value | TTL |
| --- | --- | --- | --- |
| A | `api` | `52.86.100.23` | Automatic |

Propagation was checked against the authoritative servers, not only a resolver cache:

```
nslookup api.kennedyazeru.space dns1.registrar-servers.com
→ Name: api.kennedyazeru.space   Address: 52.86.100.23
```

Google and Cloudflare DoH returned the same address. No AWS Route 53 zone was created; the
record lives in the Namecheap zone and costs nothing extra.

### 11.2 Caddy installation

```
caddy 2.11.9   (official Cloudsmith apt repository for Ubuntu 24.04, package `caddy`)
```

Installed with the official repository key and source list, then `systemctl enable caddy`.
No other package was added to the host. Disk use after install: about 2.9 GiB of 6.8 GiB used.

### 11.3 Reverse-proxy configuration

`/etc/caddy/Caddyfile` (owned `root:root`, mode 644):

```caddyfile
{
	email pixelpro548@gmail.com
	admin off
}

api.kennedyazeru.space {
	encode zstd gzip
	reverse_proxy 127.0.0.1:8000 {
		header_up X-Real-IP {remote_host}
	}
	log {
		output file /var/lib/caddy/access.log {
			roll_size 10MiB
			roll_keep 3
		}
		format json
	}
}
```

Notes:

* `admin off` — no local admin API socket is exposed.
* `127.0.0.1:8000` — Caddy is the only public entry point; the API is not reachable from the
  network.
* Access log at `/var/lib/caddy/access.log`, rotated at 10 MiB, 3 files kept, so the 8 GiB
  volume cannot fill up. It lives under `/var/lib/caddy` because the packaged systemd unit sets
  `ProtectSystem=full`, which makes `/var/log` read-only for the service.
* Caddy adds `X-Forwarded-For`, `X-Forwarded-Proto` and `X-Forwarded-Host` by default, so the
  API sees the real client and the original scheme.

Trouble found and fixed during the first start: the packaged unit runs as user `caddy` with
`ProtectSystem=full`. Writing to `/var/log/caddy` failed with `permission denied` twice — first
because of the protected `/var/log`, then because `caddy validate` run with `sudo` had created
`access.log` as `root`. Fix: log under `/var/lib/caddy` and `chown caddy:caddy` the log file
before the service starts.

### 11.4 Certificate status

| Item | Value |
| --- | --- |
| Issuer | Let's Encrypt, `CN=YE2` (`C=US, O=Let's Encrypt`) |
| Subject | `CN=api.kennedyazeru.space` |
| SAN | `DNS:api.kennedyazeru.space` |
| Valid from | 2026-12-14 11:29:48 UTC |
| Valid to | **2027-03-14 11:29:47 UTC** (90 days) |
| Key type | ECDSA P-256, ECDSA chain (3 chains offered, first used) |
| Chain verification | `openssl s_client` → `Verify return code: 0 (ok)`; browsers accept it (no warning in `curl`) |
| Protocols | TLS 1.2 and TLS 1.3; HTTP/2 and HTTP/3 (alt-svc `h3`) advertised |
| Account | ACME account for `pixelpro548@gmail.com` created on first issuance |
| Storage | `/var/lib/caddy/.local/share/caddy` (certificates, account key, lock files) |

**Renewal is automatic.** Caddy renews about 30 days before expiry (mid-February 2027), then
reloads the certificate without a restart. `systemctl is-enabled caddy` → `enabled`, so the
services and the renewal timer come back after a reboot. Validation uses the HTTP-01 challenge
on port 80, which is the same host and the same A record.

### 11.5 Security group and container binding

Security group `sg-0f99048a8b2ba8e4d` after the change:

| Port | Source | Rule id | Purpose |
| --- | --- | --- | --- |
| 22/tcp | `102.205.192.254/32` | unchanged (`operator ssh`) | SSH, preserved exactly |
| 80/tcp | `0.0.0.0/0` | unchanged (`http`) | ACME challenge and redirect to HTTPS |
| 443/tcp | `0.0.0.0/0` | unchanged (`https`) | HTTPS |

Removed: `8000/tcp` from `0.0.0.0/0` (rule `sgr-0ca14dd29a3c7a731`, description `api direct`).
Verified with `describe-security-groups`: only 22, 80 and 443 remain. No new rule was added and
no other resource was created.

The container was recreated with the same image, environment and volume, and a loopback-only
port binding:

```
docker rm -f rigzy-api
docker run -d --name rigzy-api --restart unless-stopped \
  --log-opt max-size=10m --log-opt max-file=3 \
  -p 127.0.0.1:8000:8000 \
  -e DB_PATH=/data/rigzy.db -e BACKUP_DIR=/data/backups \
  -v /data:/data rigzy-api:a15331f
```

Two controls now keep port 8000 private: the security group (no inbound rule) and the bind
address (`127.0.0.1` only). Nothing else in the container changed.

### 11.6 Verification

All checks were run from outside AWS (operator machine) and from the instance.

| Check | Command | Result |
| --- | --- | --- |
| HTTPS health | `curl -i https://api.kennedyazeru.space/healthz` | **200**, body `{"ok":true,"status":"live","version":"0.1.0","db":{"ok":true,...}}`, about 0.9 s first request |
| Certificate validity | `openssl s_client -servername api.kennedyazeru.space -connect api.kennedyazeru.space:443` | issuer Let's Encrypt YE2, `notAfter Mar 14 11:29:47 2027 GMT`, `Verify return code: 0 (ok)` |
| HTTP to HTTPS | `curl -i http://api.kennedyazeru.space/healthz` | **308**, `Location: https://api.kennedyazeru.space/healthz` |
| Docs | `curl -o /dev/null -w '%{http_code}' https://…/docs` | 200 (`/openapi.json` 200) |
| Ingestion health | `curl -o /dev/null -w '%{http_code}' https://…/health/ingestion` | **503** `failing` — unchanged, no ingestion was run |
| Public port 8000 | `curl -m 8 http://52.86.100.23:8000/healthz` | no response, timeout (exit 28) |
| Listeners on host | `ss -tlnp` | `0.0.0.0:80`, `0.0.0.0:443` (Caddy), `127.0.0.1:8000` (Docker) |
| Caddy at boot | `systemctl is-enabled caddy` | `enabled` |
| Reboot | `aws ec2 reboot-instances --instance-ids i-0a4b919f1b8bcaf15` | HTTPS 502 for about 20 s during start, then **200**; total about 35 s |
| After reboot | `systemctl is-active caddy docker` | `active`, `active`; container `Up (healthy)` on `127.0.0.1:8000->8000/tcp` |
| SQLite after reboot | `PRAGMA integrity_check` in the container | `ok`, journal `wal`, 15 tables, 159,744 bytes, SHA-256 `208b12ed…d46448` — identical to before the reboot |
| Persistence | `/data` and `/data/backups` | `rigzy.db` and `rigzy-20261214.db` present, owner `rigzy` (10001), timestamps unchanged |
| Secrets | none printed or stored | no API key or token was added; no secret appears in the Caddyfile |

No ingestion cycle was started. `hour_used` and `day_used` remain 0 and the scheduler still stops
at `discover` with `client: MissingApiKey`, exactly as before this change.

### 11.7 Remaining blockers

1. ~~**`COINGECKO_API_KEY` still unset** (§8.3).~~ **Resolved** on 2026-12-14 (§11.8). The key is
   in `/etc/rigzy/api.env` and the container reads it. The scheduler is held down on purpose, so
   the database is still empty and `/health/ingestion` still answers 503.
2. ~~**`CORS_ALLOW_ORIGINS` still unset** (§8.4).~~ **Resolved** on 2026-12-14 (§11.9): it is
   `https://rigzy.vercel.app` and the preflight answers with that origin.
3. ~~**Vercel `API_BASE_URL` not set** (§8.5).~~ **Resolved** on 2026-12-14 (§11.9): the Vercel
   Production variable is `https://api.kennedyazeru.space`.
4. **DNS is outside AWS.** The A record is in the Namecheap zone. If someone removes it, the
   automatic renewal in February 2027 fails. This deployment cannot detect or repair that.
5. **HTTP/3 (QUIC, UDP 443) is not enabled in the security group.** Caddy advertises it; only
   TCP 443 is open, so browsers fall back to HTTP/2 over TLS. Add a UDP 443 rule if HTTP/3 is
   wanted.
6. **The Caddy email address** in the Caddyfile is the repository owner's address, used for
   Let's Encrypt expiry notices. Change it if a different address should receive them.
7. **Root AWS session** still used for the security group change (§8.7).

### 11.8 API key configuration (2026-12-14)

`COINGECKO_API_KEY` is now set on the instance. No other infrastructure changed. No ingestion ran.

| Step | Detail |
|---|---|
| Secret store | `/etc/rigzy/api.env`, mode `600`, owner `root:root`, one line `COINGECKO_API_KEY=…` |
| Delivery | The key was piped to the host over SSH stdin and written by a short script. It was never an argument of a command, so it is not in a command line, shell history or log |
| Container | `docker run --env-file /etc/rigzy/api.env` (docker runs as root because the docker CLI reads the env file itself) |
| Restart | `docker rm -f rigzy-api`, then `docker run` again with the same image `rigzy-api:a15331f`, `-p 127.0.0.1:8000:8000`, `-v /data:/data`, `--restart unless-stopped`, the same log options |
| Scheduler | **Not started.** The container command is the API only (`exec python -m backend.app …`) |

Checks, all with the value hidden:

| Check | Result |
|---|---|
| Key in the API process | `key_present: True`, `client_config_ok: True`; SHA-256 prefix `e0858617181a` |
| Key in image config | `grep -c COINGECKO` on `docker image inspect → Config.Env` = **0** |
| Key in container logs | `docker logs rigzy-api \| grep -c 'CG-'` = **0** |
| Key in Git | `git grep -E 'CG-[A-Za-z0-9]{20,}'` = no match in tracked files; the local `.env` is git-ignored |
| Processes in the container | `/proc` lists only `python -m backend.app` (no `backend.jobs.schedule`) |
| `https://api.kennedyazeru.space/healthz` | **200**, `{"ok":true,"status":"live"}` |
| `/health/ingestion` | **503**, unchanged (no run yet) |
| Database | `/data/rigzy.db` 159,744 bytes, `PRAGMA integrity_check` = `ok` |

The scheduler process is held down because it runs a cycle every 60 seconds. With the key in the
environment, that cycle would call the provider and start ingestion. To resume the existing
behaviour (§5) and let the scheduler run, recreate the container **without** the command override:

```bash
docker rm -f rigzy-api
docker run -d --name rigzy-api --restart unless-stopped \
  --log-opt max-size=10m --log-opt max-file=3 \
  -p 127.0.0.1:8000:8000 --env-file /etc/rigzy/api.env \
  -e DB_PATH=/data/rigzy.db -e BACKUP_DIR=/data/backups -v /data:/data \
  rigzy-api:a15331f
```

The key tier was confirmed on 2026-12-14: the CoinGecko hackathon email grants **Analyst** access,
and the Pro base URL is correct. `GET https://pro-api.coingecko.com/api/v3/ping` with the container
secret returned **200** `{"gecko_says":"(V3) To the Moon!"}`, so the key is valid for the Pro API and
no `CG_BASE_URL` override is needed. The client already sends `x-cg-pro-api-key` against
`https://pro-api.coingecko.com/api/v3/onchain` (`backend/config.py:47`, `backend/sources/client.py:281`),
so no endpoint change was made.

### 11.9 Frontend deployment (Vercel, 2026-12-14)

The frontend is a Next.js 15 app in `frontend/`. All API calls run on the Next.js server
(`frontend/lib/api.ts:401`), so the browser never calls the API directly.

| Item | Value |
|---|---|
| Vercel team | `pixels-projects-7a2c3949` (`team_TrI9vmH0SL0sOBOJjNa9pH74`) |
| Project | `rigzy` (`prj_V9EQgKfewUa22rmCBN3NDX8ptzNW`), framework `nextjs`, created new — no project was linked to `Azeru548/rigzy` before |
| Production URL | **https://rigzy.vercel.app** (project domain, verified) |
| Deployment URL | `rigzy-6c3nx1dif-pixels-projects-7a2c3949.vercel.app` (behind Deployment Protection, returns 302 to SSO, as is normal for the Hobby plan) |
| Production variable | `API_BASE_URL = https://api.kennedyazeru.space` (encrypted, target `production`) |
| Backend CORS | `CORS_ALLOW_ORIGINS=https://rigzy.vercel.app` in `/etc/rigzy/api.env` |

Verification:

| Check | Result |
|---|---|
| Landing page | `https://rigzy.vercel.app` → **200**, title `Rigzy — Less hype. More evidence.`, full copy rendered |
| Token lookup page | `/token/<mint>` → **200**, shows "Rigzy has not observed this mint" (the database is empty, so this is the correct state) |
| Server to API call | API log shows `GET /api/tokens/EPjFWdd5… 404` from the Vercel server, so `API_BASE_URL` is used and the HTTPS path works |
| CORS preflight, allowed origin | `OPTIONS /healthz` with `Origin: https://rigzy.vercel.app` → **200**, `access-control-allow-origin: https://rigzy.vercel.app`, `allow-methods: GET` |
| CORS simple GET, allowed origin | **200** with `access-control-allow-origin: https://rigzy.vercel.app` |
| CORS preflight, foreign origin | **400**, no `access-control-allow-origin` header |
| `/healthz` | **200** |
| Ingestion | Still off. Container runs `python -m backend.app` only; `/health/ingestion` is 503 with "no run yet" |
| Database | `/data/rigzy.db` unchanged |

Notes:

* The Vercel Hobby plan protects per-deployment URLs with SSO. Use the project domain
  `https://rigzy.vercel.app` for sharing.
* The Git integration is not connected, so a push does not deploy. Connect the repository in the
  Vercel dashboard if continuous deployment is wanted, with **Root Directory = `frontend`**.
* `frontend/.vercel/project.json` holds the project link and is git-ignored.

## 12. Production data collection and on-demand discovery (2026-12-14)

### 12.1 The fault

The database was empty and ingestion was off. The container ran `python -m backend.app` only
(API only, no scheduler), so no token was ever discovered, resolved, observed or snapshotted.
`GET /api/tokens/{mint}` answered 404 `TOKEN_NOT_OBSERVED` for every mint, including BONK.

### 12.2 What changed

Background ingestion: the container now runs the normal entry point `backend/start.sh`, which
starts one API process and one scheduler (`python -m backend.jobs.schedule --tick 60`). The
scheduler loop restarts the scheduler if it exits, and the container exits if the API exits, so
Docker restarts the whole container. One scheduler instance only. The database file, migrations,
rate limit (2.5 requests per second, burst 1), 8 workers and the budget guard are unchanged.
Budget caps stay at the code defaults: 1,200 calls per hour and 12,000 per day (about 360,000 a
month at one credit per call, below the 500,000 monthly entitlement the caps were set against).
No cap was raised for this work.

On-demand discovery: a valid mint that is absent from the database is now discovered on request.

* `POST /api/tokens/{mint}/resolve` runs inside the existing token router. It takes a shared
  per-mint lock (two simultaneous lookups of the same mint run one provider pass), opens a
  separate writable connection, and calls `run_on_demand` with the existing CoinGecko client,
  so the budget guard, rate limiter and request ledger apply to every call.
* `backend/jobs/ondemand.py` fetches `tokens/{mint}/pools` until a pool that involves the mint
  is found, seeds a provisional `DISCOVERED` token, then reuses the existing jobs unchanged:
  resolution (canonical pool selection and confidence), observation for that mint only, and
  cohort snapshot for that mint only. If the provider returns no pool, nothing is inserted and
  the status is `no_pools`. No historical value, metric or benchmark is invented.
* The response reports the real outcome: provider requests used, pools found, canonical pool,
  stored hourly and daily candle counts, metrics computed versus unavailable, and cohort
  snapshots computed. The candle table stores only `hour` and `day` timeframes, so
  `candles_minute` stays 0; no minute candles are fabricated.
* The frontend token page now calls resolve when the first read returns 404 for a valid mint,
  then re-reads. The loading skeleton explains that first-lookup discovery is running. Budget,
  rate-limit and provider failures show a clear failure page with a retry link. A mint with no
  usable pool still shows "has not observed", now saying discovery was tried.
* CORS now allows `POST` as well as `GET`. Everything else in the design is unchanged.

### 12.3 Live verification (2026-12-14)

| Check | Result |
|---|---|
| Scheduler processes | Exactly one `backend.jobs.schedule` process beside the API in the container |
| Ingestion health | `healthy` after the first cycle, then fresh on every stage |
| First cycle | discover ok (100 records, 5 pages); resolve partial then ok (recoverable, wrote data); observe ok; cohort_snapshot ok |
| Database after first cycle | 60 tokens, 661 pools, 490 metrics, 26 cohort snapshots |
| BONK on demand | `POST …/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263/resolve` → `resolved_incomplete`, observed, 7 provider requests, 80 pools, canonical pool `G7mw1d83ismcQJKkzt62Ug4noXCjVhu3eV7U5EMgge6Z` (Raydium, USDC), 193 hourly and 10 daily candles, 4 metrics computed, 6 unavailable (price horizons are `UNAVAILABLE`: the provider holds no token series for the January 2023 launch window), 0 cohort snapshots |
| BONK identity | Symbol `Bonk`, launch 2023-01-05, confidence `MEDIUM`, pool list truncated at 4 pages so the pool count is a floor |
| Unknown mint from the request | `DezXAZ8z7PnrnRJjz3wXBoRgixCa1nZx5tWzZ5qfY` → `no_pools`, observed false, 1 provider request, no token row written |
| Invalid mint | `422 INVALID_MINT` on both GET and POST resolve |
| Restart recovery | `docker restart rigzy-api`: one scheduler again, `/health` ok, 61 tokens and 500 metrics intact, BONK row intact |
| Budget after restart | 233 network calls used of 1,200 this hour; scheduler estimate reports `233/1200 hour, 967 left` |
| Frontend home | `https://rigzy.vercel.app` → 200 |
| Frontend BONK page | 200, real analysis from the API (Bonk identity, incomplete-history banner, API coverage missing statuses) |
| Frontend unknown mint | 200, shows "has not observed this mint" and "tried on-demand discovery" (new copy is live) |
| Local tests | 544 backend tests pass; frontend typecheck and production build pass |

Provider requests consumed by this verification: 233 network calls in the first hour (234 ledger
rows including one cache hit), of which the BONK lookup used 7 and the unknown-mint lookup used 1.

### 12.4 Remaining limitations

* BONK price-change metrics are unavailable, not computed: CoinGecko holds no token candle series
  for the 2023 launch window. The page says so per metric. Nothing is filled in.
* BONK has no cohort percentile yet: it needs at least 20 comparable launches in a cohort cell,
  and the snapshot store is still young. Counts are shown honestly until then.
* The pool list for a large token is truncated at the existing 4-page cap, so `pools_found` is a
  floor and identity confidence can be `MEDIUM` instead of `HIGH`.
* Cohort sample sizes grow only as the scheduler collects new launches. Historical benchmarks
  for old launches stay limited to what the provider still serves.
* `candles_minute` is always 0: the schema stores hourly and daily candles only.
* The Vercel Git integration is still not connected, so pushes do not deploy. The frontend was
  deployed with the Vercel CLI for this change.
* The local Vercel token file `var/vercel_token` is still present and git-ignored. Delete it when
  it is no longer needed.
* Nothing was committed or pushed for this change.
