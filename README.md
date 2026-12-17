# Shabbos Lights

Controls your Kasa switches, dimmers and plugs (HS200, HS220, EP10, HS107 and similar) directly over your home Wi-Fi (no Kasa app, no TP-Link cloud) and runs your **Shabbos & Yom Tov plan automatically** on every Shabbos and Yom Tov. It knows the Jewish calendar for outside Israel, including two-day Yom Tov and Yom Tov next to Shabbos.

## What you need
- Raspberry Pi 4 or 5 (2GB or more) kit with the official power supply and a case, e.g. CanaKit Raspberry Pi 4 4GB Starter PRO Kit
- A **high-endurance** microSD card, 32GB or more (SanDisk High Endurance or Samsung PRO Endurance)
- A computer to prepare the memory card once (Windows or Mac)
- Optional: a small battery backup (UPS) for the Pi and router

## Step 1: Prepare the memory card (about 15 min)
1. On your computer, install **Raspberry Pi Imager** from raspberrypi.com/software.
2. Put the microSD card in your computer (use the USB card reader from the kit). Anything already on the card will be erased.
3. In Imager choose: Device **Raspberry Pi 4** (or 5, whichever you have), OS **Raspberry Pi OS Lite (64-bit)** (under "Raspberry Pi OS (other)"), and your card.
4. When it asks to customize settings, choose **Edit settings**:
   - Hostname: `shabbos-lights`
   - Username and password: choose your own and write them down
   - Wi-Fi: your home Wi-Fi name and password (the same Wi-Fi your Kasa switches use)
   - Time zone: `America/New_York`
   - On the **Services** tab: turn on **SSH** with password login
5. Write the card, put it in the Pi, and plug the Pi in next to your router. Wait 3 minutes.

## Step 2: Install the app (about 10 min)
From your Windows or Mac computer:
1. Open **Terminal** (Mac) or **PowerShell** (Windows) and connect to the Pi:
   ```
   ssh YOUR-USERNAME@shabbos-lights.local
   ```
   Type `yes` if it asks about a fingerprint, then your Pi password.
2. Paste these three lines:
   ```
   sudo apt-get install -y git
   git clone https://github.com/ymumagic-ui/shabbos-lights.git
   bash shabbos-lights/install.sh
   ```
   At the end it prints the address to open.

**To update later** (after I make changes):
```
ssh YOUR-USERNAME@shabbos-lights.local
cd shabbos-lights && git pull && bash update.sh
```

## Step 3: Set it up on your Pixel
1. On your Pixel (on home Wi-Fi), open Chrome and go to **http://shabbos-lights.local**
2. Chrome menu (⋮) → **Add to Home screen**, so it opens like an app.
3. **Lights** tab: your switches should be listed. If not, tap **Find devices**. Tap **Edit** next to a name to rename it or put it in groups. A plug with two outlets (like the HS107) shows up as two separate devices. Under **Groups**, tap **+ New group** to put lights together (e.g. "Bathrooms"). You can switch a group with one tap and use it in any schedule.
4. **Shabbos** tab: add your plan.
   - **On/off time**: turn lights on or off at a time, on the *First night* (Erev), *In-between days*, and/or the *Last day*.
   - **Keep on/off loop**: checks every few minutes and switches back any light someone changed, from a start time on the first night until an end time on the last day. Use *Off* for the kids' rooms and *On* for lights that should stay on, like bathrooms.
5. **Weekday** tab: your regular schedules. These pause automatically over Shabbos and Yom Tov.
6. **Upcoming** tab: tap any Shabbos or Yom Tov to see exactly what will happen, hour by hour. Turn its switch off to skip it (e.g. when you're away).
7. **Settings**: set up phone alerts (below) and check the times when the weekday schedule pauses and resumes.

## Phone alerts (recommended)
1. Install **ntfy** from the Play Store.
2. Tap **+** and subscribe to a topic name you make up that's hard to guess, e.g. `lights-inwood-7k2q`. (Anyone who knows the name can see the alerts, so don't use a simple name.)
3. Enter the same name in Settings → Phone alerts, save, and tap **Send test alert**.

You'll get a check on Erev Shabbos/Yom Tov (default 12:00 PM) saying whether all switches are responding, and an alert if a switch stops responding.

## Good to know
- **Give each switch a fixed address** if your router allows it ("DHCP reservation"). It's not required (the app searches again if a switch moves), but it makes things more reliable.
- **Turn off Kasa app schedules** for these switches so the two don't fight.
- **If a switch doesn't show up or doesn't respond**, its firmware may need your TP-Link login: Settings → TP-Link account.
- If the Pi restarts in the middle of Shabbos (e.g. power outage), the app puts each light back the way your plan says it should be.
- **Firmware updates:** TP-Link has changed how switches talk on the network before. Avoid updating switch firmware in the Kasa app unless needed, and if you do, check the Lights tab afterwards.
- **Backup:** open http://shabbos-lights.local/api/backup and save the page; it has all your schedules.

## For troubleshooting
```
sudo systemctl status shabbos-lights        # is it running?
sudo journalctl -u shabbos-lights -n 100    # recent log
sudo systemctl restart shabbos-lights       # restart
```
Try it without real switches (on any computer): `KASA_FAKE=1 venv/bin/uvicorn app.main:app --port 8000`
