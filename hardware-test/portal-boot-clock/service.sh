#!/system/bin/sh
module=${0%/*}
. "$module/clock.sh" || exit 1
supported_portal || exit 0

# Magisk late_start: Binder calls here never block the post-fs-data boot path.
for attempt in $(seq 1 90); do
    case "$(cmd time_detector is_auto_detection_enabled 2>/dev/null)" in
        true) break ;;
        false) exit 0 ;;
    esac
    sleep 2
done

# Android owns server configuration, DNS, UDP/123 and subsequent normal polls.
# Stop after the first verified fix or a bounded offline retry period.
for delay in 0 5 10 20 40 80 160 300; do
    sleep "$delay"
    [ ! -e "$module/disable" ] && [ ! -e "$module/remove" ] || exit 0
    auto_time || exit 0
    if target=$(estimate); then
        correct_clock "$target" offline || log -p w -t PortalClock "Offline clock restore failed."
    fi
    if ! target=$(network_epoch); then
        cmd network_time_update_service force_refresh >/dev/null 2>&1
        target=$(network_epoch) || continue
    fi
    auto_time || exit 0
    if correct_clock "$target" network; then
        save_anchor "$target" || log -p w -t PortalClock "Unable to save network reference."
        log -t PortalClock "Verified Android network time."
        exit 0
    fi
done
log -p w -t PortalClock "Network time unavailable. Android automatic time will continue polling."
