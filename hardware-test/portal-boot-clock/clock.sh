# Shared by Magisk installation and late_start service. All times are UTC seconds.
supported_portal() {
    [ "$(id -u)" = 0 ] &&
    [ "$(getprop ro.product.manufacturer | tr A-Z a-z)" = pimax ] &&
    [ "$(getprop ro.product.model | tr A-Z a-z)" = portal ] &&
    [ "$(getprop ro.board.platform)" = kona ] &&
    [ "$(getprop ro.build.version.release)" = 14 ] &&
    [ "$(getprop ro.vendor.build.version.sdk)" = 29 ] &&
    [ "$(getprop ro.crdroid.display.version)" = "crDroidAndroid-14.0--v10.13" ]
}

uint() {
    case "$1" in ''|*[!0-9]*|0?*) return 1 ;; esac
    [ "${#1}" -le 13 ]
}

plausible() {
    # Reject the observed 1970 RTC and March 2025 ROM build-time defaults.
    uint "$1" && [ "${#1}" -le 10 ] && [ "$1" -ge 1767225600 ] && [ "$1" -le 2147483647 ]
}

rtc_seconds() {
    local rtc value day tod
    rtc=/sys/class/rtc/rtc0
    value=$(cat "$rtc/since_epoch" 2>/dev/null)
    if ! uint "$value"; then
        day=$(cat "$rtc/date" 2>/dev/null) || return 1
        tod=$(cat "$rtc/time" 2>/dev/null) || return 1
        value=$(date -u -d "$day $tod" +%s 2>/dev/null) || return 1
    fi
    uint "$value" && [ "$value" -le 2147483647 ] && echo "$value"
}

save_anchor() {
    local rtc
    plausible "$1" || return 1
    rtc=$(rtc_seconds) || rtc=0
    (umask 077; printf '%s %s\n' "$1" "$rtc" > "$module/anchor.new") &&
        mv -f "$module/anchor.new" "$module/anchor"
}

estimate() {
    local wall then_rtc extra now_rtc delta
    [ -f "$module/anchor" ] || return 1
    read -r wall then_rtc extra < "$module/anchor" || return 1
    plausible "$wall" && uint "$then_rtc" && [ "$then_rtc" -le 2147483647 ] && [ -z "$extra" ] || return 1
    now_rtc=$(rtc_seconds) || now_rtc=0
    delta=$((now_rtc - then_rtc))
    # An RTC that restarted or jumped cannot establish time spent powered off.
    if [ "$then_rtc" -gt 0 ] && [ "$delta" -ge 0 ] && [ "$delta" -le 31622400 ]; then
        wall=$((wall + delta))
    fi
    plausible "$wall" && echo "$wall"
}

network_epoch() {
    local sample elapsed epoch uptime age
    # Android 14 reports the last SNTP measurement and elapsedRealtime at
    # measurement. A previous-boot sample cannot be used with this uptime.
    sample=$(cmd time_detector get_network_time 2>/dev/null) || return 1
    elapsed=$(echo "$sample" | sed -n 's/^NetworkTimeSuggestion{mUnixEpochTime=UnixEpochTime{mElapsedRealtimeMillis=\([0-9]*\),.*/\1/p')
    epoch=$(echo "$sample" | sed -n 's/^NetworkTimeSuggestion{[^}]*mUnixEpochTimeMillis=\([0-9]*\)}.*/\1/p')
    uptime=$(cut -d. -f1 /proc/uptime)
    uint "$elapsed" && uint "$epoch" && uint "$uptime" || return 1
    # Portal mksh arithmetic is 32-bit. Strip milliseconds as text first.
    elapsed=${elapsed%???}
    epoch=${epoch%???}
    uint "$elapsed" && plausible "$epoch" || return 1
    age=$((uptime - elapsed))
    [ "$age" -ge 0 ] && [ "$age" -le 86400 ] || return 1
    epoch=$((epoch + age))
    plausible "$epoch" && echo "$epoch"
}

auto_time() {
    [ "$(cmd time_detector is_auto_detection_enabled 2>/dev/null)" = true ]
}

correct_clock() {
    local target now diff
    target=$1
    plausible "$target" || return 1
    now=$(date +%s)
    uint "$now" || return 1
    diff=$((target - now))
    # Offline estimates are a lower bound. Only a network fix may move back.
    if [ "$2" = offline ] && [ "$diff" -le 5 ]; then return 0; fi
    if [ "$diff" -gt 5 ] || [ "$diff" -lt -5 ]; then
        auto_time || return 1
        cmd alarm set-time "${target}000" >/dev/null 2>&1 || return 1
        now=$(date +%s)
        uint "$now" || return 1
        diff=$((target - now))
        [ "$diff" -ge -5 ] && [ "$diff" -le 5 ] || return 1
        log -t PortalClock "Clock corrected from $2 reference."
    fi
}
