CommerceStack Cloudflare installation guide
Prepared December 26, 2026
How this works
Cloudflare Tunnel gives your site a public address while the app keeps running on your own computer or server. This app is a Python server that saves a database and uploads to local disk, so it won’t run unchanged on Cloudflare Pages or Workers.
The site is online only while that machine, the app and the tunnel are all running.
Before you start
You need Python 3.10 or newer and the unzipped project folder.
Secure the demo accounts first. In app.py, find seed_database and change admin123 and consumer123 to strong passwords. Then delete commerce.db so the accounts are created again. This also erases existing products and orders. Don’t upload your edited passwords to a public GitHub repo.
Step 1: Start the app
In the project folder (Windows PowerShell):
python -m pip install -r requirements.txt
python -c "import secrets; print(secrets.token_hex(32))"
$env:JWT_SECRET="paste-the-printed-value"
$env:SUPPORT_EMAIL="you@yourdomain.com"
$env:SMTP_HOST="smtp.gmail.com"
$env:SMTP_USER="youraddress@gmail.com"
$env:SMTP_PASSWORD="your-app-password"
python -m uvicorn app:app --host 127.0.0.1 --port 8000
On Mac or Linux, use export NAME="value" instead of $env:NAME="value". Set the email values for any public site. Without them, verification codes only print in your terminal.
Check that http://127.0.0.1:8000 opens, and leave this terminal running.
Step 2: Install cloudflared
•	Windows: winget install --id Cloudflare.cloudflared
•	Mac: brew install cloudflared
•	Linux: download the package from the Cloudflare setup guide
Open a new terminal and check it with cloudflared --version.
Step 3: Try a temporary address
No domain or account is needed for a quick test:
cloudflared tunnel --url http://localhost:8000
The terminal shows an address ending in trycloudflare.com. Anyone with it can reach your site. It changes each time and is meant for testing only. Press Ctrl+C to stop.
Step 4: Use your own domain
You need a free Cloudflare account and a domain added to it.
1.	In the Cloudflare dashboard, open the Tunnels page and select Create Tunnel.
2.	Name it, for example commercestack.
3.	Choose your operating system, then copy the install command shown. Run it in an administrator terminal (use sudo on Mac or Linux).
4.	Wait for the tunnel to show Healthy.
5.	Add a published application route. Pick a hostname such as shop.yourdomain.com and set the service to http://localhost:8000.
6.	Open your new address in a browser.
Keep the tunnel token private, since anyone who has it can run your tunnel.
Step 5: Protect the admin page
In Cloudflare Zero Trust, add an Access self-hosted application that allows only your email. Cover both the path admin.html and the path api/admin on your hostname. Protecting only the page leaves the admin API reachable.
Keeping it running
The installed tunnel runs as a service, but the app does not. Start it again after a restart, or set it up with Task Scheduler (Windows) or systemd (Linux). Turn off sleep on the machine.
Back up commerce.db and the uploads folder regularly.
Troubleshooting
•	502 Bad Gateway: the app isn’t running, or the port isn’t 8000.
•	Tunnel not Healthy: check the internet connection and that the cloudflared service is running.
•	No verification email: check the SMTP values and the terminal for an error.
•	Old design showing: press Ctrl+F5.
Before taking real orders
Card payments aren’t built yet, and approving a refund doesn’t return money. Don’t accept real customer payments until both are added.
