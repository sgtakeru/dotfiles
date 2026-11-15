#!/bin/sh
# Claude Code の statusline。stdin の JSON から作業ディレクトリ、モデル、effort、コンテキスト使用率を表示する。
jq -r '
  (.workspace.current_dir // .cwd // "") as $dir
  | ($dir | if startswith(env.HOME) then "~" + ltrimstr(env.HOME) else . end) as $short
  | "\u001b[01;34m\($short)\u001b[00m  \u001b[01;32m\(.model.display_name // "?")\u001b[00m"
    + (if .effort.level then " (\(.effort.level))" else "" end)
    + "  ctx \((.context_window.used_percentage // 0) | floor)%"
'
