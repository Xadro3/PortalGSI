#!/system/bin/sh
module=$MODPATH
. "$module/clock.sh"
supported_portal || abort "This module requires the PortalGSI crDroid 10.13 Android 14 build."
set_perm "$module/service.sh" 0 0 0755
set_perm "$module/clock.sh" 0 0 0644
reference=$(date +%s)
if auto_time && latest=$(network_epoch); then reference=$latest; fi
if save_anchor "$reference"; then
    ui_print "Saved current time. Verify date and time before rebooting."
else
    ui_print "Clock reference unavailable. First boot will need network time."
fi
