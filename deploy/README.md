# Deploying the rnagrx site

Layout on each server (dev and prod are the same, except `.env`):

```
/var/www/rnagrx/
  .env              settings (not in git), 640 michael:www-data
  app/              this repository
  venv/             Python 3.13 virtualenv (uv), from app/requirements.txt
  python/ tools/    uv-managed Python and uv itself
  static/           collected static files (manage.py collectstatic)
  var/misra_index/  miSRA index arrays, written by misra_build_index
  logs/             gunicorn and job logs
```

## .env keys

| key | example | meaning |
|---|---|---|
| DJANGO_SECRET_KEY | (random) | |
| DJANGO_DEBUG | False | |
| DJANGO_ALLOWED_HOSTS | 192.168.1.81,bioinfo.ugr.es | comma-separated |
| DJANGO_CSRF_TRUSTED_ORIGINS | https://bioinfo.ugr.es | needed for POST behind HTTPS |
| DJANGO_SECURE_PROXY | True | when the front Apache terminates HTTPS and sends X-Forwarded-Proto |
| URL_PREFIX | /dev | path the site lives under; empty on prod |
| DB_HOST, DB_PORT, DB_USER, DB_PASSWORD | | MariaDB account (rnagrx_web) |
| DB_NAME | rnagrx_web | Django's own tables (read/write) |
| MISRA_DB_NAME | misradb2 | miSRA data (read-only) |
| REDIS_URL | redis://127.0.0.1:6379/2 | Celery broker |
| CACHE_URL | redis://127.0.0.1:6379/3 | Django cache (optional, this is the default) |
| MISRA_STORAGE, SCRATCH_DIR, SRNATOOLBOX_DB, SRNATOOLBOX_ENV, ENTREZ_EMAIL | | paths for the services |
| JOB_DIR, JOB_MAX_AGE_DAYS | /scratch/rnagrx/jobs, 14 | job results of all services and their retention (optional; old names MISRA_JOB_DIR, MISRA_JOB_MAX_AGE_DAYS still read) |
| FASTA_UPLOAD_MAX_MB | 50 | size limit of FASTA uploads in tool forms (optional; old name MISRA_UPLOAD_MAX_MB) |
| UPLOAD_DIR, UPLOAD_MAX_GB, UPLOAD_SESSION_MAX_GB | /scratch/rnagrx/uploads, 10, 30 | read files uploaded in chunks (per file / per browser, not yet used by a job); UPLOAD_MAX_GB also limits downloads from links |
| DATASET_DIR, DATASET_MAX_GB, DATASET_SESSION_MAX_GB, DATASET_MAX_AGE_DAYS | /scratch/rnagrx/datasets, 200, 400, 14 | datasets (sRNAtoolbox "My data"): read files uploaded or linked once and used by several jobs; per dataset / all datasets started from one browser; deleted this many days after the last use |
| ARCHIVE_MAX_MEMBERS, TRANSFER_QUEUE | 5000, rnagrx_transfer | files per archive; Celery queue of link downloads and unpacking (worker `rnagrx_celery_transfer`) |
| UPLOAD_CHUNK_MB, UPLOAD_MAX_AGE_HOURS, SCRATCH_MIN_FREE_GB | 16, 48, 100 | chunk size (keep far below Apache's LimitRequestBody, 1 GiB by default), unused uploads deleted after, uploads refused below this free space |
| MISRA_CART_LIMIT | 100000 | optional |
| MISRA_API_MATRIX_LIMIT, MISRA_API_DETAIL_LIMIT | 2000, 1000 | API: experiments per request (matrices / per-experiment details) |
| MISRA_API_RATE_PER_MIN | 120 | API requests per minute and client address (0 = no limit) |

## Update the code and the database

```bash
cd /var/www/rnagrx/app
git pull
../venv/bin/python manage.py migrate
../venv/bin/python manage.py collectstatic --noinput
../venv/bin/python manage.py misra_build_index      # after misradb2 changed (also nightly, see below)
sudo supervisorctl restart rnagrx_web              # reload the code
```

A new index build is picked up by the running workers within 30 s; no restart is needed.

## Tests

```bash
../venv/bin/python manage.py test --settings=config.settings_test jobs misra srnatoolbox
```

## gunicorn and Celery under supervisor (root)

All run as www-data; the files are in `deploy/supervisor/`. `rnagrx_celery_transfer` downloads links and
unpacks archives of datasets (queue `rnagrx_transfer`), so that these never hold up tool jobs:

```bash
sudo cp /var/www/rnagrx/app/deploy/supervisor/rnagrx_*.conf /etc/supervisor/conf.d/
sudo supervisorctl reread && sudo supervisorctl update
sudo supervisorctl status rnagrx_web rnagrx_celery rnagrx_celery_transfer
```

After a code update: `sudo supervisorctl restart rnagrx_web rnagrx_celery rnagrx_celery_transfer`.

### Start after a reboot

The container has no systemd: supervisor is started by sysvinit (`/etc/rc2.d/S02supervisor`), at the same time
as the GlusterFS mounts (`/var/www`, `/srv`). If `/var/www/rnagrx/logs` is not there yet, supervisord exits at
once (nothing in its log) and gunicorn and Celery stay down. `default_supervisor` makes the init script wait
for the mounts (up to 3 minutes); install it once:

```
sudo cp /var/www/rnagrx/app/deploy/supervisor/default_supervisor /etc/default/supervisor
```

If the services are down after a reboot anyway: `sudo /etc/init.d/supervisor start` (no `systemctl` here),
then `sudo supervisorctl status`.
Job results go to `JOB_DIR` (default `/scratch/rnagrx/jobs`) and are removed by `jobs_cleanup` after
`JOB_MAX_AGE_DAYS` (14). Per-job limits: `MISRA_LIMIT_MATRIX`, `MISRA_LIMIT_DOWNLOAD`, `MISRA_LIMIT_SRNABENCH`.
www-data needs write access to `/var/www/rnagrx/logs`, `/scratch/rnagrx/jobs`, `/scratch/rnagrx/uploads` and
`/scratch/rnagrx/datasets` (group www-data, mode 2775). `jobs_cleanup` also removes uploads that no job used
within `UPLOAD_MAX_AGE_HOURS`, datasets unused for `DATASET_MAX_AGE_DAYS` (never while a job uses them), empty
datasets after `UPLOAD_MAX_AGE_HOURS`, and marks transfers stalled for a day as failed.
Downloads from user links (jobs/fetch.py) connect directly (no proxy) and only to public IP addresses.

## Apache (root)

The site prefix is forwarded unchanged; gunicorn strips it (SCRIPT_NAME = URL_PREFIX):

```apache
# dev: replaces the old /dev site
ProxyPreserveHost On
ProxyPass        /dev/ http://127.0.0.1:8100/dev/
ProxyPassReverse /dev/ http://127.0.0.1:8100/dev/
RequestHeader set X-Forwarded-Proto "https" env=HTTPS
```

Static files are served by WhiteNoise from gunicorn; no Apache alias is needed.

## sRNAtoolbox database download (`toolbox/populate/`, app `populate`)

`srnatoolbox populate --download` (package srnatoolbox_py) fetches the pre-built database from
`<POPULATE_SERVER_URL>/species/…` and `/file/<tag>`. The package has
`POPULATE_SERVER_URL = "https://alu.ugr.es/dev/toolbox/populate"` built in, so every installed copy
depends on this address. **Required on every server that runs the site, prod included:**

- `SRNATOOLBOX_DB` in `.env` pointing to the database folder, with `species_manifest.json` in it. Only
  files listed in the manifest are served; a regenerated manifest is picked up within a minute.
- When the site moves to `/` on prod, keep the old address working for installed copies, and change
  `POPULATE_SERVER_URL` in srnatoolbox_py (GitHub) to the new one at the same time:

  ```apache
  # prod: old address built into srnatoolbox_py (urllib follows the redirect)
  RedirectMatch 301 ^/dev/toolbox/populate/(.*)$ /toolbox/populate/$1
  ```

- Check after a deployment: `curl https://alu.ugr.es/dev/toolbox/populate/manifest/info/` returns JSON.

## Nightly jobs (crontab of michael)

```
30 3 * * *  cd /var/www/rnagrx/app && ../venv/bin/python manage.py misra_build_index >> ../logs/misra_build_index.log 2>&1
45 4 * * *  cd /var/www/rnagrx/app && ../venv/bin/python manage.py misra_cleanup >> ../logs/misra_cleanup.log 2>&1
50 4 * * *  cd /var/www/rnagrx/app && ../venv/bin/python manage.py jobs_cleanup >> ../logs/jobs_cleanup.log 2>&1
```
