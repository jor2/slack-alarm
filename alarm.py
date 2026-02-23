#!/usr/bin/env python3
"""
Slack Alarm (Slack Log Monitor)

Monitors the Slack desktop app's own log file for new notifications.
Alarms on all DMs and on any message in monitored channels.
Plays a looping alarm until you click "Acknowledge" on a macOS popup.

No Slack app, tokens, or admin approval needed.
Works even when IBM Enterprise Slack redacts notification content,
because it uses the channel ID (not redacted) to detect DMs vs channels.

Usage:
    python3 alarm.py            # Run the alarm monitor
    python3 alarm.py --test     # Show recent notifications from the log
"""

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

CONFIG_PATH = Path(__file__).parent / "config.json"
SLACK_LOG = Path.home() / "Library" / "Application Support" / "Slack" / "logs" / "default" / "browser.log"


# ── Configuration ──────────────────────────────────────────────────────────────

def load_config():
    if not CONFIG_PATH.exists():
        print("ERROR: config.json not found next to alarm.py.")
        sys.exit(1)
    with open(CONFIG_PATH) as f:
        return json.load(f)


# ── Log Parsing ────────────────────────────────────────────────────────────────

def parse_notification_block(lines):
    """Parse a NEW_NOTIFICATION JSON block from the log.
    Returns a dict with the notification fields, or None."""
    json_str = ""
    brace_depth = 0
    started = False

    for line in lines:
        stripped = line.strip()
        if stripped == "{":
            started = True
        if started:
            json_str += line + "\n"
            brace_depth += stripped.count("{") - stripped.count("}")
            if brace_depth == 0:
                break

    if not json_str:
        return None

    try:
        return json.loads(json_str)
    except json.JSONDecodeError:
        return None


def extract_notifications_from_log(log_path):
    """Read the log file and extract all NEW_NOTIFICATION entries."""
    notifications = []
    try:
        with open(log_path, "r", errors="replace") as f:
            lines = f.readlines()
    except FileNotFoundError:
        return notifications

    i = 0
    while i < len(lines):
        if "Store: NEW_NOTIFICATION" in lines[i]:
            timestamp_match = re.match(r"\[([^\]]+)\]", lines[i])
            timestamp = timestamp_match.group(1) if timestamp_match else "?"

            # Collect subsequent lines for JSON
            notif = parse_notification_block(lines[i + 1:])
            if notif:
                notif["_timestamp"] = timestamp
                notifications.append(notif)
        i += 1

    return notifications


# ── Alarm ──────────────────────────────────────────────────────────────────────

class SlackAlarm:
    def __init__(self, config):
        self.alarm_on_all_dms = config.get("alarm_on_all_dms", True)
        # monitored_channels is a dict of {channel_id: display_name}
        self.monitored_channels = config.get("monitored_channels", {})
        self.ignored_channels = config.get("ignored_channels", {})
        self.alarm_sound = config.get("alarm_sound", "/System/Library/Sounds/Funk.aiff")
        self._alarm_proc = None
        self._alarm_lock = threading.Lock()
        self._seen_ids = set()
        self._file_pos = 0

        # Initialize: mark all existing notifications as seen
        self._scan_existing()

    def _scan_existing(self):
        """Record IDs of all current notifications so we only alarm on new ones."""
        if not SLACK_LOG.exists():
            return
        with open(SLACK_LOG, "r", errors="replace") as f:
            content = f.read()
            self._file_pos = len(content.encode("utf-8", errors="replace"))

        for notif in extract_notifications_from_log(SLACK_LOG):
            nid = notif.get("id", "")
            if nid:
                self._seen_ids.add(nid)

    def _should_alarm(self, notif):
        """Check if a notification should trigger the alarm.

        Channel ID prefixes:
          D = DM
          C = public channel
          G = group DM or private channel
        """
        channel = notif.get("channel", "")

        # Check ignored channels
        if channel in self.ignored_channels:
            return None

        # Check monitored channels
        if channel in self.monitored_channels:
            return f"#{self.monitored_channels[channel]}"

        # Check DMs and group DMs (D = DM, G = group DM / private channel)
        if self.alarm_on_all_dms and (channel.startswith("D") or channel.startswith("G")):
            return "Group DM" if channel.startswith("G") else "DM"

        return None

    def _trigger_alarm(self, reason, notif):
        """Play alarm on loop and show macOS popup until acknowledged."""
        with self._alarm_lock:
            if self._alarm_proc is not None:
                return
            self._alarm_proc = subprocess.Popen(
                ["bash", "-c", f'while true; do afplay "{self.alarm_sound}"; done'],
                preexec_fn=os.setsid,
            )

        # Build popup text from available (possibly redacted) fields
        title = notif.get("title", "")
        content = notif.get("content", "")
        author = notif.get("authorName", "")
        channel = notif.get("channel", "")

        # Use channel name alias if available, then non-redacted title, then channel ID
        channel_name = self.monitored_channels.get(channel, "")
        if title != "[REDACTED]":
            display_from = title
        elif channel_name:
            display_from = f"#{channel_name}"
        else:
            display_from = channel

        if content != "[REDACTED]" and content:
            display_body = content[:300]
        else:
            display_body = "Open Slack to view message"

        safe_from = display_from.replace("\\", "\\\\").replace('"', '\\"')
        safe_body = display_body.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

        osascript = (
            f'display dialog "Slack [{reason}]\\nFrom: {safe_from}\\n\\n{safe_body}" '
            f'with title "Slack Alarm" buttons {{"Acknowledge"}} '
            f'default button "Acknowledge" with icon caution'
        )
        subprocess.run(["osascript", "-e", osascript])

        with self._alarm_lock:
            if self._alarm_proc:
                try:
                    os.killpg(os.getpgid(self._alarm_proc.pid), signal.SIGTERM)
                except ProcessLookupError:
                    pass
                self._alarm_proc = None
        print("    Acknowledged\n")

    def poll(self):
        """Check for new notifications appended to the log."""
        if not SLACK_LOG.exists():
            return

        try:
            file_size = SLACK_LOG.stat().st_size
        except OSError:
            return

        if file_size < self._file_pos:
            # Log was rotated/truncated — reset
            self._file_pos = 0

        if file_size == self._file_pos:
            return  # No new data

        try:
            with open(SLACK_LOG, "r", errors="replace") as f:
                f.seek(self._file_pos)
                new_content = f.read()
                self._file_pos = f.tell()
        except OSError:
            return

        # Parse new content for notifications
        lines = new_content.splitlines()
        i = 0
        while i < len(lines):
            if "Store: NEW_NOTIFICATION" in lines[i]:
                timestamp_match = re.match(r"\[([^\]]+)\]", lines[i])
                timestamp = timestamp_match.group(1) if timestamp_match else "?"

                notif = parse_notification_block(lines[i + 1:])
                if notif:
                    nid = notif.get("id", "")
                    if nid and nid not in self._seen_ids:
                        self._seen_ids.add(nid)
                        notif["_timestamp"] = timestamp
                        reason = self._should_alarm(notif)
                        if reason:
                            channel = notif.get("channel", "?")
                            print(f"  ALARM [{reason}]  channel={channel}  id={nid}")
                            threading.Thread(
                                target=self._trigger_alarm,
                                args=(reason, notif),
                                daemon=True,
                            ).start()
            i += 1

    def run(self):
        """Main loop."""
        print("Slack Alarm running (monitoring Slack desktop log)")
        print(f"  Log:      {SLACK_LOG}")
        dm_status = "all DMs" if self.alarm_on_all_dms else "no DMs"
        ch_list = ", ".join(f"#{name}" for name in self.monitored_channels.values()) or "none"
        ig_list = ", ".join(self.ignored_channels.values()) or "none"
        print(f"  DMs:      {dm_status}")
        print(f"  Channels: {ch_list}")
        print(f"  Ignored:  {ig_list}")
        print(f"  Sound:    {self.alarm_sound}")
        print("  Ctrl+C to quit\n")
        print("Waiting for messages...\n")

        try:
            while True:
                self.poll()
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nStopped.")


