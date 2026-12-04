# InstaDrop

A small web app for moving text and files between devices.

## What it does

- Share text behind a six digit PIN. The text expires after the time you choose, from 6 minutes to 24 hours.
- Send files directly from one browser to another using WebRTC. Files are not stored on the server.
- Show a QR code so a phone can open the transfer quickly.

## Setup

    git clone https://github.com/dhamejanishivam/share.git
    cd share
    pip install flask flask-socketio
    python app.py

The app listens on port 5003. Open http://localhost:5003

## Usage

Text: paste the text, choose how long it should live, press Send, then share the PIN. The receiver enters the PIN and presses Get.

Files: open the site on both devices, start a transfer on one device, and join it on the other. The file travels directly between the two browsers.

## Limits

- Shared text is capped at 100 KB.
- New texts are limited to 60 per hour per IP address.
- Wrong PIN entries are limited to 20 per 10 minutes per IP address. A correct PIN always works.

## Notes

The SQLite database instadrop.db is created on first run and is not tracked in this repository.
