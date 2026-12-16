# Ubuntu Server (Linux) Installation Guide

## 1. Recommended Production Platform
Ubuntu Server 24.04 LTS with **Docker Engine CE** and **Docker Compose v2** (free and open-source for commercial server use, zero internet required after image setup).

## 2. Install Docker Engine on Ubuntu
```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
```

## 3. Deploy MachinaIQ
```bash
cd /opt/MachinaIQ
cp .env.example .env
# Generate strong secrets:
openssl rand -hex 32   # Use for SECRET_KEY
openssl rand -hex 16   # Use for POSTGRES_PASSWORD
nano .env              # Set APP_ENV=production, OPENAPI_ENABLED=false, CORS_ORIGINS=https://machinaiq.company.local

docker compose -f docker-compose.prod.yml up -d --build
docker exec -it machinaiq-prod-backend python /app/scripts/bootstrap_admin.py
```
> **Note**: Production databases initialize empty (no sample machines or jobs and no required Excel file). Configure actual machines, categories, calendars, and tool jobs directly through the MachinaIQ website.

## 4. Schedule Automated Daily Backups (Cron)
```bash
chmod +x /opt/MachinaIQ/scripts/backup.sh /opt/MachinaIQ/scripts/restore.sh
crontab -e
# Add daily 02:00 AM backup:
0 2 * * * cd /opt/MachinaIQ && ./scripts/backup.sh >> /var/log/machinaiq_backup.log 2>&1
```

