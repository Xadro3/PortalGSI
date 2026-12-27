# PortalGSI — Android 14 beta 0.1.4

## Already running PortalGSI Android 14?

You can add the reboot clock fix to an existing PortalGSI crDroid 10.13 installation **without reinstalling Android or erasing your data**. New installations with the 0.1.4 wizard include it automatically.

1. On the Portal, check **Settings > System > Date & time**. Make sure the date and time are correct before installation. If needed, set them manually, then enable **Set time automatically**. Leave it enabled so the module can run.
2. Download [PortalBootClock-0.1-test.zip](https://github.com/Xadro3/PortalGSI/releases/download/v0.1.4-beta/PortalBootClock-0.1-test.zip) to the Portal. If Google or HTTPS is failing, download it on your PC and copy the ZIP to the Portal's Downloads folder over USB. Keep it zipped.
3. Open **Magisk > Modules > Install from storage**. Select **PortalBootClock-0.1-test.zip** and wait for installation to finish.
4. Tap **Reboot**. Check the date and time after startup, connect to Wi-Fi, then open a secure website or Google Play. In Magisk, confirm **Portal Boot Clock** is enabled.
5. If the date is still wrong, check automatic time and try a network that permits UDP port 123. To roll back, disable **Portal Boot Clock** in Magisk and reboot.

The offline estimate uses a saved time and the hardware counter. If the counter resets or cannot be read, only the saved time is available until Android synchronizes over the network. The module is experimental and still needs a physical reboot test.

## New installations on Windows

Download [PortalGSI-0.1.4-beta.zip](https://github.com/Xadro3/PortalGSI/releases/download/v0.1.4-beta/PortalGSI-0.1.4-beta.zip).

Extract the entire Windows ZIP, then double-click `PortalGSI.exe`. Python and Android Platform Tools setup are unnecessary. Keep the executable, `profile.json`, `payload` and `platform-tools` together.

The beta is based on naz664's crDroid 10.13 March 2025 ARM64 GApps image with the tested Portal audio correction. The first run downloads and verifies the exact upstream archive, then constructs the tested system image locally. Magisk Manager is downloaded from its official pinned release. The Portal boot clock, fan and Google camera-list fixes and the Portal Hardware Test APK are included. Daijishō and forced landscape are independent opt-ins and unchecked initially. The installer never includes the developer's stock firmware, calibration, account information or device-specific backups.

## Requirements

- Windows 10/11, an unpacked installer, internet access to GitHub or the exact local crDroid archive, and a working USB data cable.
- Pimax Portal QLED, LCD or Retro with Android 10, ARM64, VNDK 29 and compatible dynamic A/B partitions. The QLED 256 GB with April 2024 firmware on slot B is the lab-tested variant. LCD and Retro users can knowingly try this beta once the required technical checks pass. Select your actual variant because Android's model property alone does not distinguish the panel versions.
- An already unlocked bootloader and working Magisk root on stock Android for backup and the required fixes on the installed system. Unlocking and initial boot-image patching on unrooted Portals are not automated by this beta. Never flash another owner's boot image.
- Enable USB debugging in Android Developer options and accept your PC authorization prompt. Charge to at least 60% and keep the USB data cable connected. If Android does not report external charging power, the installer displays an advisory and allows you to proceed with sufficient battery. The battery level is checked again immediately before reboot.
- Allow approximately 6 GiB for the image preparation cache and about 16–20 GiB for the stock backup (the wizard checks actual sizes). Back up personal files, saves and apps yourself before permanent installation.

## Try or install

1. Select the Portal variant and click **Check connected Portal**. Read each warning. The wizard allows experimental hardware/firmware deviations when the necessary architecture, partition, root and unlock checks pass. Slot A owners can proceed after acknowledging the warning. The installer uses the device's current active slot.
2. Select your optional features. Select a backup destination with enough space. If you have the exact `crDroid-10.13-arm64_bgN-Unofficial.img.xz`, you may browse to it to avoid downloading it again.
3. **Try Android 14 (DSU)** uses separate guest data and preserves stock Android. The known stock DSU implementation requires at least 40% free internal storage. First boot is a temporary test. After offline Android setup and module staging, select **Return to stock (DSU)** and then **Try Android 14 (DSU)** again to boot with the fixes active. Both one-shot boots require confirmation. A failed trial may need manual return from the bootloader; automatic fallback is not guaranteed. Other stock DSU implementations have not been tested. Permanent install is an independent action.
4. **Install Android 14** copies and verifies this device's stock super, logical system, boot and AVB files before asking to flash. It flashes the current logical system and that slot's top-level vbmeta, then resets userdata and metadata. **This erases internal personal files, apps, saves and DSU guest data.** The original slot and device identity are checked again in fastbootd. A separate verified stock backup permits experimental recovery.
5. During the first Android 14 boot, leave Wi-Fi disconnected on the Connect to Wi-Fi screen. Choose **Set up offline** (German: **Offline einrichten**), confirm Continue, and skip Google initially. If the option is missing, see the offline setup help below. Enable/approve USB debugging again if required. The wizard installs Magisk Manager, the mandatory boot clock, fan and Google camera-list modules, and your optional components. When asked, open Magisk > Superuser and temporarily grant Shell access. The wizard checks completed startup, framework hash and module activation after reboot. Use **Finish Android 14 setup** if an interruption happens after the first system boot.
6. **Register Google device** copies the current installation's private GSF ID to the Windows clipboard and opens Google's registration page with your confirmation. Sign in yourself and paste/register the ID. The patched lab Portal successfully completed Google account sign-in and downloaded a free app after reboot. Certification, purchases, and individual games still require testing. The clock is synchronized to the PC during setup; the boot clock module handles subsequent restarts when automatic time is enabled.
7. Test your own controllers, detached/attached mode if applicable, cooling, Wi-Fi, sound, display, sleep/wake and games. Use **Export compatibility feedback** to save a report you can review and share manually. The exporter excludes the USB serial, GSF ID, account data and private firmware images.

## USB debugging after the first DSU boot

The trial has its own developer settings. Stay in Android 14 and finish offline setup. Open **Settings > About phone** (or **About device**) and tap **Build number** seven times. Open **Settings > System > Developer options**, enable **USB debugging**, reconnect your data cable and approve the computer prompt. If the wizard timed out, select **Finish Android 14 setup**. Allow Shell in Magisk when asked so the wizard can verify the boot mode if Android hides its DSU property.

If you started a one-shot trial from stock Android 10 and want to leave, use the Portal's ordinary **Restart**. Once Android 10 is back, reconnect USB, authorize debugging and select **Return to stock (DSU)** with the original backup folder selected to verify the return. Avoid switching slots, erasing guest data or flashing to resolve a detection error. A permanent Android 14 install needs its own recovery procedure.

## Offline setup help

The Google camera-list fix is staged after initial setup and activates when Android boots again. On a first boot, Google setup can loop even when Wi-Fi is connected. The Portal's clock may also be wrong.

1. If setup is looping, tap Back until you reach Connect to Wi-Fi. Disconnect Wi-Fi and any Ethernet adapter. Choose **Set up offline** at the network selection screen, then confirm **Continue**.
2. With authorized USB debugging, select **Help with offline setup** in PortalGSI. It verifies the connected Android 14 Portal, attempts to synchronize the clock, turns off Wi-Fi and guides you through the native setup screens. **Finish Android 14 setup** also offers this assistance if setup is incomplete. If USB authorization is unavailable, the on-device offline setup must be completed manually first.
3. Complete the remaining screens, including device lock options, until Home appears. After completing **Finish Android 14 setup** and activating the required modules, reconnect Wi-Fi and add your Google account. For DSU, return to stock and boot the guest again as instructed by the installer so the modules activate.

## Recovery and interruptions

Beta 0.1.1 addresses the initial reports of a charging error at 100% and a partition layout error on slot A. Empty logical partition entries are accepted when the active system and vendor have valid linear extents and the image fits. If the partition check still stops, use **Export compatibility feedback** to save the partition report and error for review before sharing.

Stock recovery is experimental. The lab Portal has verified backups and working USB bootloader/fastbootd transport, but an end-to-end stock restore and independent cold recovery entry have not yet been verified. This is a tester beta, with a real risk of boot or hardware incompatibility. Never disconnect USB while a write is in progress, and inspect the device before retrying a failed operation.

If the Portal is in bootloader fastboot and Windows cannot see it, inspect Windows Device Manager. The lab Portal's exact `USB\VID_18D1&PID_D00D` interface was bound to Google's Android Bootloader Interface driver. Windows may require manual administrator selection for that ID. Do not select an arbitrary USB driver. ADB USB debugging and userspace fastbootd need working drivers as well.

**Restore stock backup (beta)** accepts the `stock-backup.json` produced by this installer for the same USB device and active slot. It verifies the original logical system and vbmeta images, restores them through fastbootd and factory-resets internal data. The full original super and boot-chain images remain available locally for expert assistance if that narrow restoration cannot complete. The wizard does not flash GPTs, bootloaders, calibration, modem or arbitrary backups.

The backup folder contains private device data. Do not share it. Share only the reviewed feedback report. `run.json` retains the last operation checkpoint. If a flash fails, keep the backup and record the screen and checkpoint for diagnosis. Do not relock the bootloader on a modified image.

## Release status and sources

The lab QLED has successful permanent Android 14 boots, working speakers, controller navigation, fan control, Play Store and owner-reported native performance testing. No second hardware variant has completed this installer yet. RGB, 4K mode, VR and full restore validation are outstanding. Fixed rotation can affect portrait-only apps, which is why this module is optional.

- crDroid GSI: https://github.com/naz664/crDroid_gsi/releases/tag/v2025.03.08
- Magisk: https://github.com/topjohnwu/Magisk/releases/tag/v30.7
- Daijishō (optional): https://github.com/TapiocaFox/Daijishou/releases/tag/v1.5.0
- Android Platform Tools: https://developer.android.com/tools/releases/platform-tools
- Pimax model specifications: https://eu.pimax.com/pages/portal
- Google device registration: https://www.google.com/android/uncertified/

The Android image is retrieved from the publisher and patched locally. The bundle contains only the reviewed compatibility modules, image delta, tested Windows Platform Tools, and installer runtime. This is a local beta build for evaluation; confirm applicable third-party redistribution terms before posting it publicly.

## Development

Python 3.11 or newer is required for the source build on Windows. The installer uses Tkinter. Run the offline regression tests with `python -m unittest test_beta_installer`. To rebuild the executable using the verified payload and platform tools from the extracted beta release, install PyInstaller (`python -m pip install PyInstaller==6.22.3`) and run `python -m beta_installer.build_beta --payload-source PATH_TO_EXTRACTED_BETA`. The output is under `artifacts/releases/`. For a source-mode launch after preparing the bundle, run `python -m beta_installer.app`.

The Magisk module scripts and hardware diagnostic APK source are included. The camera correction can be reproduced with `prepare_camera_list_fix.py` against the pinned upstream framework JAR. The build reuses verified binary payloads so source builds need no device-specific firmware or signing keys.

Rebuild the standalone clock ZIP using `python hardware-test/portal-boot-clock/build.py`. Run its simulated boot tests with `python -m unittest test_portal_boot_clock` using Git for Windows with its bundled shell.
