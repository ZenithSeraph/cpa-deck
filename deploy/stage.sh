#!/usr/bin/env bash
# Stage a wheel in an immutable version directory. Never touch the active symlink.
set -euo pipefail
umask 022
[[ $EUID = 0 && ( $# = 2 || ( $# = 3 && $3 = --managed ) ) ]] || { echo "usage: sudo bash deploy/stage.sh WHEEL WHEELHOUSE [--managed]" >&2; exit 2; }
wheel=$(realpath "$1")
house=$(realpath "$2")
[[ -f $wheel && -d $house && $(basename "$wheel") =~ ^cpa_deck-([0-9]+\.[0-9]+\.[0-9]+)-py3-none-any\.whl$ ]] || exit 2
version=${BASH_REMATCH[1]}
root=/opt/cpa-deck
profile=standalone
lockfile=requirements-linux.txt
service=cpa-deck.service
releases=$root/releases
current=$root/current
if [[ ${3:-} = --managed ]]; then
  profile=managed
  lockfile=requirements-managed.txt
  service=cpa-deck-managed.service
  releases=$root/managed-releases
  current=$root/managed-current
fi
target=$releases/$version
here=$(cd "$(dirname "$0")" && pwd)
exec 9>/run/cpa-deck-upgrade.lock
flock -n 9 || { echo "Another release operation is running" >&2; exit 1; }
if [[ -d $target && ! -L $target && -f $target/.incomplete ]]; then
  [[ $(readlink -f "$current" || true) != "$target" ]] || exit 1
  saved="$releases/.incomplete-$version-$(date -u +%Y%m%dT%H%M%SZ)-$$"
  [[ ! -e $saved && ! -L $saved ]] || exit 1
  mv -T "$target" "$saved"
  echo "Previous incomplete install retained at $saved" >&2
fi
[[ ! -e $target && ! -L $target ]] || { echo "Release already staged. Choose another version." >&2; exit 1; }
install -d -m 0755 "$root" "$releases"
if [[ $profile = standalone ]]; then
  if ! id cpa-deck >/dev/null 2>&1; then
    useradd --system --user-group --home-dir /var/lib/cpa-deck --shell /usr/sbin/nologin cpa-deck
  fi
  [[ $(id -gn cpa-deck) = cpa-deck && $(id -u cpa-deck) -ne 0 ]] || exit 1
  install -d -m 0750 -o root -g cpa-deck /etc/cpa-deck
  install -d -m 0700 -o cpa-deck -g cpa-deck /var/lib/cpa-deck
  install -d -m 0700 -o root -g root /var/backups/cpa-deck
  if [[ ${CPA_DECK_GUIDED:-0} != 1 && ! -e /etc/cpa-deck/deck.toml ]]; then
    install -m 0640 -o root -g cpa-deck "$here/../examples/deck.toml" /etc/cpa-deck/deck.toml
  fi
fi
pip_wheels=("$house"/pip-*.whl)
[[ ${#pip_wheels[@]} = 1 && -f ${pip_wheels[0]} ]] || { echo "Supply one pip wheel" >&2; exit 1; }
[[ $house != *:* && $(sha256sum < "${pip_wheels[0]}") = "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb  -" ]] ||
  { echo "Invalid pip bootstrap wheel or wheelhouse path" >&2; exit 1; }
mkdir "$target"
touch "$target/.incomplete"
python3 -I -m venv --without-pip "$target"
export PYTHONPATH=${pip_wheels[0]}
"$target/bin/python" -P -m pip --isolated install --no-index --no-cache-dir --only-binary=:all: \
  --require-hashes --ignore-installed --find-links "$house" -r "$here/../$lockfile"
unset PYTHONPATH
"$target/bin/python" -I -m pip --isolated install --no-index --no-deps --no-cache-dir "$wheel"
"$target/bin/python" -I -m pip --isolated check
[[ $("$target/bin/cpa-deck" --version) = "$version" ]]
if [[ $profile = managed ]]; then
  "$target/bin/python" -I -B -c 'import bcrypt, yaml, cpa_deck.managed'
  [[ $("$target/bin/python" -I -B -m cpa_deck.managed --version) = "$version" ]]
fi
install -m 0644 "$here/$service" "$target/$service"
unlink "$target/.incomplete"
echo "Staged $version at $target. No service or active release was changed."
