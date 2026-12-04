from flask import Flask, render_template, request, jsonify
from flask_socketio import SocketIO, emit, join_room
import sqlite3
import secrets
import string
import time
from datetime import datetime, timedelta

app = Flask(__name__)
socketio = SocketIO(app, cors_allowed_origins="*", ping_timeout=120, ping_interval=25)

DB_FILE = "instadrop.db"

# --- Inbox / abuse limits ------------------------------------------------
# A PIN is only 6 digits, so a script could otherwise try every value.
# Only FAILED lookups are counted, and a successful lookup clears the count,
# so a real visitor who types the right PIN is never blocked.
PIN_FAIL_LIMIT = 20          # failed PIN attempts allowed per IP
PIN_FAIL_WINDOW = 600        # within this many seconds (10 minutes)
SEND_LIMIT = 60              # new texts per IP per hour
SEND_WINDOW = 3600
MAX_TEXT_BYTES = 100_000     # ~100 KB per shared text

def init_db():
    with sqlite3.connect(DB_FILE) as conn:
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS shared_text
                     (pin TEXT PRIMARY KEY, content TEXT, expires_at DATETIME)''')
        c.execute('''CREATE TABLE IF NOT EXISTS pin_failures
                     (ip TEXT NOT NULL, ts REAL NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS send_events
                     (ip TEXT NOT NULL, ts REAL NOT NULL)''')
        c.execute('CREATE INDEX IF NOT EXISTS idx_pin_failures ON pin_failures (ip, ts)')
        c.execute('CREATE INDEX IF NOT EXISTS idx_send_events ON send_events (ip, ts)')
        conn.commit()

init_db()


def client_ip():
    # Visitors arrive through the Cloudflare tunnel, so request.remote_addr is
    # 127.0.0.1 for everyone. Cloudflare sets the real visitor IP here.
    forwarded = request.headers.get('CF-Connecting-IP', '').strip()
    if forwarded and ',' not in forwarded and len(forwarded) <= 45:
        return forwarded
    return request.remote_addr or 'unknown'


def pin_lookup_blocked(conn, ip, now):
    row = conn.execute(
        "SELECT COUNT(*) FROM pin_failures WHERE ip = ? AND ts > ?",
        (ip, now - PIN_FAIL_WINDOW),
    ).fetchone()
    return (row[0] if row else 0) >= PIN_FAIL_LIMIT


def record_pin_failure(conn, ip, now):
    conn.execute("DELETE FROM pin_failures WHERE ts <= ?", (now - PIN_FAIL_WINDOW,))
    conn.execute("INSERT INTO pin_failures (ip, ts) VALUES (?, ?)", (ip, now))
    conn.commit()


def clear_pin_failures(conn, ip):
    conn.execute("DELETE FROM pin_failures WHERE ip = ?", (ip,))
    conn.commit()


def send_blocked(conn, ip, now):
    row = conn.execute(
        "SELECT COUNT(*) FROM send_events WHERE ip = ? AND ts > ?",
        (ip, now - SEND_WINDOW),
    ).fetchone()
    return (row[0] if row else 0) >= SEND_LIMIT


def record_send(conn, ip, now):
    conn.execute("DELETE FROM send_events WHERE ts <= ?", (now - SEND_WINDOW,))
    conn.execute("INSERT INTO send_events (ip, ts) VALUES (?, ?)", (ip, now))
    conn.commit()

def clean_db(conn):
    c = conn.cursor()
    c.execute("DELETE FROM shared_text WHERE expires_at <= datetime('now', 'utc')")
    conn.commit()

def generate_pin(conn):
    c = conn.cursor()
    while True:
        # secrets, not random: predictable PINs would let one user guess another's.
        pin = ''.join(secrets.choice(string.digits) for _ in range(6))
        c.execute("SELECT 1 FROM shared_text WHERE pin = ?", (pin,))
        if not c.fetchone():
            return pin

@app.route('/')
def index():
    return render_template('index.html')

# --- TEXT SHARE API --- #
@app.route('/api/text/send', methods=['POST'])
def send_text():
    data = request.json or {}
    content = data.get('text', '')
    hours = float(data.get('hours', 1))

    if not isinstance(content, str):
        return jsonify({'error': 'No text provided'}), 400

    content = content.strip()

    if not content:
        return jsonify({'error': 'No text provided'}), 400
    if len(content.encode('utf-8')) > MAX_TEXT_BYTES:
        return jsonify({'error': 'Text is too long to share'}), 413
    if hours > 24 or hours < 0.1:
        hours = 1

    ip = client_ip()
    now = time.time()

    with sqlite3.connect(DB_FILE) as conn:
        clean_db(conn)

        if send_blocked(conn, ip, now):
            return jsonify({'error': 'Too many shares from this address. Please try again later.'}), 429

        pin = generate_pin(conn)
        expires_at = (datetime.utcnow() + timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')

        c = conn.cursor()
        c.execute("INSERT INTO shared_text (pin, content, expires_at) VALUES (?, ?, ?)",
                  (pin, content, expires_at))
        conn.commit()

        record_send(conn, ip, now)

    return jsonify({'pin': pin})


@app.route('/api/text/receive/<pin>', methods=['GET'])
def receive_text(pin):
    ip = client_ip()
    now = time.time()

    with sqlite3.connect(DB_FILE) as conn:
        clean_db(conn)

        c = conn.cursor()
        c.execute("SELECT content FROM shared_text WHERE pin = ?", (pin,))
        row = c.fetchone()

        if row:
            # A correct PIN always works, even if this address is throttled,
            # and it clears the failure count.
            clear_pin_failures(conn, ip)
            return jsonify({'text': row[0]})

        # Only wrong guesses count against the limit.
        if pin_lookup_blocked(conn, ip, now):
            return jsonify({'error': 'Too many wrong attempts. Please wait a few minutes and try again.'}), 429

        record_pin_failure(conn, ip, now)

    return jsonify({'error': 'Invalid or expired PIN'}), 404
        


# --- WEBRTC SIGNALING LOGIC --- #
@socketio.on('join')
def on_join(data):
    room = data['room']
    join_room(room)
    emit('peer_joined', data, to=room)


@socketio.on('signal')
def on_signal(data):
    emit('signal', data, to=data['room'])

if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=5003)