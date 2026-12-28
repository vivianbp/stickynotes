#!/usr/bin/env bash
# Tests for the Claude-in-tmux pieces against a THROWAWAY tmux server, fake HOME, fake `claude` and a scratch board server.
# Never touches your real tmux session, registry, map or board. Needs tmux, zsh, python3, curl.   Usage: tmux/test.sh [-v]
set -uo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; FAIL=0; VERBOSE=0; [[ ${1:-} == -v ]] && VERBOSE=1
# Isolation: $TMUX would override TMUX_TMPDIR (a "throwaway" server inside the real tmux is not one), so unset it.
unset TMUX; export HOME="$T/home" TMUX_TMPDIR="$T/tmp" XDG_STATE_HOME="" XDG_CONFIG_HOME="" CLAUDE_ROUTE_MAP="$T/home/.config/stickynotes/claude-map.json"
unset XDG_STATE_HOME XDG_CONFIG_HOME
export PATH="$T/bin:$PATH"
mkdir -p "$T/bin" "$T/tmp" "$HOME/.config/stickynotes" "$HOME/projects/alpha" "$HOME/projects/busy-one" "$HOME/projects/other" "$HOME/projects/evil-31mred-proj" "$HOME/projects/linkedproj"
ln -s projects "$HOME/linked"   # a symlinked projects folder, for the whoami test
cleanup() { tmux kill-server 2>/dev/null; [[ -n ${SRV:-} ]] && kill "$SRV" 2>/dev/null; [[ -n ${WPID:-} ]] && kill "$WPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
if tmux list-sessions >/dev/null 2>&1; then echo "refusing to run: a tmux server answers in the isolated environment"; exit 2; fi
ok()  { echo "PASS $1"; }
bad() { echo "FAIL $1${2:+: $2}"; FAIL=$((FAIL+1)); }
check() { local name="$1" got="$2" want="$3"; if [[ $got == *"$want"* ]]; then ok "$name"; else bad "$name" "wanted [$want], got [$got]"; fi; }
nocheck() { local name="$1" got="$2" bad_="$3"; if [[ $got != *"$bad_"* ]]; then ok "$name"; else bad "$name" "did not want [$bad_], got [$got]"; fi; }
R="$REPO/tmux/claude-route"; Z="$REPO/tmux/claude-tmux.zsh"

cat > "$T/bin/claude" <<'F'
#!/bin/sh
case "$(basename "$PWD")" in busy-one) echo "working... esc to interrupt"; sleep 600;; *) echo "fake claude ready"; exec cat;; esac
F
chmod +x "$T/bin/claude"

PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')
cat > "$T/board.json" <<E2
{"v":2,"projects":[
 {"id":"pa","name":"Alpha","desc":"","tickets":[{"id":"t1","title":"first","sel":true,"pri":2}]},
 {"id":"pb","name":"Busy","desc":"","tickets":[{"id":"t2","title":"second","sel":true,"pri":2}]},
 {"id":"pe","name":"Evil\n\u001b[31mred\u0003 \u202eproj","desc":"","tickets":[{"id":"t3","title":"third","sel":true,"pri":2}]},
 {"id":"pj","name":"\u65e5\u672c\u8a9e","desc":"","tickets":[]}]}
E2
python3 -I "$REPO/server/server.py" --port "$PORT" --data "$T/board.json" >"$T/server.log" 2>&1 & SRV=$!
export STICKY_URL="http://127.0.0.1:$PORT"
for _ in 1 2 3 4 5 6 7 8 9 10; do curl -sf "$STICKY_URL/api/board?since=0" >/dev/null && break; sleep .3; done
cat > "$CLAUDE_ROUTE_MAP" <<E2
{"session":"claude","projects":{"Alpha":{"dir":"$HOME/projects/alpha","also":["$HOME/projects/other"]},"Busy":{"dir":"$HOME/projects/busy-one","also":[]}}}
E2

# --- map and whoami
check "whoami from the project folder" "$(cd "$HOME/projects/alpha" && python3 "$R" whoami)" "Alpha"
check "whoami from an 'also' folder" "$(cd "$HOME/projects/other" && python3 "$R" whoami)" "Alpha"
check "whoami from an unmapped folder prints nothing" "[$(cd "$T" && python3 "$R" whoami)]" "[]"
check "map lists both projects" "$(python3 "$R" map)" "Busy"

# --- a project added before its folder exists gets the folder once it does (the map entry used to stay "dir": null forever)
python3 -I -c "
import json,sys; p=sys.argv[1]; b=json.load(open(p)); b['projects'].append({'id':'pl','name':'Late','desc':'','tickets':[]}); json.dump(b,open(p,'w'))" "$T/board.json"; sleep 1.2
check "sync adds a project without a folder as dir null" "$(python3 "$R" sync)" "no folder"
mkdir -p "$HOME/projects/late"
check "sync fills in the folder once it exists" "$(python3 "$R" sync)" "$HOME/projects/late"
check "the map now has the folder" "$(python3 "$R" map)" "$HOME/projects/late"

