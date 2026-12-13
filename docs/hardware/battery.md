# Choosing the handheld battery

A decision aid, not a decision: nothing is bought, and the choice is the user's
([ADR 0018](../adr/0018-handheld-hardware.md), #279). Desk research only; prices and stock
as seen on 2026-12-13 (1 EUR is about 7.46 DKK). Background and the power budget:
[the hardware spike](../experiments/2026-12-13-handheld-hardware.md).

## Words used here
- **UPS** (uninterruptible power supply): a battery board that powers the Pi, charges while
  plugged in, and switches to battery without a reboot when the plug is pulled. It can
  tell the Pi "power lost" so it shuts down cleanly.
- **USB-C PD** (Power Delivery): the handshake in which a charger and a device agree on a
  voltage and current. Each offer is a **PDO** (power data object), e.g. "5V 3A" or "9V 3A".
- **5V 5A**: the offer the Pi 5 wants. The Pi 5 only asks for 5V offers and ignores higher
  voltages; 5V 5A is an *optional* offer that most chargers and power banks don't make
  ([USB PD on Raspberry Pi 5](https://pip-assets.raspberrypi.com/categories/685-app-notes-guides-whitepapers/documents/RP-009856-WP-1-USB%20Power%20delivery%20on%20Raspberry%20Pi%205.pdf)).
- **18650 / 21700**: standard round lithium-ion cells; the name is the size (18 mm wide,
  65 mm long; 21 mm by 70 mm). One cell is 3.6V nominal.
- **mAh, Wh**: capacity. Watt-hours (Wh) compare batteries fairly: cells x mAh x 3.6V /
  1000. Power banks print mAh at 3.6-3.7V, so the same formula works for them.
- **Pogo pins**: spring-loaded pins. The Pi 5 battery boards below press them against the
  underside of the Pi's GPIO pins, so the 40-pin header stays free for the AI HAT+ 2.
- **Fuel gauge**: a chip that tells the Pi the battery level over I2C (a two-wire bus on
  GPIO 2 and 3).
- **Brownout**: the voltage sags for a moment under load; a USB SSD may disconnect or the
  Pi may reset.

## The Pi 5 USB current limit, and what it means for the SSD
From Raspberry Pi's [USB PD white paper](https://pip-assets.raspberrypi.com/categories/685-app-notes-guides-whitepapers/documents/RP-009856-WP-1-USB%20Power%20delivery%20on%20Raspberry%20Pi%205.pdf):
- **With a 5V 5A supply** the Pi lets USB devices draw **1.6A in total**.
- **With anything else** (a 3A charger, a power bank without the 5V 5A offer, or power fed
  without PD) it limits **all USB devices together to 600mA**, **disables booting from USB**
  unless you press the power button, and shows a "power is limited" warning. Without PD at
  all it assumes a 5V 3A supply.
- Two settings override this: `PSU_MAX_CURRENT=5000` in the bootloader EEPROM (skip the
  handshake, assume 5A) or `usb_max_current_enable=1` in `config.txt` (allow 1.6A on USB).
  Either also re-enables USB boot. They are a promise, not power: if the source can't
  really deliver, the Pi browns out at the next peak.

**For Jarvis:** an NVMe SSD in a USB enclosure can draw about 4W, 0.8A at 5V
([Pi 5 NVMe and USB woes](https://rys.pw/books/wiki/page/raspberry-pi-5-nvme-and-usb-woes)),
and the USB mic needs a little too. That is over 600mA, so on a supply without 5V 5A the
SSD may disconnect under load (the white paper names SSDs among the devices that may fail),
and booting from it needs the power button or one of the overrides. The screen (GPIO
pins) and an I2S amp ([speaker](speaker.md)) are outside this limit; a USB speaker or HDMI
screen is not.

Load to plan for (estimates from the spike, nothing measured): **about 8W typical, about
25W peak** (Pi busy, the HAT running a model, SSD, screen, speaker at full volume).

## Comparison

| | Your 5V power bank | USB-C PD bank with a 5V 5A offer | PD bank + [Geekworm 5V 5A PD module](https://geekworm.com/products/rpi5-5v5a-pd) | [Geekworm X1200](https://geekworm.com/products/x1200) | [Geekworm X1201](https://geekworm.com/products/x1201) | [Geekworm X1202](https://geekworm.com/products/x1202) | [Geekworm X1203](https://geekworm.com/products/x1203) | [Geekworm X1206](https://geekworm.com/products/x1206) | [Waveshare UPS HAT (E)](https://www.waveshare.com/ups-hat-e.htm) | [PiSugar 3 Plus](https://docs.pisugar.com/docs/product-wiki/battery/pisugar3/pisugar-3-series) | [SunFounder PiPower 5](https://magazine.raspberrypi.com/articles/pipower-5) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Cells | built in | built in | built in (bank) | 2 x 18650 | 2 x 18650 | 4 x 18650 | none: your own pack on XH2.54 plugs | 4 x 21700 | 4 x 21700, in series | built in, 5000 mAh | built in, 2 x 18650 (7.4V 2000 mAh) |
| Energy | depends on the bank | depends | depends | about 24 Wh (3400 mAh cells) | about 24 Wh | about 49 Wh | your choice | about 65 Wh (4500 mAh cells) | about 65 Wh | about 18 Wh | about 15 Wh |
| Output to the Pi | usually 5V 3A at most | 5V 5A | 5V 5A | 5.1V 5A | 5.1V 5A | 5.1V 5A | 5.1V 5A | 5.1V 6A | 5V 6A | 5V 3A max | 5V 5A |
| Pi sees 5A? | no: USB 600mA | yes, by handshake | not stated; else set `usb_max_current_enable=1` | set `PSU_MAX_CURRENT=5000` | same | same | same | same | set `PSU_MAX_CURRENT=5000` ([wiki](https://www.waveshare.com/wiki/UPS_HAT_(E))) | no (3A cap) | fed through GPIO, so no handshake: set `PSU_MAX_CURRENT=5000` |
| Mounts | cable to the USB-C port | cable | cable, separate module with a fan | under the Pi, pogo pins | under the Pi, pogo pins | under the Pi, pogo pins | under the Pi, pogo pins | under the Pi, pogo pins | pogo pins | under the Pi, pogo pins | **on the 40-pin header** (pass-through) |
| Board size | - | - | not published | 85 x 56 mm | 106.6 x 85 mm, "ultra-thin" | 97.4 x 85 mm | 85 x 68 mm | 108 x 85 mm | 88 x 56 mm | 65 x 56 mm | 85 x 56 mm, 65 mm stack |
| Charges from | its own input | its own input | its own input | USB-C 5V, up to 3.2A charge current | USB-C 5V 5A | USB-C 5V 5A or 6-18V DC | USB-C 5V or 6-18V DC | USB-C 5V or 9-18V DC | USB-C PD, up to 40W (5-20V) | USB-C | USB-C PD 45W, 5-15V |
| Tells the Pi | nothing | nothing | nothing | power loss on GPIO 6, charge control on GPIO 16, fuel gauge at I2C 0x36 | same | same | same | same | fuel gauge over I2C (0x2D) | I2C (0x57/0x68), RTC | I2C |
| Price, stock | owned | see below | USD 16.50 (189 in stock) | USD 48 (293 in stock) | USD 48 (119) | USD 52 (191); about EUR 62 on [Amazon.de](https://www.amazon.de/Geekworm-X1202-4-Zellen-5-V-USV-Abschaltung-automatisches-Stromverlusterkennung-Schwarz/dp/B0CRZ4ZXQW) | USD 45 (107) | USD 55, out of stock | USD 32.99 at Waveshare; EUR 39.90 (about 298 kr) at [BerryBase](https://www.berrybase.de/en/waveshare-ups-hat-e-fuer-raspberry-pi-4x-akku-slots-bi-directional-charging-i2c-pogo-pins-5v-6a), out of stock | see the docs | GBP 35 / USD 35 |

Sources: the linked product pages (specs, prices, stock on Geekworm's own shop, before
shipping and VAT), the GPIO and I2C use of the X120x boards from the
[x120x driver](https://github.com/mor-lock/x120x-dkms) and
[x120x script](https://github.com/Matho/x120x-UPS-for-sbc) (the boards are also sold as
SupTronics), the Waveshare I2C address and 5A setting from its
[wiki](https://www.waveshare.com/wiki/UPS_HAT_(E)). Energy is cells x mAh x 3.6V; the cell
sizes assume [Samsung 35E](https://www.nkon.nl/en/samsung-inr18650-35e.html) 18650s and
[Molicel P45B](https://www.nkon.nl/en/molicel-inr21700-p45b-4500mah-45a.html) 21700s (a few
EUR per cell at NKON, an EU shop that ships to Denmark; stock varies). Cells are not
included with the Geekworm or Waveshare boards. Geekworm's
[wiki](https://wiki.geekworm.com/X1200) has drawings and mounting details per board.

**Power banks with a real 5V 5A offer are rare.** The Pi white paper calls it an optional
offer to check for; forum threads find few or none
([1](https://forums.raspberrypi.com/viewtopic.php?t=364311),
[2](https://forums.raspberrypi.com/viewtopic.php?t=361748)). A "45W" or "100W" label does
not mean 5V 5A; only a spec sheet that lists "5V 5A" on the USB-C port does. The PD module
route works around that: the bank delivers 12V, the module turns it into 5V 5A (Geekworm
doesn't say whether the Pi then sees a 5A offer; if not, `usb_max_current_enable=1` is
safe there because the module really can deliver 5A). Note the module has a fan and a
desk base, so it is a bench part more than a handheld one.

## Runtime, roughly
Energy x 0.85 (conversion losses, an assumption) / load. Nothing measured.

| Pack | at 8W (typical) | at 12W (busy) | at 25W (peak) |
|---|---|---|---|
| 2 x 18650, about 24 Wh (X1200, X1201) | about 2.5 h | about 1.7 h | under 1 h |
| 4 x 18650, about 49 Wh (X1202) | about 5 h | about 3.5 h | about 1.7 h |
| 4 x 21700, about 65 Wh (X1206, UPS HAT (E)) | about 7 h | about 4.5 h | about 2 h |
| PiSugar 3 Plus, about 18 Wh | about 2 h | about 1.3 h | can't (3A cap) |
| A 10000 mAh power bank, about 36 Wh | about 3.8 h | about 2.5 h | only with 5V 5A |

## Recommendation per use case
- **For now, with your existing 5V power bank:** fine for trying Jarvis away from the desk,
  with limits. Boot from the SD card, leave the SSD unplugged (or accept that it may drop
  out), and expect the "power is limited" warning. Don't force
  `usb_max_current_enable=1` on a 3A bank: that only moves the failure to the battery.
  `vcgencmd get_throttled` shows whether the Pi saw undervoltage. Tell us the bank's model
  and it can be checked for a 5V 5A offer.
- **Default handheld: Geekworm X1200.** Smallest board, two cells under the Pi on pogo
  pins, 5A out, clean shutdown on power loss, in stock. Its GPIO 6 and 16 and the I2C
  fuel gauge don't clash with the I2S amp (GPIO 18, 19, 21) or the screen (power pins 2
  and 6, which are physical pins, not GPIO 6). Costs depth: the cells (about 18 mm thick) plus
  the board sit under the Pi. One buyer reports that tight cells flex the board, so leave room around it.
- **Longer runtime: X1202** (4 x 18650, in stock) or **Waveshare UPS HAT (E)** (4 x 21700,
  charges from any USB-C PD charger at up to 40W, cheapest board, but out of stock in the
  EU today). Both roughly double the runtime and make the body wider.
- **Thin or odd-shaped body: X1203 with your own pack.** No cell holders, so the battery
  can sit beside the Pi or along the back of the screen. You choose and source a protected
  pack yourself, which is more work and more risk.
- **Not recommended:** PiSugar 3 Plus (5V 3A cap, so the 600mA USB limit stays), PiPower 5
  (sits on the 40-pin header, where the AI HAT+ 2 is), and a plain 3A power bank as the
  long-term answer.

## Trade-offs in short
| You gain | You give up |
|---|---|
| Power bank: owned, no build work | USB 600mA (SSD risk), no shutdown signal, a cable outside |
| UPS board under the Pi: 5A, clean shutdown, battery level | depth, cells to buy and fit, `PSU_MAX_CURRENT` setting |
| 2 cells: smaller | about 2.5 h typical |
| 4 cells: runtime | width and weight |
| Own pack (X1203): shape freedom | sourcing and safety are on you |

## Safety in a printed enclosure
Keep the cells away from the HAT heatsink's exhaust, print the battery bay in PETG or ASA,
not PLA, don't squeeze the cells, and use cells from a known shop. Charge it attended the
first few times.

## Check before buying and on the Pi
- The board's drawing against the enclosure sketch: total stack height with the cells.
- On the Pi once bought: real power with a USB-C meter (idle, a model on the HAT, speech at
  full volume), `vcgencmd get_throttled` under that load, the SSD staying connected, and
  the power-loss shutdown.
