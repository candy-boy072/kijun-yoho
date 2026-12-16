#!/bin/zsh
# ダブルクリックすると、最新データに更新してから「基準価額てんき予報」を開きます。
cd "$(dirname "$0")" || exit 1

echo "☀️ 基準価額てんき予報：最新データを取得しています（1分ほどかかります）…"
echo
if python3 update_data.py; then
  echo
  echo "✅ 更新できました。ブラウザで開きます。"
else
  echo
  echo "⚠️ 更新に失敗しました（ネット接続などを確認してください）。前回のデータのまま開きます。"
fi

if [[ -z "$NO_OPEN" ]]; then
  open -a "Google Chrome" index.html 2>/dev/null || open index.html
  echo "（この黒い画面は閉じて大丈夫です）"
fi