# --- start windows with the real cc functions (ccdd) through claude-route ensure
python3 "$R" ensure >"$T/ensure.log" 2>&1; sleep 3
W="$(tmux list-windows -t claude -F '#{@ccdir}' 2>/dev/null)"
check "ensure started the Alpha window" "$W" "$HOME/projects/alpha"
check "ensure started the Busy window" "$W" "$HOME/projects/busy-one"
check "ccls shows the registered dirs as live" "$(zsh -c "source $Z && ccls")" "live     $HOME/projects/alpha"

# --- send
check "send --dry-run does not type" "$(python3 "$R" send t1 --dry-run)" "would type"
python3 "$R" send t1 >"$T/send1.log" 2>&1; sleep 1
WA=$(tmux list-windows -t claude -F '#{window_id} #{@ccdir}' | awk -v d="$HOME/projects/alpha" '$2==d{print $1}')
check "send typed the work prompt into the right window" "$(tmux capture-pane -p -t "$WA")" "work on selected"
check "send names the ticket's project" "$(cat "$T/send1.log")" "Alpha"
OUT="$(python3 "$R" send t2 2>&1)"; check "send refuses a busy Claude" "$OUT" "busy"
OUT="$(python3 "$R" send t2 --force 2>&1)"; check "send --force types anyway" "$OUT" "sent to window"

# --- registry, snapshot, restore
cc_snap() { zsh -c "source $Z && cc-snapshot"; }
cc_snap; check "cc-snapshot lists live dirs" "$(cat "$HOME/.local/state/claude-tmux/last" 2>/dev/null)" "$HOME/projects/alpha"
tmux kill-server; sleep .5
zsh -c "source $Z && ccall -d" >"$T/ccall.log" 2>&1; sleep 2
check "ccall -d restores the windows after the server died" "$(tmux list-windows -t claude -F '#{@ccdir}' 2>/dev/null)" "$HOME/projects/alpha"

# --- resume after a usage limit (a made-up Claude session file and transcript for the Alpha window)
read -r RW RP RPID < <(tmux list-panes -s -t claude -F '#{window_id} #{pane_id} #{pane_pid} #{@ccdir}' | awk -v d="$HOME/projects/alpha" '$4==d{print $1, $2, $3}')
mkdir -p "$HOME/.claude/sessions" "$HOME/.claude/projects/x"
echo "{\"pid\":$RPID,\"sessionId\":\"s1\",\"status\":\"idle\",\"tmux\":\"claude:$RW.$RP\"}" > "$HOME/.claude/sessions/$RPID.json"
limit() { echo "{\"type\":\"assistant\",\"uuid\":\"u1\",\"isApiErrorMessage\":true,\"apiError\":\"usage_limit_reached\",\"quotaLimits\":{\"resetsAt\":$(($(date +%s)+$1))}}" > "$HOME/.claude/projects/x/s1.jsonl"; }
prompt() { tmux send-keys -t "$RW" C-u; tmux send-keys -t "$RW" -l "❯ $1"; tmux send-keys -t "$RW" Enter; sleep .5; }
limit -600; prompt ""
check "resume --dry-run finds the stopped window" "$(python3 "$R" resume --dry-run)" "would continue $HOME/projects/alpha"
limit 600;  check "resume waits for the reset" "[$(python3 "$R" resume --dry-run)]" "[]"
limit -60;  check "resume leaves Claude's own auto-continue time to act" "[$(python3 "$R" resume --dry-run)]" "[]"
limit -600; prompt "half written"; check "resume never types over a draft" "[$(python3 "$R" resume)]" "[]"
prompt ""; check "resume types continue" "$(python3 "$R" resume)" "continued $HOME/projects/alpha"
sleep .5; check "the text reached the window" "$(tmux capture-pane -p -J -t "$RW")" "usage limit that stopped you"
echo '{"type":"assistant","uuid":"u2"}' >> "$HOME/.claude/projects/x/s1.jsonl"
prompt ""; check "resume ignores a session that already carried on" "[$(python3 "$R" resume)]" "[]"

