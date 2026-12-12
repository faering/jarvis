#!/usr/bin/env bash
# Tests for scripts/pi/jarvis-netwatch with nmcli, ip, iw, ping, systemctl and modprobe
# stubbed, a fake /sys/class/net and /proc/modules, and 1 s step and probe deadlines.
# Usage: scripts/pi/test_netwatch.sh   (exits non-zero on any failure)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
bin="$tmp/bin" STUB="$tmp/stub"
mkdir -p "$bin" "$STUB"
stub() { cat >"$bin/$1" && chmod +x "$bin/$1"; }
# Scenario knobs in $STUB: route, gw_ok (ping answers), fix_at_<step> (that step brings the
# network back), hang_<cmd> (that command never returns), fail_<cmd> (it exits 1).
stub nmcli <<'EOF'
#!/usr/bin/env bash
echo "nmcli $*" >>"$STUB/calls"
[[ ! -e "$STUB/hang_nmcli" ]] || exec sleep 30
[[ ! -e "$STUB/fail_nmcli" ]] || exit 1
[[ ! -e "$STUB/fix_at_reconnect" ]] || touch "$STUB/gw_ok"
EOF
stub systemctl <<'EOF'
#!/usr/bin/env bash
echo "systemctl $*" >>"$STUB/calls"
[[ "$1" != restart || ! -e "$STUB/hang_systemctl" ]] || exec sleep 30
[[ "$1" != restart || ! -e "$STUB/fix_at_restart" ]] || touch "$STUB/gw_ok"
EOF
stub modprobe <<'EOF'
#!/usr/bin/env bash
echo "modprobe $*" >>"$STUB/calls"
[[ ! -e "$STUB/hang_modprobe" ]] || exec sleep 30
[[ "$1" == -r || ! -e "$STUB/fix_at_driver" ]] || touch "$STUB/gw_ok"
EOF
stub ip <<'EOF'
#!/usr/bin/env bash
case "$*" in
  "-4 route show default") cat "$STUB/route" 2>/dev/null ;;
  "neigh show 192.168.1.1 dev wlan0") cat "$STUB/neigh" 2>/dev/null || true ;;
  *) exit 1 ;;
esac
EOF
# iw: the link as `iw dev wlan0 link` prints it ($STUB/link), "Not connected." without one.
stub iw <<'EOF'
#!/usr/bin/env bash
[[ "$*" == "dev wlan0 link" ]] || exit 1
[[ ! -e "$STUB/hang_iw" ]] || exec sleep 30
cat "$STUB/link" 2>/dev/null || echo "Not connected."
EOF
# ping: the gateway answers with gw_ok, 1.1.1.1 with alt_ok.
stub ping <<'EOF'
#!/usr/bin/env bash
case "${!#}" in
  1.1.1.1) [[ -e "$STUB/alt_ok" ]] ;;
  *) [[ -e "$STUB/gw_ok" ]] ;;
esac
EOF
export PATH="$bin:$PATH" STUB JARVIS_NETWATCH_STATE="$tmp/state" JARVIS_NETWATCH_KEEP="$tmp/keep" \
  JARVIS_NETWATCH_SYS_NET="$tmp/sys" JARVIS_NETWATCH_MODULES="$tmp/modules" JARVIS_NETWATCH_STEP_S=1 \
  JARVIS_NETWATCH_PROBE_S=1 \
  JARVIS_LOG_LIB="$here/../lib/log.sh" JARVIS_LOG_DIR="$tmp/log"

