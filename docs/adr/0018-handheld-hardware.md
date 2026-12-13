# 0018. Handheld hardware: screen, speaker, storage, battery and cellular (open)
Status: Proposed (proposed by the agent on #279, cellular added on #213; the choice is open
and is the user's).
Date: 2026-12-13.

## Context
The parts bought for the handheld don't fit the Pi (the 5" Freenove is an ESP32 display, the
speaker module doesn't work), and the official 7" display is too big. Screen, speaker,
SSD and battery decide the enclosure together, and the user designs and prints the
enclosure himself. Fixed: Pi 5 (16GB) with the AI HAT+ 2 on PCIe and a 16 mm stacking
header (its heatsink covers the top, so nothing stacks on it, and it needs airflow), a USB
mic, the IMX500 camera later on one of the two MIPI ports. Research, sources and the power
budget: [the experiment note](../experiments/2026-12-13-handheld-hardware.md). A cellular
modem inside the body, on its own Danish SIM, would keep Jarvis online without Wi-Fi
(#213); it competes for the same USB budget, space and airflow.

## Decision
**Open: nothing is chosen or bought yet.** The options, their specifications, sources, and
a recommendation per use case are laid out for the user to choose from:
- [Screen](../hardware/screen.md)
- [Speaker and amp](../hardware/speaker.md)
- [Battery](../hardware/battery.md)
- [Cellular uplink](../hardware/cellular.md)
- SSD: [section 3 of the experiment note](../experiments/2026-12-13-handheld-hardware.md#3-nvme-ssd-on-usb-3)

**Still to choose (the user):**
1. **Screen:** DSI (keeps USB free, takes the second MIPI port) or HDMI (both MIPI ports
   free, costs USB budget); then the panel (resolution, viewing angle, size).
2. **Speaker:** I2S amp on the GPIO pins (no USB, software echo cancellation) or USB audio
   (zero config, USB budget) or a USB speakerphone (hardware echo cancellation, desk only);
   then the driver.
3. **SSD:** whether to move the OS to an NVMe SSD on USB 3 now, and which enclosure (bridge
   chip) and drive.
4. **Battery:** keep the existing 5V power bank for now (USB limited to 600mA, SSD at risk),
   a UPS board under the Pi (2 or 4 cells), or a USB-C PD route.
5. **Cellular:** none yet, an LTE modem on USB beside the Pi with flex antennas inside the
   shell, or 5G (more power, heat and antennas); used as a fallback or as the primary
   uplink; then the SIM and data plan.
6. **Enclosure layout:** battery under the Pi (deeper) or beside it (wider).

When the user has chosen, this ADR records the choice and moves to Accepted.

## Alternatives
Listed per part in the documents above, including the agent's earlier proposal
(Touch Display 2 5", MAX98357A I2S amp, NVMe in a USB 3 enclosure, Geekworm X1200), which
stays one option among them. Rejected on fit, whatever is chosen: anything that stacks on
the AI HAT+ 2 (audio HATs, HyperPixel 4.0, PiPower 5, modem HATs), and NVMe or a 5G modem on
PCIe (the HAT owns the only lane).

## Consequences
These hold for any choice:
- Without a 5V 5A supply the Pi limits all USB devices to 600mA and disables USB boot, so
  every USB part (SSD, USB audio, HDMI screen touch) competes for that.
- A DSI screen leaves room for only one camera.
- The hardware probe (ADR 0007) has to recognise whichever speaker and display are picked.
- A 720x1280 screen needs a webview zoom setting (an app change, later).

## Revisit when
The user chooses (then record it here), or the parts are on the bench and the checks in
the documents fail (echo cancellation, USB stability, heat, power or reception).
