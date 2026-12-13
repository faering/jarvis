# Choosing the handheld screen

A decision aid, not a decision: nothing is bought, and the choice is the user's
([ADR 0018](../adr/0018-handheld-hardware.md), #279). Desk research only; prices and stock
as seen on 2026-12-13 (1 EUR is about 7.46 DKK). Background and the power budget:
[the hardware spike](../experiments/2026-12-13-handheld-hardware.md).

## Words used here
- **DSI** (Display Serial Interface): the ribbon-cable display port on the Pi. The Pi 5 has
  two **MIPI** ports (MIPI is the standard behind DSI and the camera's CSI), each usable for
  a camera *or* a display.
- **HDMI**: the usual monitor cable; on the Pi 5 it is a micro-HDMI socket.
- **IPS / AMOLED**: two panel types. IPS is an LCD with wide viewing angles; AMOLED lights
  each pixel itself (deep black, but static images can burn in).
- **Optical bonding**: the glass is glued to the panel with no air gap, so less glare.
- **ppi**: pixels per inch, how sharp the screen looks.

## What fixes the choice
- **One MIPI port is taken by the camera later.** A DSI screen uses the other, so there is
  no room for a second camera. An HDMI screen leaves both MIPI ports free
  ([Raspberry Pi 5 launch post](https://www.raspberrypi.com/news/introducing-raspberry-pi-5/)).
- **Nothing stacks on the AI HAT+ 2.** Its heatsink covers the top, so a screen that plugs
  onto the 40-pin header as a HAT is out; a screen on a cable is fine.
- **USB power is tight.** Without a 5V 5A supply the Pi gives all USB devices together
  only 600mA, with one 1.6A
  ([USB PD on Raspberry Pi 5](https://pip-assets.raspberrypi.com/categories/685-app-notes-guides-whitepapers/documents/RP-009856-WP-1-USB%20Power%20delivery%20on%20Raspberry%20Pi%205.pdf)).
  A screen powered from USB competes with the SSD and the mic; one powered from the GPIO
  5V pins does not. See [battery](battery.md).
- **The UI** is designed at 800x480 (`frontend/src-tauri/tauri.conf.json`) and the
  presence screens handle portrait and landscape (ADR 0010). A 720x1280 panel needs a
  webview zoom of about 1.6 to look the same (an app change, later).
- **The enclosure is printed by the user**, so outline, depth, mounting holes and where the
  cable leaves matter as much as the picture.

## Comparison

| | [Pi Touch Display 2, 5"](https://www.raspberrypi.com/documentation/accessories/touch-display-2.html) | [Waveshare 5" DSI (D)](https://www.waveshare.com/5inch-dsi-lcd-d.htm) | [Waveshare 5" DSI](https://www.waveshare.com/5inch-dsi-lcd.htm) | [Waveshare 4.3" DSI](https://www.waveshare.com/4.3inch-dsi-lcd.htm) | [Waveshare 4" DSI](https://www.waveshare.com/4inch-dsi-lcd.htm) | [Waveshare 5" HDMI AMOLED](https://www.waveshare.com/5inch-hdmi-amoled.htm) | [Waveshare 5.5" HDMI AMOLED](https://www.waveshare.com/5.5inch-hdmi-amoled.htm) | [Waveshare 5" HDMI (H)](https://www.waveshare.com/5inch-hdmi-lcd-h.htm) |
|---|---|---|---|---|---|---|---|---|
| Resolution | 720x1280 (about 290 ppi) | 720x1280 | 800x480 | 800x480 | 480x800 | 960x544 | 1080x1920 | 800x480 |
| Panel | LCD, anti-glare | IPS, optical bonding | TFT LCD | IPS | IPS, optical bonding | AMOLED, optical bonding | AMOLED | TFT LCD |
| Viewing angle | 85 degrees (listing) | 178 degrees | not published | 160 degrees | 170 degrees | 170 degrees | 170 degrees | not published |
| Touch | 5-point, over DSI | 5-point, over DSI | 5-point, over DSI | 5-point, over DSI | 5-point, over DSI | 5-point, over USB | 5-point, over USB | 5-point, over USB |
| Link | DSI | DSI | DSI | DSI | DSI | micro-HDMI + USB | micro-HDMI + USB | micro-HDMI + USB |
| Power from | GPIO pins 2 and 6 | Pi 5V (pogo pin) | the DSI cable, about 1.2W | not published | not published | USB (shares the USB budget) | USB | USB |
| Outline | 91.5 x 143.5 mm, 16 mm deep | about 91.5 x 143.4 mm, 8 mm (retail listing) | in the 2D drawing on the wiki | in the 2D drawing | in the 2D drawing | 225 g, drawing on the wiki | 239 g | 274 g |
| Pi 5 cable | included | 12 cm cable included | separate (Pi5-Display-Cable) | included per Waveshare; raspberrypi.dk says separate | included | HDMI cable included | HDMI cable included | HDMI cable included |
| Driver | `dtoverlay=vc4-kms-dsi-ili9881-5inch` | `dtoverlay=vc4-kms-dsi-waveshare-panel,5_0_inch` | `dtoverlay=vc4-kms-dsi-7inch` | none | driver install | none | none | none |
| Price, stock | EUR 43.50 (about 325 kr) [BerryBase](https://www.berrybase.at/en/raspberry-pi-touch-display-2-5-portrait), 100+ in stock; EUR 53.37 (about 398 kr) [raspberrypi.dk](https://raspberrypi.dk/en/product/officiel-raspberry-pi-5-touch-display-2/), in stock | USD 55.99 at Waveshare, about EUR 80 at [OpenELAB](https://openelab.io/products/waveshare-5inch-dsi-capacitive-5) (not rechecked today) | EUR 46.90 (about 350 kr) [Welectron](https://www.welectron.com/Waveshare-18396-5inch-DSI-LCD_1), about 3 months delivery | EUR 42.67 (about 318 kr) [raspberrypi.dk](https://raspberrypi.dk/en/product/43-dsi-lcd-display/), 9 left | USD 49.99 at Waveshare | USD 82.99 at Waveshare | USD 121.99 at Waveshare | USD 52.99 at Waveshare |

Sources for each column are the linked product pages and their wikis:
[Touch Display 2 docs](https://www.raspberrypi.com/documentation/accessories/touch-display-2.html),
[5" DSI (D) wiki](https://www.waveshare.com/wiki/5inch_DSI_LCD_(D)),
[5" DSI wiki](https://www.waveshare.com/wiki/5inch_DSI_LCD) (1.2W, cable, overlay),
[5" HDMI AMOLED wiki](https://www.waveshare.com/wiki/5inch_HDMI_AMOLED) (USB power).
USD prices are Waveshare's own shop, before shipping and import VAT. Waveshare publishes
outlines as 2D/3D drawings (DWG, PDF, STP) on each wiki page; use those for the print.

Rejected outright: the [HyperPixel 4.0](https://pinout.xyz/pinout/hyperpixel4) (it uses
the whole 40-pin header, including the I2S pins the speaker needs) and the 7" Touch
Display 2 (too big for a handheld, which is why #279 exists).

## Recommendation per use case
- **Default handheld, least risk: Pi Touch Display 2, 5".** Official, in stock in Denmark,
  Pi 5 cable and screws in the box, powered from the GPIO 5V pins (outside the USB limit),
  no driver to install, and a published outline for the print. Weak spot: the narrow
  viewing angle, which shows when the device lies on a desk.
- **If it lies flat on the desk a lot, or you want a thinner front: Waveshare 5" DSI (D).**
  Same resolution, 178 degree viewing angle, bonded glass, about half the depth. Costs
  more in the EU and is less common in Danish shops.
- **Cheapest, and the UI fits 1:1: Waveshare 4.3" or 5" DSI (800x480).** No zoom setting
  needed, but text looks coarse next to 720x1280 at the same size, and the 5" model has a
  long delivery time.
- **If a second camera is ever wanted: an HDMI screen** (5" AMOLED, or the 5" HDMI (H) on a
  budget). Both MIPI ports stay free, but touch (and for the AMOLED, power) runs over USB,
  eating the budget the SSD needs, and the micro-HDMI cable is bulky inside a handheld.
  AMOLED can burn in; the presence screens already drift and dim against that.
- **Smallest body: Waveshare 4" DSI (480x800).** Smaller than every 5" option, but the UI
  gets cramped and it needs a driver.

## Trade-offs in short
| You gain | You give up |
|---|---|
| DSI: no USB budget, thin flat cable | the second MIPI port (one camera only) |
| HDMI: both MIPI ports free | USB budget, bulky cable, more power |
| 720x1280: sharp text | a zoom setting in the app, slightly more GPU work |
| 800x480: matches the design 1:1 | sharpness |
| AMOLED: contrast, viewing angle | burn-in risk, price |
| Official panel: docs, stock, support | viewing angle |

## Check before buying
- The outline drawing against the enclosure sketch: where the ribbon cable leaves and
  whether it reaches the Pi's DISP port without a sharp fold.
- Which MIPI port the camera will use, so screen and camera ribbons don't cross.
- On the Pi once bought: touch works with the camera on the other port, and the webview
  zoom for 720x1280.
