# Choosing the handheld speaker

A decision aid, not a decision: nothing is bought, and the choice is the user's
([ADR 0018](../adr/0018-handheld-hardware.md), #279). Desk research only; prices and stock
as seen on 2026-12-13 (1 EUR is about 7.46 DKK). Background:
[the hardware spike](../experiments/2026-12-13-handheld-hardware.md).

## Words used here
- **Amp** (amplifier): makes the weak audio signal strong enough to move a speaker.
  **Class-D** amps are small and efficient, the usual choice for battery devices.
- **DAC** (digital-to-analog converter): turns the Pi's digital audio into a signal an amp
  can use. The Pi 5 has **no 3.5 mm audio jack**, so every option needs a DAC somewhere
  ([Raspberry Pi 5 product page](https://www.raspberrypi.com/products/raspberry-pi-5/)).
- **I2S** (Inter-IC Sound): a three-wire digital audio link on GPIO pins 18, 19 and 21. A
  small board with a DAC and amp on it connects there; no USB used.
- **Driver**: the speaker itself (cone and magnet), bought separately from the amp.
- **AEC** (acoustic echo cancellation): removes Jarvis's own voice from the mic signal, so
  you can interrupt it while it speaks (**barge-in**). It can run in hardware (inside a
  speakerphone) or in software on the Pi.

## What fixes the choice
- **Nothing stacks on the AI HAT+ 2.** Its heatsink covers the top, so an audio HAT is out.
  The HAT only uses the power and ID pins; the other GPIO pins, including the I2S pins,
  pass through its stacking header and can be wired to
  ([AI HAT+ docs](https://www.raspberrypi.com/documentation/accessories/ai-hat-plus.html)).
- **USB power is tight.** Without a 5V 5A supply all USB devices share 600mA, with one 1.6A
  ([USB PD on Raspberry Pi 5](https://pip-assets.raspberrypi.com/categories/685-app-notes-guides-whitepapers/documents/RP-009856-WP-1-USB%20Power%20delivery%20on%20Raspberry%20Pi%205.pdf)).
  A USB speaker shares that with the SSD and the mic; an I2S amp runs off the GPIO 5V pins.
- **Barge-in needs echo cancellation.** The mic is a separate USB device, so only a
  speakerphone does AEC in hardware; with anything else it is software
  ([PipeWire echo-cancel](https://darix.pages.freedesktop.org/pipewire/page_module_echo_cancel.html),
  WebRTC AEC) on the Pi.

## Comparison: amp or audio device

| | [Adafruit MAX98357A](https://www.adafruit.com/product/3006) | [Pimoroni Audio Amp SHIM](https://shop.pimoroni.com/products/audio-amp-shim-3w-mono-amp) | [Waveshare USB sound card](https://www.tinytronics.nl/en/audio/amplifiers/waveshare-usb-sound-card-with-audio-amplifier-2.6w) | [Anker PowerConf S330](https://www.amazon.de/Anker-Lautsprecher-Konferenzlautsprecher-Raumabdeckung-A3308011/dp/B09FJ7LWX4) |
|---|---|---|---|---|
| What | I2S DAC + class-D mono amp on a small board | the same chip (MAX98357A) on a strip that clips onto the GPIO pins | USB DAC + 2 class-D amps, built-in mic | USB speakerphone: 44 mm driver, 4 mics, AEC in hardware |
| Power out | 3.2W into 4 ohm, 1.8W into 8 ohm (5V) | 3W mono | 2.6W per channel into 4 ohm | built in |
| Connects | 5 wires to the HAT's pass-through header (GPIO 18, 19, 21, 5V, GND), `dtoverlay=max98357a` | push-fit on the 40 pins, same GPIO 18, 19, 21 | USB-A plug | USB |
| Uses USB budget | no | no | yes | yes |
| Size | 19.4 x 17.8 x 3 mm | 63.3 x 15.2 x 5.4 mm | 53 x 24 x 14 mm | desk puck, about 127 x 135 x 49 mm (per the earlier spike) |
| Barge-in | software AEC; the speaker and USB mic run on separate clocks | same as Adafruit | software AEC; one clock if you use its own mic | hardware AEC, best out of the box |
| Setup | an `/etc/asound.conf` was needed on Trixie ([forum](https://forums.raspberrypi.com/viewtopic.php?t=395006)) | same chip, expect the same | driver-free | driver-free |
| Price, stock | EUR 5.90 (about 44 kr) [BerryBase](https://www.berrybase.de/en/adafruit-i2s-3w-class-d-amplifier-breakout-max98357a), out of stock; EUR 7.14 [Semageek](https://boutique.semageek.com/en/810-amplifier-i2s-3w-class-d-max98357a-3008151745020.html); USD 5.95 at Adafruit, in stock | pre-order at Pimoroni | EUR 8.50 (about 63 kr) Tinytronics, in stock | about 800 SEK on Amazon (per the earlier spike) |

The S330 figures (size, price) come from the earlier spike's Amazon listing and were not
rechecked today. The Amp SHIM is meant to sit directly on a bare 40-pin header; on top of
the HAT's pass-through header it would sit beside the heatsink, so check that clearance
before choosing it. Rejected: any audio HAT (it would sit on the heatsink).

## Comparison: the speaker (driver)

| | [Waveshare 8 ohm 5W speaker set](https://www.tinytronics.nl/en/audio/speakers/speakers/waveshare-speaker-set-8%cf%89-5w) | [Visaton K 50 WP](https://www.nonsolospeakers.com/fullrange-1-to-8-5cm-20cm/17628-visaton-k-50-wp-8-micro-full-range-speaker.html) | [ALMOCN 2" 4 ohm 3W](https://www.amazon.com/ALMOCN-Speaker-Stereo-Loudspeaker-Arduino/dp/B09ZL4YCZ8) |
|---|---|---|---|
| Impedance, power | 8 ohm, 5W rated | 8 ohm | **4 ohm**, 3W rated |
| Size | 99 x 44.5 x 21 mm (listing), 2 speakers in the set | 50 mm round | 53 mm round, 22 mm deep, 4 in the pack |
| Notes | made for Waveshare displays; listing says volume is "not very high" with some of them | IP65 (splash-proof) | full range, metal frame, flush mount; connector not listed (expect solder tabs); suggested by the user |
| Price, stock | EUR 6.75 (about 50 kr), Tinytronics, 50+ in stock | see the link | Amazon (EU sites), 4-pack; see the link |

**Loudness, roughly:** a 2-3W class-D amp into a typical small 8 ohm driver gives speech
that fills a room, not music. A closed back chamber in the print (the volume of air behind
the cone) does more for loudness and bass than more watts. This is an estimate from the
amp ratings; measure it once built.

**Pairing a 4 ohm driver** (such as the ALMOCN): an amp's output depends on the speaker's
impedance. The MAX98357A gives 3.2W into 4 ohm (1.8W into 8 ohm), so it drives a 3W, 4 ohm
driver close to its rating and louder than the 8 ohm options; cap the software volume at
about 85 to 90% so it never exceeds the driver's 3W. The Amp SHIM (same chip) behaves the
same, and the Waveshare USB card gives 2.6W per channel into 4 ohm (stereo, two drivers).
At full volume a 4 ohm driver can draw up to about 0.8A from the 5V pins: fine on a 5V 5A
supply, another reason for one ([battery](battery.md)). Sources: the amp specs above and
[the ALMOCN listing](https://www.amazon.es/-/en/ALMOCN-Stereo-Speakers-Arduino-Speaker/dp/B09ZL4YCZ8).

## Recommendation per use case
- **Default handheld: MAX98357A + one driver** (8 ohm, or the 4 ohm ALMOCN for more volume). No USB budget used, nothing stacked
  on the heatsink, tiny, cheap. Costs a few soldered wires and an ALSA config on Trixie.
- **Zero setup, or if I2S is painful: Waveshare USB sound card.** Plug in and it works,
  but it spends USB current the SSD needs, which matters on battery (see
  [battery](battery.md)).
- **Best barge-in, desk use: Anker PowerConf S330.** Hardware AEC and four mics, but it is
  a desk puck, not a handheld part. The option for a desk dock, or if software AEC on the
  Pi falls short.

## Trade-offs in short
| You gain | You give up |
|---|---|
| I2S amp: no USB, tiny, GPIO power | soldering, a config file, software AEC with two clocks |
| USB sound card: driver-free | USB current, a bigger part |
| Speakerphone: hardware AEC, good mics | size; not a handheld part |
| Bigger driver and closed chamber: louder speech | room in the enclosure |

## Check before buying and on the Pi
- Where the speaker chamber goes in the print, as far from the mic as possible, both
  soft-mounted.
- On the Pi once bought: the MAX98357A plays on Trixie, and PipeWire echo-cancel removes the
  speaker from the USB mic during speech (barge-in).
