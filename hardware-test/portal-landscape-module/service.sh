#!/system/bin/sh
module=${0%/*}

[ "$(id -u)" = 0 ] || exit 0
[ "$(getprop ro.build.version.release)" = 14 ] || exit 0
[ "$(getprop ro.crdroid.display.version)" = "crDroidAndroid-14.0--v10.13" ] || exit 0
[ "$(getprop ro.vendor.build.version.sdk)" = 29 ] || exit 0
[ "$(uname -r)" = 4.19.81-perf ] || exit 0
[ "$(getenforce)" = Enforcing ] || exit 0

module_enabled() {
    [ ! -e "$module/disable" ] && [ ! -e "$module/remove" ]
}

landscape_locked() {
    [ "$(/system/bin/wm user-rotation 2>/dev/null)" = "lock 1" ] &&
        [ "$(/system/bin/wm fixed-to-user-rotation 2>/dev/null)" = enabled ]
}

apply_landscape() {
    /system/bin/wm user-rotation lock 1 >/dev/null 2>&1 &&
        /system/bin/wm fixed-to-user-rotation enabled >/dev/null 2>&1 &&
        landscape_locked
}

# Apply as soon as WindowManager responds, including during initial setup.
for attempt in $(seq 1 90); do
    module_enabled || exit 0
    if apply_landscape; then
        /system/bin/log -t PortalLandscape "Verified fixed landscape rotation"
        break
    fi
    sleep 2
done

# Android or an app can restore auto-rotation or rotation 0 after startup.
# Leave the active display alone while both parts of the lock are correct.
while module_enabled; do
    if ! landscape_locked; then
        if apply_landscape; then
            /system/bin/log -t PortalLandscape "Restored fixed landscape rotation"
        else
            /system/bin/log -p e -t PortalLandscape "Unable to restore landscape rotation"
        fi
    fi
    sleep 3
done
