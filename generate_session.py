#!/usr/bin/env python3
"""
generate_session.py — run this ON YOUR LOCAL MACHINE (not Railway)

Creates a Telethon StringSession you paste into Railway TELETHON_SESSION.
OTP is much more reliable locally than on a remote host.

Usage:
  pip install telethon
  python generate_session.py
"""
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

print("=" * 50)
print("  Potato Telethon Session Generator")
print("  Run locally — then paste string into Railway")
print("=" * 50)

api_id = int(input("API_ID: ").strip())
api_hash = input("API_HASH: ").strip()

with TelegramClient(StringSession(), api_id, api_hash) as client:
    string = client.session.save()
    me = client.get_me()
    print()
    print("Logged in as:", me.first_name, f"(@{me.username})" if me.username else "")
    print()
    print("──── COPY EVERYTHING BELOW INTO Railway variable TELETHON_SESSION ────")
    print(string)
    print("──── END ────")
    print()
    print("After setting TELETHON_SESSION, redeploy. No OTP needed on Railway.")
