#!/usr/bin/env bash
# The same switch is used to return to a previously staged compatible version.
set -euo pipefail
umask 077
[[ $EUID = 0 && $# = 1 && $1 =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
  echo "usage: sudo bash deploy/activate.sh VERSION" >&2; exit 2;
}
root=/opt/cpa-deck
target=$root/releases/$1
unit=/etc/systemd/system/cpa-deck.service
exec 9>/run/cpa-deck-upgrade.lock
flock -n 9 || { echo "Another activation is running" >&2; exit 1; }
[[ ! -L $target && ! -e $target/.incomplete && -x $target/bin/cpa-deck && -f $target/cpa-deck.service ]] || exit 1
as_deck() { runuser -u cpa-deck -- "$@"; }
as_deck "$target/bin/cpa-deck" check
old=""
if [[ -L $root/current ]]; then
  old=$(readlink -e "$root/current")
  [[ $old == "$root"/releases/* && -x $old/bin/cpa-deck ]] || exit 1
  [[ -f $unit ]] && cmp -s "$old/cpa-deck.service" "$unit" || {
    echo "Unit differs from staged version. Move local changes to a drop-in first." >&2; exit 1;
  }
elif [[ -e $root/current || -e $unit || -L $unit ]]; then
  echo "Unmanaged installation detected" >&2; exit 1
fi
stamp=$(date -u +%Y%m%dT%H%M%SZ)-$$
backup=/var/backups/cpa-deck/$stamp
mkdir "$backup"
cp -a /etc/cpa-deck "$backup/config"
printf '%s\n' "$old" > "$backup/previous"
switch_release() {
  local tmp="$root/.next-$stamp-${1##*/}"
  ln -s "$1" "$tmp" || return 1
  mv -Tf "$tmp" "$root/current" || return 1
  install -m 0644 "$1/cpa-deck.service" "$unit.$stamp.tmp" || return 1
  mv -Tf "$unit.$stamp.tmp" "$unit" || return 1
  systemctl daemon-reload
}
start_checked() {
  systemctl start cpa-deck || return 1
  for _ in {1..20}; do
    if systemctl is-active --quiet cpa-deck &&
        as_deck "$root/current/bin/cpa-deck" verify >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  return 1
}
recover() {
  trap - ERR INT TERM
  echo "Activation failed. Check backup contents at $backup" >&2
  systemctl stop cpa-deck || true
  if [[ -n $old ]]; then
    systemctl reset-failed cpa-deck 2>/dev/null || true
    switch_release "$old" && start_checked && echo "Restored previous release" >&2 ||
      echo "Recovery needs manual attention" >&2
  else
    if [[ -L $root/current && $(readlink "$root/current") = "$target" ]]; then
      unlink "$root/current"
    fi
    if [[ -f $unit && ! -L $unit ]] && cmp -s "$target/cpa-deck.service" "$unit"; then
      systemctl reset-failed cpa-deck 2>/dev/null || true
      unlink "$unit"
      systemctl daemon-reload
    fi
    echo "No previous release. Check configuration and retry activation." >&2
  fi
  exit 1
}
trap recover ERR INT TERM
if [[ -n $old ]]; then systemctl stop cpa-deck; fi
as_deck "$target/bin/cpa-deck" backup --output "/var/lib/cpa-deck/backup-$stamp.sqlite3"
install -m 0600 -o root -g root "/var/lib/cpa-deck/backup-$stamp.sqlite3" "$backup/deck.sqlite3"
unlink "/var/lib/cpa-deck/backup-$stamp.sqlite3"
switch_release "$target" || recover
start_checked || recover
trap - ERR INT TERM
echo "Active $1. Backup $backup. Check the Access login before enabling boot startup."
