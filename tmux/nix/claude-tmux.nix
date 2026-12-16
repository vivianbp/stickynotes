# claude-tmux — restore Claude Code tmux tabs at boot, snapshot them hourly.
# Opt in per host with `services.claudeTmux.enable = true;`
# Set `services.claudeTmux.user` (no default). Needs claude-tmux.zsh (this repo: tmux/claude-tmux.zsh) at `zshFile`
# (default ~/.config/zsh/claude-tmux.zsh, e.g. a symlink into the clone); units are skipped if it is absent.
# Keep this module thin: logic lives in claude-tmux.zsh, so changing it never needs a rebuild.
# Commands: cc, ccall, ccfix, cc-snapshot — see `cchelp`.
{ config, lib, pkgs, ... }:
let
  cfg = config.services.claudeTmux;
  zshFile = cfg.zshFile;
  run = fn: "${pkgs.zsh}/bin/zsh -c 'source ${zshFile} && ${fn}'";
in
{
  options.services.claudeTmux = {
    enable = lib.mkEnableOption "restore Claude tmux tabs at boot and snapshot them hourly";
    user = lib.mkOption {
      type = lib.types.str;
      description = "User whose Claude tabs are restored (lingering is enabled for them). Required.";
    };
    zshFile = lib.mkOption {
      type = lib.types.str;
      default = "%h/.config/zsh/claude-tmux.zsh";
      description = "The claude-tmux.zsh the units source (%h = the user's home).";
    };
  };

  config = lib.mkIf cfg.enable {
    users.users.${cfg.user}.linger = true; # user manager runs at boot without a login

    systemd.user.services.claude-tmux-restore = {
      description = "Restore Claude Code tmux tabs";
      wantedBy = [ "default.target" ];
      path = with pkgs; [ tmux zsh coreutils gnugrep gawk gnused iproute2 "/run/current-system/sw" ];
      unitConfig.ConditionPathExists = zshFile;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        KillMode = "process"; # the tmux server must outlive this oneshot
        ExecStart = run "ccall -d";
        ExecStop = run "cc-snapshot"; # before shutdown kills claude (wrappers would unregister dirs)
      };
    };

    # Hourly snapshot; each run overwrites the previous one (latest only, no history).
    systemd.user.services.claude-tmux-snapshot = {
      description = "Snapshot live Claude tmux tabs";
      path = with pkgs; [ tmux zsh coreutils gawk ];
      unitConfig.ConditionPathExists = zshFile;
      serviceConfig = {
        Type = "oneshot";
        ExecStart = run "cc-snapshot";
      };
    };
    systemd.user.timers.claude-tmux-snapshot = {
      description = "Hourly Claude tmux snapshot";
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "hourly";
        Persistent = true;
      };
    };
  };
}
