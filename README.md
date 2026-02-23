# Slack Alarm

A lightweight macOS alarm that monitors the Slack desktop app's log file for new notifications. Plays a looping alarm sound and shows a macOS dialog until you acknowledge it.

## Why?

- No Slack API tokens, apps, or admin approval needed
- Works even when enterprise Slack redacts notification content
- Uses channel IDs from Slack's local log file to detect DMs vs channels

## Features

- Alarm on all DMs and group DMs
- Alarm on specific monitored channels
- Ignore noisy channels (e.g. bot DMs like Outlook Calendar)
- Looping alarm sound with macOS acknowledge popup
- Test mode to inspect recent notifications and discover channel IDs

## Setup

1. Clone the repo:
   ```bash
   git clone https://github.com/jor2/slack-alarm.git
   cd slack-alarm
   ```

2. Copy the example config:
   ```bash
   cp config.example.json config.json
   ```

3. Edit `config.json`:
   - Set `alarm_on_all_dms` to `true` or `false`
   - Add channel IDs to `monitored_channels` (use test mode to find IDs)
   - Add channel IDs to `ignored_channels` for bots/channels you want to skip
   - Set `alarm_sound` to the path of your preferred `.wav` file (falls back to a macOS system sound)

4. Run test mode to discover channel IDs from your Slack log:
   ```bash
   python3 alarm.py --test
   ```

5. Run the alarm:
   ```bash
   python3 alarm.py
   ```

## Config

| Key | Description |
|-----|-------------|
| `alarm_on_all_dms` | Alarm on all DMs and group DMs (`D` and `G` prefix channels) |
| `monitored_channels` | Map of channel ID to display name for channels to alarm on |
| `ignored_channels` | Map of channel ID to display name for channels to never alarm on |
| `alarm_sound` | Path to a sound file to loop when alarming |

## How It Works

Slack's desktop app writes notification events to `~/Library/Application Support/Slack/logs/default/browser.log`. This script tails that log, parses `NEW_NOTIFICATION` JSON blocks, and triggers an alarm based on your config.

## Requirements

- macOS (uses `afplay` and `osascript`)
- Slack desktop app
- Python 3
