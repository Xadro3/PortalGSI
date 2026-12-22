#!/system/bin/sh
module=${0%/*}
patched=e1890fa940a97f94364e69262d0fcb64419cea3f289b61eb1c8a1b28b2243052

# Clear the marker only after Android has completed the patched boot.
for attempt in $(seq 1 90); do
    if [ "$(getprop sys.boot_completed)" = 1 ]; then
        [ "$(sha256sum /system/framework/framework.jar | awk '{print $1}')" = "$patched" ] || exit 1
        rm -f "$module/boot-pending"
        log -t PortalCameraListFix 'Patched framework boot completed'
        exit 0
    fi
    sleep 2
done
