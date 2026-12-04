"""Production server config.

IMPORTANT: one worker, several threads. The slot lock, rate limiter and
calendar cache live in memory, so booking safety depends on a single process.
One worker handles this garage's traffic comfortably; scale with threads, not workers.
"""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
workers = 1
threads = 8
timeout = 30
accesslog = "-"
errorlog = "-"
