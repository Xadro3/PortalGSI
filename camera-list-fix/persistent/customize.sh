#!/system/bin/sh
original=9c76780e75ff22c191941766b8d7abad7d6529874953d7afa8ae5d7568172a9b
patched=e1890fa940a97f94364e69262d0fcb64419cea3f289b61eb1c8a1b28b2243052

[ "$(getprop ro.crdroid.display.version)" = 'crDroidAndroid-14.0--v10.13' ] || abort 'Unsupported Android image'
current=$(sha256sum /system/framework/framework.jar | awk '{print $1}')
[ "$current" = "$original" ] || [ "$current" = "$patched" ] || abort 'Framework hash mismatch'
[ "$(sha256sum "$MODPATH/framework.fixed.jar" | awk '{print $1}')" = "$patched" ] || abort 'Patched framework hash mismatch'
set_perm "$MODPATH/framework.fixed.jar" 0 0 0644 u:object_r:system_file:s0
set_perm "$MODPATH/post-fs-data.sh" 0 0 0755
set_perm "$MODPATH/service.sh" 0 0 0755
