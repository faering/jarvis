# Handheld hardware: screen, speaker, SSD, power and enclosure (#279)

Desk research only, nothing bought or measured. Prices and stock as seen on 2026-12-13
(1 EUR is about 7.46 DKK). The "Pick" lines below are the agent's first proposal, not a
decision: the options to choose from are in [screen](../hardware/screen.md),
[speaker](../hardware/speaker.md) and [battery](../hardware/battery.md)
([ADR 0018](../adr/0018-handheld-hardware.md)).

**Fixed:** Pi 5 (16GB) with the AI HAT+ 2 on its 16 mm stacking header and the PCIe FFC,
the USB mic, the AI Camera (IMX500, CSI, bought later), a Bambu Lab P2S printed enclosure.

## Constraints that drive the choice
- **MIPI:** the Pi 5 has two 4-lane MIPI transceivers (CAM/DISP 0 and 1), each a camera
  *or* a display, with 22-way "mini" FPC connectors that need adapter cables
  ([Raspberry Pi 5 launch post](https://www.raspberrypi.com/news/introducing-raspberry-pi-5/)).
  A DSI screen takes one, the IMX500 the other: no room for a second camera.
- **GPIO:** the AI HAT+ (and HAT+ 2) only uses the power pins (2, 4, 1, 17) and the ID
  EEPROM pins (27, 28); the rest passes through its stacking header
  ([Sixfab AI HAT+ reference](https://docs.sixfab.com/docs/ai-hat-plus-raspberry-pi-5-specifications),
  [AI HAT+ docs](https://www.raspberrypi.com/documentation/accessories/ai-hat-plus.html)).
  Its heatsink (about 42.5 x 64 mm) covers the HAT, so **nothing should stack on top of
  it**; a breakout wired to the pass-through header is fine, a second HAT is not.
- **USB power:** with a 5V 5A supply the Pi gives USB devices 1.6A in total, with anything
  else 600mA ([USB PD on Raspberry Pi 5](https://pip-assets.raspberrypi.com/categories/685-app-notes-guides-whitepapers/documents/RP-009856-WP-1-USB%20Power%20delivery%20on%20Raspberry%20Pi%205.pdf)).
  The SSD, mic and any USB audio share that 1.6A. The GPIO 5V pins are not behind that
  limiter.
- **UI:** the Tauri window is designed at 800x480 (`frontend/src-tauri/tauri.conf.json`)
  and the presence screens already handle portrait and landscape (ADR 0010).

## 1. Screen (4-5.5", touch)

| | [Pi Touch Display 2, 5"](https://www.raspberrypi.com/news/a-new-5-variant-of-raspberry-pi-touch-display-2/) | [Waveshare 5inch DSI LCD (D)](https://www.waveshare.com/5inch-dsi-lcd-d.htm) | [Waveshare 5inch HDMI AMOLED](https://www.waveshare.com/5inch-hdmi-amoled.htm) |
|---|---|---|---|
| Panel | 720x1280 IPS, 5-point touch | 720x1280 IPS, optical bonding, 5-point | 960x544 AMOLED, optical bonding |
| Link | DSI (22-to-15 way cable for Pi 5 included) | DSI (Pi 5 cable not included) | micro-HDMI video, USB for touch and power |
| Power | from GPIO pins 2 and 6 | 5V from the Pi (GPIO or pogo pins) | from USB (eats the 1.6A budget) |
| Size | 91.5 x 143.5 mm, 16 mm deep | about 91.5 x 143.4 mm, 8 mm thick (retail listing) | not published |
| MIPI port | uses one | uses one | none, both stay free |
| Price | EUR 53.37 [raspberrypi.dk](https://raspberrypi.dk/en/product/officiel-raspberry-pi-5-touch-display-2/) (in stock), EUR 43.50 [BerryBase](https://www.berrybase.at/en/raspberry-pi-touch-display-2-5-portrait) | USD 55.99 at Waveshare, about EUR 80 at [OpenELAB](https://openelab.io/products/waveshare-5inch-dsi-capacitive-5) | USD 82.99 at Waveshare |

Sources: [Touch Display 2 docs](https://www.raspberrypi.com/documentation/accessories/touch-display-2.html)
(power, cables, outline, `dtoverlay=vc4-kms-dsi-ili9881-5inch`), Waveshare product pages.
Cheaper 800x480 DSI panels exist (Waveshare
[4.3"](https://raspberrypi.dk/en/product/43-dsi-lcd-display/), EUR 42.67, and
[5"](https://www.waveshare.com/5inch-dsi-lcd.htm), USD 39.99): they match the 800x480
design 1:1 but look coarse next to 720x1280 at the same size.
Rejected: [HyperPixel 4.0](https://pinout.xyz/pinout/hyperpixel4) (DPI uses all GPIO,
including I2C and the I2S pins).

**Readability:** 720x1280 on 5" is about 290 ppi. Rotated to landscape (1280x720) with a
webview zoom of about 1.6 the UI gets roughly 800x450 CSS px, close to today's 800x480
design. Its 85 degree viewing angle (Touch Display 2) is narrower than the Waveshare's
178 degrees, which matters when the device lies on a desk.

**Pick:** Touch Display 2, 5". Official, in stock in Denmark, cable and mounting included,
powered off the GPIO rail, no driver. Alternative: Waveshare (D) if the viewing angle
or a thinner, bonded panel matters. HDMI AMOLED only if a second camera ever needs the
other MIPI port (the presence screens already drift and dim against burn-in).

## 2. Speaker and amp

| | [Adafruit MAX98357A I2S amp](https://www.adafruit.com/product/3006) | [Waveshare USB sound card](https://www.tinytronics.nl/en/audio/amplifiers/waveshare-usb-sound-card-with-audio-amplifier-2.6w) | [Anker PowerConf S330](https://www.amazon.de/-/en/PowerConf-Speaker-Conference-Microphones-Coverage-black/dp/B09FJ7LWX4) |
|---|---|---|---|
| What | I2S DAC + 3W class-D mono amp, 4-8 ohm | USB codec + 2 x 2.6W class-D amp, built-in mic | USB speakerphone, 4 mics, hardware echo cancellation |
| Link | GPIO 18, 19, 21 + 5V + GND via the HAT pass-through header, `dtoverlay=max98357a` | USB, driver-free | USB-C |
| Power | GPIO 5V rail, outside the USB limit | USB budget | USB budget |
| Size | about 18 x 18 mm breakout | 53 x 24 x 14 mm | 127 x 135 x 49 mm puck |
| Echo for barge-in | software AEC; output and USB mic run on different clocks | software AEC; can capture and play on one clock if its mic is used | in hardware, best out of the box |
| Price | EUR 5.90 [BerryBase](https://www.berrybase.de/en/adafruit-i2s-3w-class-d-amplifier-breakout-max98357a) (out of stock), EUR 7.14 [Semageek](https://boutique.semageek.com/en/810-amplifier-i2s-3w-class-d-max98357a-3008151745020.html) | EUR 8.50 Tinytronics (in stock) | about 800 SEK (Amazon) |

Driver: [Waveshare 8 ohm 5W speaker set](https://www.tinytronics.nl/en/audio/speakers/speakers/waveshare-speaker-set-8%cf%89-5w)
(EUR 6.75, 99 x 44.5 x 21 mm) or a 50 mm
[Visaton K 50 WP](https://www.nonsolospeakers.com/fullrange-1-to-8-5cm-20cm/17628-visaton-k-50-wp-8-micro-full-range-speaker.html)
(8 ohm, IP65). A 2-3W class-D amp into an 80-85 dB/1W/1m driver gives roughly 83-88 dB
at 1 m: enough for speech in a room, not for music. A closed back volume in the print
helps more than more watts.

**Barge-in:** none of the small options has acoustic echo cancellation. PipeWire's
[echo-cancel module](https://darix.pages.freedesktop.org/pipewire/page_module_echo_cancel.html)
(WebRTC AEC) wraps any mic and speaker pair; the agent then records the echo-cancelled
source. Keep the mic away from the speaker and decouple the speaker chamber from the shell.
The S330 does it in hardware and the [Kenzy project](https://docs.kenzy.ai/choosing-a-speakerphone/)
picked it for exactly that, but it is a desk puck, not a handheld part.

**Pick:** MAX98357A + one 8 ohm driver. No USB budget used, no HAT stacked on the
heatsink, tiny. Known snag: on Trixie it needed an `/etc/asound.conf` (dmix and softvol)
before it made sound ([forum thread](https://forums.raspberrypi.com/viewtopic.php?t=395006)).
Alternative: the Waveshare USB card (zero config). The S330 stays the option for a desk
dock mode, or if software AEC is not good enough.

## 3. NVMe SSD on USB 3

- **Bridge chip matters more than the brand.** RTL9210(B) and ASM2362 are the usual picks;
  RTL9210 enclosures have crashed under UAS on a Pi 5 until the UAS quirk was set, and they
  drew about 4W ([Pi 5 NVMe and USB woes](https://rys.pw/books/wiki/page/raspberry-pi-5-nvme-and-usb-woes)).
  JMS583 has a history of UAS timeouts and warm-reboot detection issues on the Pi.
- **Enclosure:** [UGREEN 10Gbps M.2 NVMe](https://ai-eu.ugreen.com/products/ugreen-nas-10gbps-m2-nvme-ssd-enclosure)
  (RTL9210, 2230-2280, UASP) or an ASM2362 one such as Alxum's. The Pi 5's USB 3 runs at
  5 Gbps, so a 10 Gbps enclosure is headroom, not speed.
- **Drive:** a 2230 drive keeps the option of a shorter enclosure later. Cheapest 512GB
  2230 on [PriceRunner](https://www.pricerunner.dk/sp/2230-512gb.html): Micron 2400 at
  568 kr. The [Raspberry Pi SSD 256GB](https://raspberrypi.dk/en/product/256gb-m-2-ssd-nvme-raspberry-pi/)
  (2230, Gen 3) is out of stock there at EUR 120. 256GB is enough (models are a few GB
  each, ADR 0012); 512GB leaves room for logs and model churn.

**Boot from it** (`sudo rpi-eeprom-config --edit`, see the
[bootloader docs](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html)):
```
BOOT_ORDER=0xf14            # read right to left: USB (4), then SD (1), then retry (f)
PSU_MAX_CURRENT=5000        # only on a supply that can't say 5A over USB PD (battery board)
USB_MSD_STARTUP_DELAY=3000  # only if the enclosure is slow to appear
```
The Pi 5 default is `0xf461` (SD, NVMe, USB), so with no SD card it already falls through
to USB ([forum](https://forums.raspberrypi.com/viewtopic.php?t=366106)). Flash the SSD with
Raspberry Pi Imager on a PC, keep the old SD card as the rescue disk. If the bridge
misbehaves under UAS, add `usb-storage.quirks=<vid>:<pid>:u` to `cmdline.txt` (from
`lsusb`). With the OS on the SSD, Docker images, models and logs leave the SD card with it.

## 4. Power budget

Rough peaks from published figures; nothing measured yet.

| Load | Typical | Peak | Source |
|---|---|---|---|
| Pi 5, CPU busy | 3W idle | 9W | [raspberry.tips](https://raspberry.tips/en/raspberrypi-tutorials/raspberry-pi-power-consumption-update-2026-all-models-compared) (8.8W full load) |
| AI HAT+ 2 | 1.2W idle | 5W | [faceofit](https://www.faceofit.com/raspberry-pi-ai-hat-2-compatibility/) (3.5-4.5W vision; secondary source) |
| Screen | 1W | 2W | Waveshare 5" DSI listing (1-2W); assumed similar for Touch Display 2 |
| Amp + speaker (speech) | 0.5W | 3W | 3W amp rating |
| SSD in enclosure | 1W | 4W | rys.pw (3.98W) |
| USB mic | 0.3W | 0.5W | estimate |
| IMX500 camera (later) | 1W | 1.5W | estimate |
| **Total** | **about 8W** | **about 25W** | |

- **Official 27W supply:** covers the peak, and its 5V 5A profile unlocks the 1.6A USB
  budget the SSD needs. Fine for a docked device.
- **Battery:** USB-C power banks rarely offer 5V 5A, so the Pi falls back to 600mA USB
  and the SSD may brown out. A board that feeds 5.1V 5A from below the Pi keeps the GPIO
  header free: [Geekworm X1200](https://geekworm.com/products/x1200) (2 x 18650, 85 x 56 mm,
  EUR 59.90 at [HackSpark](https://hackspark.fr/en/power-and-energy/3074-geekworm-x1200-2-cell-18650-51v-5a-ups-hat-for-raspberry-pi-5-series.html), out of stock)
  or the 4-cell [X1202](https://geekworm.com/products/x1202) (USD 52). Two 3500 mAh cells
  hold about 25 Wh: about 2-3 hours at a typical 8-12W, 1 hour flat out. It charges from
  a USB-C 5V 5A supply and doubles as a UPS for safe shutdown.

## 5. Enclosure notes
- **Stack:** Pi 5 with Active Cooler, 16 mm header, AI HAT+ 2 with heatsink: about 45 mm
  over the Pi's base. Behind a 5" Touch Display 2 (16 mm) and with an X1200 below
  (18650 cells are 18.6 mm), the body is roughly 100 x 155 x 85 mm. That is a chunky
  handheld; the battery beside the Pi instead of under it trades depth for width.
- **Airflow:** the HAT is rated 0-50 degrees C ambient
  ([Waveshare wiki](https://www.waveshare.com/wiki/Raspberry_Pi_AI_HAT+_2)). Intake low,
  exhaust high, an air gap over the HAT heatsink and the Active Cooler's intake kept
  clear. Consider a 30-40 mm fan pulling out over the HAT. Print the inner frame in PETG
  or ASA on the P2S, not PLA, near the heatsinks.
- **Acoustics:** speaker in its own closed chamber facing out, mic at the far end, both
  soft-mounted.
- **Cables:** the DSI and CSI ribbons leave the Pi on the same edge; plan the camera
  window and screen orientation around that. Keep the I2S wires short.

## Shopping list (Denmark/EU, the user's call)

| Part | Where | Price |
|---|---|---|
| Raspberry Pi Touch Display 2, 5" | [raspberrypi.dk](https://raspberrypi.dk/en/product/officiel-raspberry-pi-5-touch-display-2/) or [BerryBase](https://www.berrybase.at/en/raspberry-pi-touch-display-2-5-portrait) | EUR 43.50-53.37 |
| Adafruit MAX98357A I2S amp | [Semageek](https://boutique.semageek.com/en/810-amplifier-i2s-3w-class-d-max98357a-3008151745020.html) or [BerryBase](https://www.berrybase.de/en/adafruit-i2s-3w-class-d-amplifier-breakout-max98357a) | EUR 6-7 |
| 8 ohm speaker | [Tinytronics, Waveshare 8 ohm 5W](https://www.tinytronics.nl/en/audio/speakers/speakers/waveshare-speaker-set-8%cf%89-5w) | EUR 6.75 |
| USB 3 NVMe enclosure (RTL9210B or ASM2362) | [UGREEN](https://ai-eu.ugreen.com/products/ugreen-nas-10gbps-m2-nvme-ssd-enclosure) | about EUR 20-30 |
| 512GB M.2 2230 NVMe | [PriceRunner](https://www.pricerunner.dk/sp/2230-512gb.html) | from 568 kr |
| Later, for battery: Geekworm X1200 + 2 x 18650 | [Geekworm](https://geekworm.com/products/x1200) | about EUR 50-60 + cells |
| Fallback speaker path: Waveshare USB sound card | [Tinytronics](https://www.tinytronics.nl/en/audio/amplifiers/waveshare-usb-sound-card-with-audio-amplifier-2.6w) | EUR 8.50 |

The enclosure price is from the UGREEN listing range, not a Danish shop; check the chip
in the listing before buying.

## To check on the Pi once bought
- Touch and display on CAM/DISP with the camera on the other port; webview zoom for 720x1280.
- MAX98357A on Trixie (asound.conf), and PipeWire echo-cancel with the USB mic during speech.
- SSD boot, UAS stable under `docker pull`, `vcgencmd get_config usb_max_current_enable`.
- Real power with a USB-C meter: idle, LLM on the HAT, speech at full volume.
- HAT and SoC temperatures inside the closed print over 30 minutes of load.