# --- the watcher restarts itself when its script changes (copy, unreachable board: it only polls and logs)
mkdir -p "$T/rt"; cp "$R" "$Z" "$T/rt/"
STICKY_URL="http://127.0.0.1:1" python3 "$T/rt/claude-route" watch --interval=1 >"$T/watch.log" 2>&1 & WPID=$!
sleep 2; echo "# edit" >> "$T/rt/claude-route"; sleep 6
check "watch restarts itself after an edit" "$(cat "$T/watch.log")" "restarting"
kill -0 "$WPID" 2>/dev/null && ok "watch keeps its pid across the restart" || bad "watch keeps its pid" "process gone"
echo 'def broken(:' >> "$T/rt/claude-route"; sleep 6
check "watch ignores a broken edit" "$(cat "$T/watch.log")" "doesn't compile"
kill -0 "$WPID" 2>/dev/null && ok "watch survives a broken edit" || bad "watch survives a broken edit" "process gone"
kill "$WPID" 2>/dev/null; WPID=""

# --- whoami through a symlinked projects folder (map written via the link, cwd is the real path)
python3 - <<E2
import json, os
p = os.environ["CLAUDE_ROUTE_MAP"]; m = json.load(open(p))
m["projects"]["Linked"] = {"dir": os.environ["HOME"] + "/linked/linkedproj", "also": []}
json.dump(m, open(p, "w"))
E2
check "whoami resolves a symlinked map folder" "$(cd "$HOME/projects/linkedproj" && python3 "$R" whoami)" "Linked"
check "whoami through the symlink itself" "$(cd "$HOME/linked/linkedproj" && python3 "$R" whoami)" "Linked"

# --- the watcher types only sanitized text (project name with ESC, newline, ^C, bidi override) and skips unsafe projects
curl -sf -X POST -H 'Content-Type: application/json' -d '{"project":"pe"}' "$STICKY_URL/api/execute" >/dev/null || bad "queue a request for the evil project"
python3 "$R" watch --once --no-reload >"$T/evil.log" 2>&1
WE=$(tmux list-windows -t claude -F '#{window_id} #{@ccdir}' | awk -v d="$HOME/projects/evil-31mred-proj" '$2==d{print $1}')
PANE="$(tmux capture-pane -p -t "$WE" 2>/dev/null)"
check "watch typed the work prompt for the evil project" "$PANE" "work on selected (from kanban): 1 selected ticket in Evil [31mred"
check "evil project: no control bytes reached the pane" "$(printf '%s' "$PANE" | LC_ALL=C grep -c $'[\x01-\x08\x0b-\x1f\x7f]')" "0"
check "evil project: no text spilled onto a second line" "[$(printf '%s\n' "$PANE" | grep 'red' | grep -vc 'work on selected')]" "[0]"
nocheck "evil project: no bidi override typed" "$PANE" $'\u202e'
check "map key for the evil project is sanitized" "$(python3 -c 'import json,os;print(list(json.load(open(os.environ["CLAUDE_ROUTE_MAP"]))["projects"]))')" "Evil [31mred proj"
nocheck "non-ASCII-only project is not auto-added to the map" "$(cat "$CLAUDE_ROUTE_MAP")" "日本語"
check "non-ASCII-only project is skipped with a log line" "$(cat "$T/evil.log")" "skipping board project"
check "projects root is never mapped" "$(python3 -c 'import json,os;print([v["dir"] for v in json.load(open(os.environ["CLAUDE_ROUTE_MAP"]))["projects"].values()].count(os.environ["HOME"]+"/projects"))')" "0"

# --- nothing private is shipped in tmux/: generic patterns, plus your own from tmux/.leak-patterns (git-ignored) and $CLAUDE_TMUX_LEAK_EXTRA
PATS=$'10\\.[0-9]+\\.[0-9]+\\.[0-9]+\n192\\.168\\.\n172\\.(1[6-9]|2[0-9]|3[01])\\.\n@gmail\\.\n@outlook\\.'
[[ -f $REPO/tmux/.leak-patterns ]] && PATS+=$'\n'"$(grep -vE '^[[:space:]]*(#|$)' "$REPO/tmux/.leak-patterns")"
[[ -n ${CLAUDE_TMUX_LEAK_EXTRA:-} ]] && PATS+=$'\n'"$(printf '%s\n' "$CLAUDE_TMUX_LEAK_EXTRA" | grep -vE '^[[:space:]]*(#|$)')"
LEAK="$(grep -rnIE -f <(printf '%s\n' "$PATS") "$REPO/tmux" --exclude=test.sh --exclude=.leak-patterns --exclude-dir=__pycache__ 2>/dev/null | head -3)"
[[ -z $LEAK ]] && ok "no private names or addresses in tmux/" || bad "private strings in tmux/" "$LEAK"

(( VERBOSE )) && { echo "--- server log"; tail -3 "$T/server.log"; }
echo; (( FAIL )) && { echo "$FAIL test(s) FAILED"; exit 1; } || echo "all tests passed"
