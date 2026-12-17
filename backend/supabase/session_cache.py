"""Bounded, short-lived cache of users already verified by Supabase Auth.

This never authenticates a token by decoding it. Entries can only be added after
Auth verification; the decoded expiry only SHORTENS the 30-second lifetime.
Every Data API request still carries the JWT for Supabase/RLS validation.
"""

import base64
import hashlib
import json
import math
import threading
import time
from collections import OrderedDict


class VerifiedUsers:
    def __init__(self, ttl=30, capacity=1024, clock=time.monotonic, wall_clock=time.time):
        self.ttl, self.capacity = ttl, capacity
        self.clock, self.wall_clock = clock, wall_clock
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def get(self, token):
        key = hashlib.sha256(token.encode()).digest()
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                return None
            deadline, expiry, user = entry
            if self.clock() >= deadline or self.wall_clock() >= expiry:
                self.entries.pop(key, None)
                return None
            self.entries.move_to_end(key)
            return dict(user)

    def put(self, token, user):
        # Opaque/malformed tokens aren't cached. They must go back to Auth.
        try:
            parts = token.split('.')
            if len(parts) != 3:
                return
            payload = parts[1]
            expiry = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))['exp']
            if isinstance(expiry, bool) or not isinstance(expiry, (int, float)) or not math.isfinite(expiry):
                return
            remaining = min(self.ttl, expiry - self.wall_clock())
            if remaining <= 0:
                return
        except (ValueError, KeyError, TypeError, UnicodeError):
            return
        key = hashlib.sha256(token.encode()).digest()
        with self.lock:
            self.entries[key] = (self.clock() + remaining, expiry, dict(user))
            self.entries.move_to_end(key)
            while len(self.entries) > self.capacity:
                self.entries.popitem(last=False)

    def discard(self, token):
        if token:
            with self.lock:
                self.entries.pop(hashlib.sha256(token.encode()).digest(), None)
