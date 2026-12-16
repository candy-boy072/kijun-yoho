#!/bin/zsh
# 平日の毎朝 7:30 に update_data.py を自動実行する設定（macOS launchd）を登録します。
# 解除するとき:  ./install_schedule.sh uninstall
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
LABEL="local.kijunkagaku-yohou"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PY="$(command -v python3)"

if [[ "$1" == "uninstall" ]]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "自動実行を解除しました"
  exit 0
fi

mkdir -p "$HOME/Library/LaunchAgents"
{
cat <<XML
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>$DIR/update_data.py</string></array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>StandardOutPath</key><string>$DIR/update.log</string>
  <key>StandardErrorPath</key><string>$DIR/update.log</string>
  <key>StartCalendarInterval</key><array>
XML
for wd in 1 2 3 4 5; do
  echo "    <dict><key>Weekday</key><integer>$wd</integer><key>Hour</key><integer>7</integer><key>Minute</key><integer>30</integer></dict>"
done
cat <<XML
  </array>
</dict></plist>
XML
} > "$PLIST"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "登録しました：平日 7:30 に自動更新（ログ: $DIR/update.log）"
