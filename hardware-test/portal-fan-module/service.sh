#!/system/bin/sh
module=${0%/*}
. "$module/policy.sh"

fan=/sys/devices/platform/soc/soc:pimax_soc_pwm_fan/fan
zone=/sys/class/thermal/thermal_zone1

note() { /system/bin/log -t PortalFan "$*"; }

[ "$(id -u)" = 0 ] || exit 0
[ "$(getprop ro.build.version.release)" = 14 ] || exit 0
[ "$(getprop ro.crdroid.display.version)" = "crDroidAndroid-14.0--v10.13" ] || exit 0
[ "$(getprop ro.vendor.build.version.sdk)" = 29 ] || exit 0
[ "$(uname -r)" = 4.19.81-perf ] || exit 0
[ "$(getenforce)" = Enforcing ] || exit 0

for attempt in $(seq 1 60); do
    [ "$(getprop sys.boot_completed)" = 1 ] && break
    sleep 2
done
[ "$(getprop sys.boot_completed)" = 1 ] || exit 0
[ "$(cat "$zone/type")" = cpu-0-0-usr ] || exit 0
[ "$(service check pmx_hw)" = "Service pmx_hw: not found" ] || exit 0
[ "$(cat "$fan")" = off ] || { note "Fan already active; controller skipped"; exit 1; }

read_temperatures() {
    cpu=$(cat "$zone/temp") || return 1
    thermal=$(timeout 2 /system/bin/dumpsys thermalservice) || return 1
    printf '%s\n' "$thermal" | grep -q '^HAL Ready: true' || return 1
    severity=$(printf '%s\n' "$thermal" | awk '/^Thermal Status:/ {print $3}')
    gpu=$(printf '%s\n' "$thermal" | awk '
        /^Current temperatures from HAL:/ { current = 1 }
        current && /mType=1, mName=GPU,/ {
            sub(/^.*mValue=/, ""); sub(/,.*/, "")
            if ($0 ~ /^[0-9]+([.][0-9]+)?$/) printf "%d\n", $0 * 1000
            exit
        }')
    case "$cpu:$gpu:$severity" in *[!0-9:]*|:*|*::*|*:) return 1 ;; esac
    [ "$cpu" -ge 10000 ] && [ "$cpu" -le 120000 ] &&
        [ "$gpu" -ge 10000 ] && [ "$gpu" -le 120000 ] && [ "$severity" -le 6 ]
}

matches_duty() {
    local readback
    readback=$(cat "$fan") || return 1
    if [ "$1" -eq 0 ]; then
        [ "$readback" = off ]
    else
        case "$readback" in *"duty:$1"|*"duty:$1 ") return 0 ;; *) return 1 ;; esac
    fi
}

apply_duty() {
    printf '%s\n' "$1" > "$fan" && matches_duty "$1"
}

stop_controller() {
    if read_temperatures && [ "$(fan_target "$cpu" "$gpu" "$severity")" = 0 ]; then
        apply_duty 0 || note "Could not verify fan off"
    else
        apply_duty 99 || note "Could not verify fallback duty"
        note "Stopped while warm or unobserved; leaving fallback duty until reboot"
    fi
    exit 0
}

duty=0
applied=0
cool_samples=0
fault=0
trap stop_controller HUP INT TERM
while [ ! -e "$module/disable" ] && [ ! -e "$module/remove" ]; do
    if read_temperatures; then
        [ "$fault" = 0 ] || note "Temperature readings recovered"
        fault=0
        fan_step "$cpu" "$gpu" "$severity"
    else
        [ "$fault" = 1 ] || note "Temperature readings unavailable; requesting fallback duty"
        fault=1
        duty=99
        cool_samples=0
    fi
    if [ "$duty" -ne "$applied" ] || ! matches_duty "$applied"; then
        if apply_duty "$duty"; then
            applied=$duty
            note "duty=$duty cpu=${cpu:-unknown} gpu=${gpu:-unknown} thermal=${severity:-unknown}"
        else
            note "PWM write/readback failed; trying fallback duty"
            duty=99
            cool_samples=0
            if apply_duty 99; then applied=99; fi
        fi
    fi
    sleep 2
done
stop_controller
