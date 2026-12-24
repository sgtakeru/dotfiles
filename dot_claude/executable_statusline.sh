#!/bin/sh
# Claude Code の statusline。stdin の JSON から作業ディレクトリ、モデル、effort、コンテキスト使用率を表示する。
# 使用量（rate_limits）は、cos-status ui が読めるようにセッションごとに控える。
input=$(cat)
printf '%s' "$input" | jq -r '
  (.workspace.current_dir // .cwd // "") as $dir
  | ($dir | if startswith(env.HOME) then "~" + ltrimstr(env.HOME) else . end) as $short
  | "\u001b[01;34m\($short)\u001b[00m  \u001b[01;32m\(.model.display_name // "?")\u001b[00m"
    + (if .effort.level then " (\(.effort.level))" else "" end)
    + "  ctx \((.context_window.used_percentage // 0) | floor)%"
'

# 止まっているセッションも古い値のまま呼ばれるので、値と一緒に、受け取った時刻 at（分からなければ null）を控える。
# 応答の時刻は、キャッシュの期限から有効期間を引いて求める。sure は、応答から求めた確かな時刻かどうか。
dir="${COS_HOME:-$HOME/cos}/usage"
{
  id=$(printf '%s' "$input" | jq -r '.session_id // "" | gsub("[^A-Za-z0-9-]"; "")')
  if [ -n "$id" ]; then
    old=$(cat "$dir/$id.json")
    new=$(printf '%s' "$input" | jq -c --arg old "$old" '
      def window: if (.used_percentage | type) == "number" and (.resets_at | type) == "number"
        then {used_percentage, resets_at} else null end;
      (now | floor) as $now
      | (($old | fromjson? | select(type == "object" and has("at"))) // null) as $p
      | (.rate_limits // {} | {five_hour: (.five_hour | window), seven_day: (.seven_day | window)}) as $w
      | ({"5m": 300, "1h": 3600}[.prompt_cache.ttl // ""]) as $ttl
      | (if $ttl and .prompt_cache.expires_at then .prompt_cache.expires_at - $ttl | select(. <= $now + 5) else null end // null) as $answered
      | (["five_hour", "seven_day"] | all(. as $k | $w[$k] == null or $w[$k] == $p[$k])) as $same
      | if $w.five_hour == null and $w.seven_day == null then ($p // {at: null, sure: false}) + {absent: true}
        else
          (if $answered and ($p.at == null or $answered > $p.at) then {at: $answered, sure: true}
           elif $p == null then {at: null, sure: false}
           elif $same and ($p.absent | not) then {at: $p.at, sure: $p.sure}
           else {at: $now, sure: false} end)
          + ($w | with_entries(.key as $k | .value //= (($p[$k] | select(. != null and .resets_at <= $now)) // null)))
        end')
    if [ -n "$new" ] && [ "$new" != "$old" ]; then
      mkdir -p "$dir" && printf '%s\n' "$new" > "$dir/$id.tmp$$" && mv -f "$dir/$id.tmp$$" "$dir/$id.json"
      find "$dir" -type f -mtime +7 -delete
    fi
  fi
} 2>/dev/null
exit 0
