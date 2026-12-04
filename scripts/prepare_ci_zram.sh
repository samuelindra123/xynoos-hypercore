#!/usr/bin/env bash
set -euo pipefail

# This helper is only for disposable GitHub-hosted qualification runners.
# It never resets or reconfigures an active zram device.
size_bytes=2147483648
algorithm=lz4

device="$(awk 'NR > 1 && $1 ~ /^\/dev\/zram[0-9]+$/ { print $1; exit }' /proc/swaps)"
if [[ -z "$device" ]]; then
  sudo modprobe zram
  device="$(sudo zramctl --find --size "$size_bytes" --algorithm "$algorithm")"
  [[ -n "$device" && -b "$device" ]] || {
    echo "zramctl did not provide a block device" >&2
    exit 1
  }
  sudo mkswap "$device" >/dev/null
  sudo swapon --priority 100 "$device"
fi

device_name="${device##*/}"
sysfs="/sys/block/$device_name"
[[ -r "$sysfs/disksize" && -r "$sysfs/comp_algorithm" && -r "$sysfs/mm_stat" ]] || {
  echo "zram sysfs data is unavailable for $device" >&2
  exit 1
}

actual_size="$(cat "$sysfs/disksize")"
algorithm_list="$(cat "$sysfs/comp_algorithm")"
if [[ "$actual_size" != "$size_bytes" ]] || ! grep -Fq "[$algorithm]" <<<"$algorithm_list"; then
  echo "active zram does not match the qualification baseline: device=$device size=$actual_size algorithms=$algorithm_list" >&2
  exit 1
fi
if ! awk -v dev="$device" 'NR > 1 && $1 == dev { found=1 } END { exit !found }' /proc/swaps; then
  echo "zram device is configured but not active as swap: $device" >&2
  exit 1
fi

printf 'ACTIVE_ZRAM_DEVICE=%s\n' "$device"
printf 'ACTIVE_ZRAM_SIZE_BYTES=%s\n' "$actual_size"
printf 'ACTIVE_ZRAM_ALGORITHM=%s\n' "$algorithm"
printf 'ACTIVE_ZRAM_PRIORITY=%s\n' "$(awk -v dev="$device" 'NR > 1 && $1 == dev { print $5 }' /proc/swaps)"
printf 'ZRAM_MM_STAT='; cat "$sysfs/mm_stat"
swapon --show --output=NAME,TYPE,SIZE,USED,PRIO
