#!/bin/sh
input=$(cat)
now=$(date +%s)

# "3h12m" style countdown from a unix-epoch reset time
left() {
  [ -z "$1" ] && return
  d=$(( $1 - now ))
  [ "$d" -lt 0 ] && d=0
  if [ "$d" -ge 86400 ]; then printf '%dd%dh' $((d/86400)) $((d%86400/3600))
  elif [ "$d" -ge 3600 ]; then printf '%dh%dm' $((d/3600)) $((d%3600/60))
  else printf '%dm' $((d/60)); fi
}

five=$(echo "$input" | jq -r '.rate_limits.five_hour.used_percentage // empty')
fiver=$(echo "$input" | jq -r '.rate_limits.five_hour.resets_at // empty')
week=$(echo "$input" | jq -r '.rate_limits.seven_day.used_percentage // empty')
weekr=$(echo "$input" | jq -r '.rate_limits.seven_day.resets_at // empty')

model=$(echo "$input" | jq -r '.model.display_name // empty')
ctx=$(echo "$input" | jq -r '.context_window.used_percentage // empty')
effort=$(echo "$input" | jq -r '.effort.level // empty')
ctxsz=$(echo "$input" | jq -r '.context_window.context_window_size // empty')

out=""
[ -n "$model" ] && out="[$model${effort:+ · $effort}]"
[ -n "$ctx" ] && out="${out:+$out }ctx:$(printf '%.0f' "$ctx")%${ctxsz:+/$((ctxsz/1000))k}"
[ -n "$five" ] && out="${out:+$out }5h:$(printf '%.0f' "$five")% (↻$(left "$fiver"))"
[ -n "$week" ] && out="${out:+$out }7d:$(printf '%.0f' "$week")% (↻$(left "$weekr"))"
echo "$out"
