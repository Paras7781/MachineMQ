# Company LAN & Offline Deployment Guide

## 1. Network Architecture
All shop-floor PCs, planner workstations, and management laptops connect via browser over the internal LAN/Wi-Fi to the central MachinaIQ server (`http://machinaiq.company.local` or `https://machinaiq.company.local` or private IP such as `http://192.168.1.50`).

- Zero internet connectivity is required during operation.
- All JavaScript, CSS, icons, and fonts are bundled locally by Vite and served by Nginx.
- PostgreSQL is isolated on the internal Docker network (`internal`) and never exposed on LAN ports.

## 2. Local DNS & TLS Certificate Setup
1. **Local DNS / Hosts**: Add an A record on the company DNS/router pointing `machinaiq.company.local` to the server's static LAN IP.
2. **Internal TLS Certificate** (recommended for HTTPS):
   ```bash
   mkdir -p infrastructure/nginx/certs
   openssl req -x509 -nodes -days 1825 -newkey rsa:2048 \
     -keyout infrastructure/nginx/certs/server.key \
     -out infrastructure/nginx/certs/server.crt \
     -subj "/CN=machinaiq.company.local" \
     -addext "subjectAltName=DNS:machinaiq.company.local,IP:192.168.1.50"
   ```
   Uncomment the HTTPS `server { listen 443 ssl; ... }` block in `infrastructure/nginx/nginx.conf`, set `COOKIE_SECURE=true` in `.env`, and import `server.crt` into company PCs' Trusted Root Store.

## 3. Air-Gapped / Offline Server Transfer
On a build workstation with internet access:
```powershell
.\scripts\export_offline_images.ps1
```
Copy `offline_bundle\machinaiq_images.tar` and the MachinaIQ repository folder to the air-gapped server, then load and start:
```bash
docker load -i machinaiq_images.tar
docker compose -f docker-compose.prod.yml up -d --no-build
```

## 4. Upgrading & First-Run Initialization
1. Run a verified backup (`./scripts/backup.sh` or `.\scripts\backup.ps1`).
2. Update application files on the server.
3. Rebuild and restart: `docker compose -f docker-compose.prod.yml up -d --build` (Alembic automatically runs `upgrade head` on backend startup).
4. **Empty Production Database by Default**: Production deployments start with zero sample machines, zero jobs, and require no Excel workbook. Authorized admins add actual company machines, categories, working calendars, and tool jobs directly via the UI (or use the optional **Excel Import** wizard). Do **not** run `scripts/seed_dev.py` in production.