pass=0 fail=0
ok() {
  if "${@:2}"; then pass=$((pass + 1)); else fail=$((fail + 1)) && echo "  FAIL: $1"; fi
}
reset() {
  rm -rf "$tmp/state" "$tmp/keep" "$tmp/sys" "$tmp/log" "${STUB:?}"/*
  mkdir -p "$tmp/sys/wlan0/wireless" "$tmp/sys/wlan0/statistics" "$tmp/sys/eth0" "$tmp/log"
  pkts 1000 2000
  printf 'brcmfmac 1 1 brcmfmac_wcc, Live\nbrcmfmac_wcc 1 0 - Live\nbrcmutil 1 1 brcmfmac, Live\n' >"$tmp/modules"
  echo "default via 192.168.1.1 dev wlan0 proto dhcp metric 600" >"$STUB/route"
}
pkts() { # pkts <tx> <rx>: the Wi-Fi packet counters
  echo "$1" >"$tmp/sys/wlan0/statistics/tx_packets"
  echo "$2" >"$tmp/sys/wlan0/statistics/rx_packets"
}
link() { # an associated link, as iw prints it
  cat >"$STUB/link" <<'EOF'
Connected to aa:bb:cc:dd:ee:ff (on wlan0)
	SSID: home
	freq: 5180.0
	RX: 123456 bytes (789 packets)
	TX: 23456 bytes (189 packets)
	signal: -61 dBm
	rx bitrate: 433.3 MBit/s VHT-MCS 9 80MHz short GI VHT-NSS 1
	tx bitrate: 390.0 MBit/s VHT-MCS 8 80MHz short GI VHT-NSS 1

	bss flags: short-slot-time
	dtim period: 1
	beacon int: 100
EOF
}
run() { bash "$here/jarvis-netwatch" 2>/dev/null; }
runs() { for ((n = 0; n < $1; n++)); do run; done; }
calls() { cat "$STUB/calls" 2>/dev/null || true; }
state() { cat "$tmp/state/state"; }
logs() { cat "$tmp"/log/jarvis-system-*.log 2>/dev/null || true; }

reset && touch "$STUB/gw_ok" && run
ok "healthy: nothing done" test -z "$(calls)"
ok "healthy: nothing logged" test -z "$(logs)"

reset && run
ok "check 1: a blip, no action" test -z "$(calls)"
ok "check 1: counted" test "$(state)" == "1 none"
run
ok "check 2: reconnects the Wi-Fi" grep -qx "nmcli --wait 1 device connect wlan0" "$STUB/calls"
run
ok "check 3: restarts NetworkManager" grep -qx "systemctl restart NetworkManager" "$STUB/calls"
run
ok "check 4: unloads the vendor module first" grep -qx "modprobe -r brcmfmac_wcc brcmfmac" "$STUB/calls"
ok "check 4: loads the driver again" grep -qx "modprobe brcmfmac" "$STUB/calls"
ok "one step per check, each once" test "$(calls | grep -vc reboot)" == 4
ok "no reboot before check 5" bash -c "! grep -q reboot '$STUB/calls'"
run
ok "check 5: reboots" grep -qx "systemctl reboot" "$STUB/calls"
ok "check 5: reboot logged with its reason" bash -c "grep -q 'rebooting: no network after 4 steps' <<<'$(logs)'"
ok "check 5: reboot time kept across reboots" test -s "$tmp/keep/last-reboot"

reset && touch "$STUB/fix_at_restart" && runs 4
ok "recovery names the step that fixed it" \
  bash -c "grep -q 'network back .*after_failed_checks=3 fixed_by=restart-networkmanager' <<<'$(logs)'"
ok "recovery resets the ladder" test "$(state)" == "0 none"

reset && touch "$STUB/fix_at_driver" && runs 5
ok "driver reload fixes it: no reboot" bash -c "! grep -q reboot '$STUB/calls'"
ok "driver reload fixes it: logged" bash -c "grep -q 'fixed_by=reload-driver' <<<'$(logs)'"

reset && touch "$STUB/fail_nmcli" && runs 2
ok "a failed step is logged and the ladder goes on" bash -c "grep -q 'reconnect failed' <<<'$(logs)'"

reset && touch "$STUB/hang_nmcli" && start=$SECONDS && runs 2
ok "a hung step is abandoned at the deadline" test $((SECONDS - start)) -lt 5
ok "a hung step reboots at once, forced" grep -qx "systemctl reboot --force" "$STUB/calls"
ok "a hung step is logged" bash -c "grep -q 'reconnect hung' <<<'$(logs)'"

reset && touch "$STUB/hang_modprobe" && runs 4
ok "a hung driver reload reboots, forced" grep -qx "systemctl reboot --force" "$STUB/calls"

reset && mkdir -p "$tmp/keep" && date +%s >"$tmp/keep/last-reboot" && runs 5
ok "rate limit: no second reboot within the hour" bash -c "! grep -q reboot '$STUB/calls'"
ok "rate limit: logged" bash -c "grep -q 'reboot skipped' <<<'$(logs)'"
ok "rate limit: the ladder starts over" test "$(state)" == "1 reboot-skipped"
: >"$STUB/calls" && run
ok "rate limit: next check reconnects again" grep -qx "nmcli --wait 1 device connect wlan0" "$STUB/calls"

reset && mkdir -p "$tmp/keep" && echo $(($(date +%s) - 3601)) >"$tmp/keep/last-reboot" && runs 5
ok "an hour later it may reboot again" grep -qx "systemctl reboot" "$STUB/calls"

reset && : >"$STUB/route" && runs 2
ok "no default route counts as down" grep -q "device connect wlan0" "$STUB/calls"

reset && echo "default via 10.0.0.1 dev eth0" >"$STUB/route" && runs 5
ok "default route on Ethernet: nothing to do" test -z "$(calls)"

reset && rm -rf "$tmp/sys/wlan0" && runs 5
ok "no Wi-Fi device: nothing to do" test -z "$(calls)"

reset && runs 1
ok "logs in the Jarvis format under component system" \
  bash -c "grep -q '\[WARN \] \[system\] \[netwatch\] \[--------\] router unreachable' <<<'$(logs)'"

# ---- diagnostics (#232) --------------------------------------------------------------------
reset && link && echo "192.168.1.1 lladdr 11:22:33:44:55:66 STALE" >"$STUB/neigh" &&
  touch "$STUB/gw_ok" && run && rm "$STUB/gw_ok" && pkts 1040 2000 && run
line="$(logs | grep 'router unreachable' || true)"
ok "diag: associated, BSSID, frequency" \
  grep -q 'associated=yes bssid=aa:bb:cc:dd:ee:ff freq=5180.0' <<<"$line"
ok "diag: signal and bitrates" grep -q 'signal_dbm=-61 rx_mbit=433.3 tx_mbit=390.0' <<<"$line"
ok "diag: TX moved, RX didn't, since the last check" \
  grep -Eq 'tx_delta=40 rx_delta=0 since_s=[0-9]+ ' <<<"$line"
ok "diag: gateway and its neighbour state" grep -q 'gw=192.168.1.1 gw_neigh=STALE' <<<"$line"
ok "diag: whether the internet answered" grep -q 'internet=no$' <<<"$line"
ok "diag: before acting, no step yet" test -z "$(calls)"
run
ok "diag: only at the first failed check" \
  test "$(logs | grep 'router unreachable' | grep -c associated=)" == 1

reset && run
line="$(logs | grep 'router unreachable' || true)"
ok "diag: not associated" grep -q 'associated=no' <<<"$line"
ok "diag: counters unknown on the first run" grep -q 'tx_delta=? rx_delta=?' <<<"$line"
ok "diag: no neighbour entry" grep -q 'gw_neigh=none' <<<"$line"

reset && touch "$STUB/gw_ok" && run && rm "$STUB/gw_ok" && pkts 10 20 && run
ok "diag: counters reset (driver reload) are unknown, not negative" \
  bash -c "grep -q 'tx_delta=? rx_delta=?' <<<'$(logs)'"

reset && : >"$STUB/route" && run
ok "diag: no default route" bash -c "grep -q 'gw=none gw_neigh=none' <<<'$(logs)'"

reset && touch "$STUB/hang_iw" && start=$SECONDS && run
ok "diag: a hung iw is abandoned at the deadline" test $((SECONDS - start)) -lt 4
ok "diag: a hung iw is logged" bash -c "grep -q 'router unreachable .*iw=timeout' <<<'$(logs)'"
ok "diag: a hung iw doesn't change the ladder" test "$(state)" == "1 none"
ok "diag: a hung iw doesn't reboot" test -z "$(calls)"

# ---- a gateway that ignores ping (#232) ----------------------------------------------------
reset && link && touch "$STUB/alt_ok" && runs 5
ok "gateway ignores ping, 1.1.1.1 answers: nothing done" test -z "$(calls)"
ok "gateway ignores ping: not counted as down" test "$(state)" == "0 none"
ok "gateway ignores ping: logged once, with the link's state" \
  test "$(logs | grep -c 'router ignores ping, 1.1.1.1 answers: not down .*associated=yes.*internet=yes')" == 1
touch "$STUB/gw_ok" && runs 2
ok "gateway answers again: logged once" test "$(logs | grep -c 'router answers ping again')" == 1

echo "passed: $pass, failed: $fail"
((fail == 0))