# ── Test Mode ──────────────────────────────────────────────────────────────────

def test_mode():
    """Show recent notifications from the Slack log."""
    if not SLACK_LOG.exists():
        print(f"ERROR: Slack log not found at {SLACK_LOG}")
        print("Make sure Slack desktop app is installed and has been opened at least once.")
        sys.exit(1)

    print(f"Log file: {SLACK_LOG}\n")

    notifications = extract_notifications_from_log(SLACK_LOG)
    if not notifications:
        print("No notifications found in the log.")
        print("You may need to receive a Slack message first.")
        return

    config = load_config()
    monitored = config.get("monitored_channels", {})
    ignored = config.get("ignored_channels", {})
    alarm_dms = config.get("alarm_on_all_dms", True)

    # Show last 15
    recent = notifications[-15:]
    print(f"Last {len(recent)} notification(s) from log:\n")

    for notif in recent:
        ts = notif.get("_timestamp", "?")
        channel = notif.get("channel", "?")
        nid = notif.get("id", "?")
        title = notif.get("title", "?")
        content = notif.get("content", "")
        author = notif.get("authorName", "?")
        silent = notif.get("silent", False)

        # Would this trigger an alarm?
        reason = None
        if channel in ignored:
            reason = None
        elif channel in monitored:
            reason = f"#{monitored[channel]}"
        elif alarm_dms and (channel.startswith("D") or channel.startswith("G")):
            reason = "Group DM" if channel.startswith("G") else "DM"

        marker = f" << ALARM ({reason})" if reason else ""
        silent_tag = " [silent]" if silent else ""

        print(f"  [{ts}]{silent_tag}{marker}")
        print(f"    channel: {channel}")
        print(f"    title:   {title}")
        print(f"    author:  {author}")
        if content and content != "[REDACTED]":
            print(f"    content: {content[:120]}")
        print()

    # Show unique channel IDs for reference
    channels = {}
    for n in notifications:
        ch = n.get("channel", "")
        name = n.get("channelName", "")
        if ch and ch not in channels:
            channels[ch] = name

    print("--- Channel IDs seen in log (for config.json) ---\n")
    for ch_id, ch_name in sorted(channels.items()):
        prefix = "DM" if ch_id.startswith("D") else "channel"
        display_name = ch_name if ch_name != "[REDACTED]" else ""
        print(f"  {ch_id}  ({prefix}) {display_name}")
    print()


# ── Main ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    config = load_config()

    if "--test" in sys.argv:
        test_mode()
    else:
        alarm = SlackAlarm(config)
        alarm.run()
