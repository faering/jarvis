# 0017. Handheld hardware: 5" DSI screen, I2S amp, NVMe on USB, battery from below
Status: Proposed (proposed by the agent on #279; buying is the user's decision). Date: 2026-12-13.

## Context
The parts bought for the handheld don't fit the Pi (the 5" Freenove is an ESP32 display, the
speaker module doesn't work), and the official 7" display is too big. Screen, speaker and
SSD decide the enclosure together. Fixed: Pi 5 with the AI HAT+ 2 on PCIe and a 16 mm
stacking header (its heatsink covers the top, it needs airflow), a USB mic, the IMX500
camera later. The Pi 5 has two MIPI ports, each camera or display. Research, sources and the
power budget: [the experiment note](../experiments/2026-12-13-handheld-hardware.md).

## Decision
- **Screen: Raspberry Pi Touch Display 2, 5"** (720x1280 IPS, DSI, touch, powered from
  GPIO pins 2 and 6). One MIPI port for the screen, the other for the IMX500. The UI runs
  landscape (1280x720) with a webview zoom of about 1.6, so the 800x480 design carries over.
- **Speaker: MAX98357A I2S amp + one 8 ohm driver**, wired to the HAT's pass-through
  header (GPIO 18, 19, 21, 5V, GND), `dtoverlay=max98357a`. Barge-in uses software echo
  cancellation (PipeWire echo-cancel, WebRTC AEC) over the USB mic and this output.
- **Storage: M.2 2230 NVMe (512GB) in a USB 3 enclosure with an RTL9210B or ASM2362
  bridge**; boot from it (`BOOT_ORDER=0xf14`), the SD card stays as the rescue disk.
- **Power: the official 27W supply** while docked; for battery, a board that feeds 5.1V 5A
  from below the Pi (Geekworm X1200, 2 x 18650) with `PSU_MAX_CURRENT=5000`. Peak load is
  about 25W, typical about 8W.
- **Enclosure:** vented (intake low, exhaust high, gap over the HAT heatsink), PETG or ASA
  near the heat, speaker in its own chamber away from the mic.

## Alternatives
- **Waveshare 5" DSI (D):** same resolution, optical bonding, 178 degree viewing angle;
  Pi 5 cable sold separately and pricier in the EU. Kept as the swap if the official
  panel's 85 degree angle disappoints.
- **Waveshare 5" HDMI AMOLED (960x544):** frees both MIPI ports, but touch and power load
  the USB budget, the micro-HDMI cable is bulky, and it costs the most.
- **800x480 DSI (4.3" or 5"):** cheaper and 1:1 with today's design, but coarse.
- **HyperPixel 4.0 (DPI):** takes every GPIO pin. Rejected.
- **Waveshare USB sound card (2 x 2.6W):** zero config, but spends USB budget the SSD
  needs. The fallback if I2S on Trixie is painful.
- **USB speakerphone with hardware AEC (Anker S330):** best barge-in out of the box, but a
  127 mm desk puck. The option for a desk dock, or if software AEC falls short.
- **An I2S audio HAT on top:** would sit on the AI HAT+ 2 heatsink. Rejected.
- **NVMe on PCIe (M.2 HAT):** the AI HAT+ 2 owns the only PCIe lane. Rejected.
- **USB-C power bank:** few offer 5V 5A, so USB drops to 600mA and the SSD may brown out.

## Consequences
- No new GPIO conflicts: the HAT uses power and ID pins only, the screen the 5V pins, the
  amp I2S pins; the battery board sits under the Pi on pogo pins (which GPIOs it reads for
  power loss and the fuel gauge is to check against GPIO 18, 19, 21).
- Only one camera fits while the screen is on DSI.
- The I2S output and USB mic run on separate clocks; the AEC has to cope (to check on the Pi).
- The hardware probe (ADR 0007) should look for the MAX98357A ALSA card as `speaker` and
  the DSI panel as `display`.
- The webview needs a zoom/scale setting for the 720x1280 panel (an app change, later).
- The stack is about 85 mm deep with the battery under the Pi: a chunky handheld.

## Revisit when
The parts are on the bench and the checks in the experiment note fail (AEC, UAS, heat or
power), or a second camera is wanted (then HDMI screen).
