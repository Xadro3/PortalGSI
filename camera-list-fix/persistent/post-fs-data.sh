#!/system/bin/sh
module=${0%/*}
payload="$module/framework.fixed.jar"
overlay="$module/system/framework/framework.jar"
pending="$module/boot-pending"

# Remove a prior mount-tree file before checking the unmodified framework.
# If the last patched boot never completed, leave the original in place.
if [ -f "$overlay" ]; then
    mv -f "$overlay" "$payload" || rm -f "$overlay"
fi
if [ -e "$pending" ]; then
    touch "$module/disable"
    exit 0
fi

original=9c76780e75ff22c191941766b8d7abad7d6529874953d7afa8ae5d7568172a9b
patched=e1890fa940a97f94364e69262d0fcb64419cea3f289b61eb1c8a1b28b2243052
[ "$(sha256sum /system/framework/framework.jar | awk '{print $1}')" = "$original" ] || exit 1
[ "$(sha256sum "$payload" | awk '{print $1}')" = "$patched" ] || exit 1
mkdir -p "$module/system/framework" || exit 1
touch "$pending" || exit 1
mv "$payload" "$overlay" || exit 1
