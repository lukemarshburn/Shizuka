#!/system/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
ui_print 'Shizuka Bluetooth / verified device backend'
ui_print 'Exact stock and payload hashes required; late runtime mounts only.'
ui_print 'Codec and device preferences are managed by Android Bluetooth Settings.'
ui_print 'Optional extension settings: /data/adb/shizuka/config.conf'
ui_print 'Legacy extension settings remain readable; device-setting replay is disabled.'
ui_print 'Action opens the native Shizuka settings app.'
ui_print 'Explicit activation: sh /data/adb/modules/s25_aptx_adaptive/apply.sh'
ui_print 'Rollback: sh /data/adb/modules/s25_aptx_adaptive/control.sh rollback'
ui_print 'Full reboot flow has not been verified.'
# Release ZIPs carry deltas instead of patched proprietary files. Rebuild them from
# this phone's own stock firmware; every input and output hash must match exactly.
if [ -f "$MODPATH/payload/deltas.txt" ]; then
 BB=/data/adb/ksu/bin/busybox
 [ -x "$BB" ] || abort '! KernelSU busybox is unavailable'
 sha() { value=$("$BB" sha256sum "$1") || return 1; echo "${value%% *}"; }
 ui_print '- Rebuilding patched files from this phone'"'"'s stock firmware'
 [ "$(sha "$MODPATH/policy.dex")" = "$(cat "$MODPATH/policy.sha256")" ] || abort '! policy.dex hash mismatch; download the release again'
 while read -r name stock_sha stock_path; do
  [ -n "$name" ] || continue
  case "$name" in patched-*) ;;*) abort "! unexpected payload name: $name";;esac
  actual=$(sha "$stock_path" 2>/dev/null || true)
  if [ "$actual" != "$stock_sha" ]; then
   ui_print "! $stock_path does not match the firmware this release was built for."
   ui_print "! Device: $(getprop ro.product.model) $(getprop ro.build.version.incremental)"
   ui_print '! If Shizuka is currently active, tap Restore stock session in the app'
   ui_print '! (or: su -c sh /data/adb/modules/s25_aptx_adaptive/control.sh rollback),'
   ui_print '! then install again.'
   abort '! Installation cancelled; nothing was changed.'
  fi
  CLASSPATH="$MODPATH/policy.dex" app_process /system/bin PayloadPatch "$stock_path" "$MODPATH/payload/$name.shzd" "$MODPATH/payload/$name" >/dev/null </dev/null \
   || abort "! Could not rebuild $name"
  expected=$("$BB" awk -v n="$name" '$2==n {print $1}' "$MODPATH/payloads.sha256")
  [ -n "$expected" ] && [ "$(sha "$MODPATH/payload/$name")" = "$expected" ] || abort "! Rebuilt $name has the wrong hash"
  rm -f "$MODPATH/payload/$name.shzd"
  ui_print "  $name ok"
 done < "$MODPATH/payload/deltas.txt"
 rm -f "$MODPATH/payload/deltas.txt"
fi
# KernelSU manages WebUI ownership and SELinux labels itself.
for item in "$MODPATH"/*; do
 [ "${item##*/}" = webroot ] && continue
 if [ -d "$item" ]; then
  set_perm_recursive "$item" 0 0 0755 0644
 else
  set_perm "$item" 0 0 0644
 fi
done
[ ! -f "$MODPATH/dsp-capture" ] || set_perm "$MODPATH/dsp-capture" 0 0 0755

# The internal UI is registered by Action from the final module directory.
# Do not install an orphan APK from an installer staging directory.
ui_print 'The Action-only internal UI is included; Action registers it for this Root session.'
