#!/usr/bin/env bash
# Install the Claude-in-tmux pieces on a machine that is not NixOS (e.g. Fedora): the zsh functions (cc, ccall, ...), systemd user units
# (restore the tabs at login, hourly snapshot, the claude-route watcher for the board's ▶ buttons) and lingering so they run at boot.
# On NixOS use tmux/nix/*.nix instead (see tmux/docs/claude-tmux.md). Idempotent: running it again updates the rendered units.
#
#   tmux/install.sh [--url http://127.0.0.1:8787] [--no-watcher] [--no-enable] [--dry-run] [--uninstall]
#
# --url          where the stickynotes server is (the watcher polls it)   --no-watcher  skip the claude-route watcher unit
# --no-enable    write files but don't enable/start units                  --dry-run     print what would change, touch nothing
# --uninstall    remove the units and the ~/.zshrc line (keeps your map, registry and tmux.conf)
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
URL="http://127.0.0.1:8787"; WATCHER=1; ENABLE=1; DRY=0; UNINSTALL=0
while [[ $# -gt 0 ]]; do case "$1" in
  --url) URL="$2"; shift 2 ;; --no-watcher) WATCHER=0; shift ;; --no-enable) ENABLE=0; shift ;;
  --dry-run) DRY=1; shift ;; --uninstall) UNINSTALL=1; shift ;;
  -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;; *) echo "unknown option: $1" >&2; exit 2 ;; esac; done

UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
ZSHRC="${ZDOTDIR:-$HOME}/.zshrc"
MARK="# claude-tmux (stickynotes/tmux/install.sh)"
# %q shell-quotes the path, so spaces, quotes, & or | in the clone path can't break the zshrc line.
ZF="$(printf '%q' "$REPO/tmux/claude-tmux.zsh")"
LINE="[[ -r $ZF ]] && source $ZF $MARK"
say() { echo "$*"; }
do_() { if (( DRY )); then say "  would: $*"; else "$@"; fi; }

if (( UNINSTALL )); then
  for u in claude-route-watch.service claude-tmux-restore.service claude-tmux-snapshot.service claude-tmux-snapshot.timer; do
    if [[ -e $UNITS/$u ]]; then do_ systemctl --user disable --now "$u" 2>/dev/null || true; do_ rm -f "$UNITS/$u"; say "removed $u"; fi
  done
  [[ -f $ZSHRC ]] && grep -qF "$MARK" "$ZSHRC" && { do_ sed -i "\|$MARK|d" "$ZSHRC"; say "removed the line from $ZSHRC"; }
  do_ systemctl --user daemon-reload; exit 0
fi

# 1. tools
miss=()
for t in tmux zsh python3 systemctl ss; do command -v "$t" >/dev/null || miss+=("$t"); done
(( ${#miss[@]} )) && { say "missing: ${miss[*]} (Fedora: sudo dnf install tmux zsh python3 iproute)"; exit 1; }
command -v claude >/dev/null || say "warning: 'claude' is not on PATH; install Claude Code first or the units will fail to start it"

# 2. PATH for the units: the directories of the tools above plus the usual ones
P=""; for t in tmux zsh python3 claude ss; do d="$(command -v "$t" 2>/dev/null || true)"; [[ -n $d ]] && P+="$(dirname "$d"):"; done
P="$(printf '%s' "$P/usr/local/bin:/usr/bin:/bin" | tr ':' '\n' | awk 'NF && !s[$0]++' | paste -sd:)"

# 3. ~/.zshrc line
if [[ -f $ZSHRC ]] && grep -qF "$MARK" "$ZSHRC"; then
  # drop the old line and append the new one (no sed replacement text, so no escaping problems)
  if (( DRY )); then say "  would replace the claude-tmux line in $ZSHRC with: $LINE"
  else grep -vF "$MARK" "$ZSHRC" > "$ZSHRC.tmp.$$" || true; printf '%s\n' "$LINE" >> "$ZSHRC.tmp.$$"; cat "$ZSHRC.tmp.$$" > "$ZSHRC"; rm -f "$ZSHRC.tmp.$$"
       say "updated the claude-tmux line in $ZSHRC"; fi
else
  if (( DRY )); then say "  would append to $ZSHRC: $LINE"; else printf '\n%s\n' "$LINE" >> "$ZSHRC"; say "added the claude-tmux line to $ZSHRC"; fi
fi

# 4. tmux.conf and the board map, only if you have none
CONF="${XDG_CONFIG_HOME:-$HOME/.config}/tmux/tmux.conf"
[[ -e $CONF ]] || { do_ mkdir -p "$(dirname "$CONF")"; do_ cp "$REPO/tmux/tmux.conf" "$CONF"; (( DRY )) || say "installed $CONF"; }
MAP="${XDG_CONFIG_HOME:-$HOME/.config}/stickynotes/claude-map.json"
[[ -e $MAP ]] || { do_ mkdir -p "$(dirname "$MAP")"; do_ cp "$REPO/tmux/claude-map.example.json" "$MAP"; (( DRY )) || say "installed an example map at $MAP (edit it, or run: claude-route sync)"; }

# 5. units
# Rendering: sed replacement text needs \, & and | escaped (sed_esc); systemd needs % doubled, and \ and " escaped inside "double quotes".
sed_esc() { printf '%s' "$1" | sed -e 's/[\\&|]/\\&/g'; }
sd_pct()  { printf '%s' "${1//%/%%}"; }
sd_q()    { local v="${1//\\/\\\\}"; v="${v//\"/\\\"}"; sd_pct "$v"; }
R_REPO="$(sed_esc "$(sd_pct "$REPO")")"; R_REPOQ="$(sed_esc "$(sd_q "$REPO")")"; R_PATH="$(sed_esc "$(sd_q "$P")")"; R_URL="$(sed_esc "$(sd_q "$URL")")"
render() { sed -e "s|@REPOQ@|$R_REPOQ|g" -e "s|@REPO@|$R_REPO|g" -e "s|@PATH@|$R_PATH|g" -e "s|@URL@|$R_URL|g" "$REPO/tmux/units/$1"; }
do_ mkdir -p "$UNITS"
names=(claude-tmux-restore.service claude-tmux-snapshot.service claude-tmux-snapshot.timer); (( WATCHER )) && names+=(claude-route-watch.service)
for n in "${names[@]}"; do
  if (( DRY )); then say "  would write $UNITS/$n; rendered values:"; render "$n" | grep -E '^(Exec|Environment|Condition)' | sed 's/^/      /'
  else render "$n" > "$UNITS/$n"; say "wrote $UNITS/$n"; fi
done
if (( ENABLE )); then
  do_ systemctl --user daemon-reload
  do_ loginctl enable-linger "$USER"
  do_ systemctl --user enable --now claude-tmux-snapshot.timer
  do_ systemctl --user enable claude-tmux-restore.service   # starts at next login/boot; run `ccall -d` yourself to restore now
  (( WATCHER )) && do_ systemctl --user enable --now claude-route-watch.service
fi
say "done. Open a new shell and run: cchelp"
