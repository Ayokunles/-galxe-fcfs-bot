# VPS Deployment

These commands assume an Ubuntu VPS and install the bot at `/opt/galxe-fcfs-bot`.

## 1. Install system packages

```bash
sudo apt update
sudo apt install -y python3 python3-pip python3-venv rsync
```

## 2. Copy the project to the VPS

From your Windows PC, run this in PowerShell after replacing the host:

```powershell
scp -r C:\Users\Lenovo\galxe-fcfs-bot ubuntu@YOUR_VPS_IP:/tmp/galxe-fcfs-bot
```

On the VPS:

```bash
sudo rm -rf /opt/galxe-fcfs-bot
sudo mv /tmp/galxe-fcfs-bot /opt/galxe-fcfs-bot
sudo chown -R ubuntu:ubuntu /opt/galxe-fcfs-bot
```

## 3. Install Python dependencies

```bash
cd /opt/galxe-fcfs-bot
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## 4. Confirm secrets

```bash
nano /opt/galxe-fcfs-bot/.env
```

It must contain:

```env
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_chat_id
```

## 5. Install the systemd service

```bash
sudo cp /opt/galxe-fcfs-bot/galxe-fcfs-bot.service /etc/systemd/system/galxe-fcfs-bot.service
sudo systemctl daemon-reload
sudo systemctl enable galxe-fcfs-bot
sudo systemctl start galxe-fcfs-bot
```

## 6. Check status and logs

```bash
sudo systemctl status galxe-fcfs-bot
sudo journalctl -u galxe-fcfs-bot -f
```

## Useful commands

```bash
sudo systemctl restart galxe-fcfs-bot
sudo systemctl stop galxe-fcfs-bot
sudo systemctl start galxe-fcfs-bot
```
