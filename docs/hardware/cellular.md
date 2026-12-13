# Choosing the cellular uplink

A decision aid, not a decision: nothing is bought, and the choice is the user's
([ADR 0018](../adr/0018-handheld-hardware.md), #213). Desk research only; prices and stock
as seen on 2026-12-13 (1 EUR is about 7.46 DKK). The modem goes inside the printed
handheld, on its own Danish SIM, as the primary uplink or a fallback for the unreliable
Wi-Fi (#232). Power budget: [battery](battery.md).

## Words used here
- **LTE** (4G) **Cat 1 / Cat 4 / Cat 6**: the LTE category, the speed class. Cat 1 is about
  10 Mbps down, Cat 4 about 150 down and 50 up, Cat 6 about 300 down (it combines two
  carriers). Cat 4 is far more than Jarvis needs.
- **5G NR** (New Radio): the 5G radio. **NSA** (non-standalone) 5G leans on a 4G link for
  control; **SA** (standalone) runs on a 5G core alone. Most 5G in Denmark is still NSA
  ([ForbrugerAgenten](https://forbrugeragenten.dk/mobil/5g-daekning-danmark/)).
- **Band**: a frequency range with a number: **B20** is LTE at 800 MHz, **n78** is 5G at
  3.5 GHz. A modem only works on the bands it lists. Low bands (700, 800, 900 MHz) reach
  further and go through walls; high bands carry more data.
- **Stick, HAT, M.2 module**: a USB stick is a complete modem with a USB plug. A HAT is a
  board for the Pi's 40-pin header. An **M.2 B-key** module is a bare modem card (like a
  laptop's) that needs a carrier board; a **USB adapter** for it gives it a SIM slot, power
  and a USB port.
- **USB 3**: the Pi 5's two blue ports (5 Gbps). 5G modems need it for full speed; LTE
  modems are USB 2.
- **QMI / MBIM**: the two common ways a Linux host talks to a modem (Qualcomm's QMI, the
  USB standard MBIM). **ModemManager** is the Linux service that speaks them and hands
  the link to **NetworkManager**, which Pi OS uses for all networking. Debian Trixie ships
  ModemManager 1.24 ([package](https://packages.debian.org/trixie/modemmanager)), with
  plugins for Quectel, SIMCom ("simtech"), Huawei and ZTE
  ([source](https://gitlab.freedesktop.org/mobile-broadband/ModemManager/-/tree/main/src/plugins)).
- **Network-adapter mode** (RNDIS, ECM, "HiLink"): some sticks hide the modem and act as a
  tiny router on USB. Linux just sees a wired network adapter; no ModemManager, but also no
  signal or SIM details, and a second NAT.
- **eSIM**: a SIM downloaded as a profile onto a chip (an **eUICC**) instead of a plastic
  card. **IoT plan**: a SIM sold for machines, priced for small data over many years.
- **CGNAT** (carrier-grade NAT): the operator shares one public address among many users,
  so nothing can connect *in* to the Pi. Normal on mobile.
- **IPEX / U.FL, SMA**: small snap-on antenna sockets on a board (IPEX) and the larger
  screw-on kind (SMA). **FPC / flex antenna**: a flat sticker antenna on a short cable.

## What fixes the choice
- **No PCIe and no HAT on top.** The AI HAT+ 2 takes the Pi 5's only PCIe connector and
  sits on the 40-pin header with its heatsink on top, so anything that stacks on the header
  or wants PCIe is out. The modem connects over **USB** and sits beside the Pi.
- **USB power is the real limit.** Without a 5V 5A supply all USB devices share 600mA,
  with one 1.6A ([USB PD on Raspberry Pi 5](https://pip-assets.raspberrypi.com/categories/685-app-notes-guides-whitepapers/documents/RP-009856-WP-1-USB%20Power%20delivery%20on%20Raspberry%20Pi%205.pdf)).
  The SSD alone can use 0.8A ([battery](battery.md)). See *Power* below.
- **Inside a printed body**: the board must screw down, the antennas go on the inside of
  the shell, and the heat must not add to the HAT's.
- **Danish bands** (below): a modem needs LTE B1, B3, B7 and at least one low band (B8,
  B20 or B28) to work on all three networks indoors.

## Danish networks and bands
Denmark has three radio networks; every brand (YouSee, Telmore, Oister, CBB and so on)
rides one of them.

| Network (brands) | LTE bands | 5G |
|---|---|---|
| **TDC NET** (TDC, YouSee, Telmore) | B1, B3, B7, B20, B28, B32 | 700 MHz (n28) and 3.5 GHz (n78, 130 MHz); first 5G SA network in Denmark (2023) |
| **TT-Netværket** (Telenor, Norlys, formerly Telia since May 2025) | B1, B3, B7, B8, B20, B28, B32 | n78 (140 MHz), n1 shared with 4G (DSS) |
| **3 / Hi3G** (3, Oister) | B1, B3, B7, B8, B28 (no B20) | n1 shared with 4G (DSS), n78 (120 MHz) |

Sources: LTE bands from [Wikipedia's list of LTE networks](https://en.wikipedia.org/wiki/List_of_LTE_networks_in_Europe);
3's 700, 900 and 2100 MHz plans from [MereMobil](https://meremobil.dk/2021/01/stor-opgradering-mobilnetvaerket-hos-3/);
3.5 GHz holdings from the [Danish Energy Agency](https://ens.dk/presse/danskerne-faar-bedre-daekning-og-hurtigere-adgang-til-5g);
SA from [Elektronik og Data](https://elek-data.dk/artikel/wireless-tele-data/ericsson-og-tdc-net-lancerer-frste-5g-standalone-sa-netvrk-i-danmark);
Norlys from [ForbrugerAgenten](https://forbrugeragenten.dk/mobil/5g-daekning-danmark/).
B32 only adds download capacity, so a modem without it still works. Check coverage at an
address on [tjekditnet.dk](https://tjekditnet.dk).

## Comparison: LTE (4G)

| | [ZTE MF833U1](https://www.mediawinkel.eu/en/zte-mf833u1-4g-dongle.html) | [Huawei E3372h-320](https://media.s-bol.com/qQ9Jpl85wRvr/original.pdf) | [Waveshare SIM7600G-H 4G HAT (B)](https://www.waveshare.com/sim7600g-h-4g-hat-b.htm) | Quectel [EM05-G](https://techship.com/product/quectel-em-05-g-lte-cat-4-m-2/?variant=001) on a [USB to M.2 adapter](https://www.waveshare.com/usb-to-m.2-b-key.htm) | [Waveshare SIM7600G-H 4G Dongle](https://www.waveshare.com/sim7600g-h-4g-dongle.htm) | [Waveshare SIM7600 4G HAT](https://raspberrypi.dk/en/product/4g-hat-for-raspberry-pi-sim7600-gh-4g-3g-2g/) | [Sixfab 4G/LTE kit](https://shop.sixfab.com/products/raspberry-pi-4g-lte-modem-kit) |
|---|---|---|---|---|---|---|---|
| Kind | USB stick | USB stick | small board, micro-USB cable | M.2 card + USB carrier in a heatsink case | USB stick in a case | HAT, stacks on the header | HAT (Quectel EG25-G), stacks on the header |
| LTE | Cat 4 | Cat 4 | Cat 4 | Cat 4 | Cat 4 | Cat 4 | Cat 4 |
| Danish bands | all (B1, B3, B7, B8, B20, B28) | all (same) | all (global: B1-B8, B20, B28 and more) | all (B20 and B28 listed) | all (global) | all (SIM7600G-H); the E-H variant lacks B28 | all (global) |
| Linux on Pi OS | network-adapter mode, no driver | network-adapter mode (HiLink); the newer E3372-325 needs extra setup | modem mode, ModemManager (simtech); also RNDIS/NDIS | modem mode, ModemManager (quectel) | as the HAT (B) | as the HAT (B) | modem mode, ModemManager (quectel) |
| Power | not published | under 3.5W max | 50-300mA at 5V when connected, 150mA average (sending peaks not published) | Cat 4 class: about 0.7-0.8A at 3.8V sending at full power, about 20mA idle (EG25-G figures) | as the HAT (B) | as the HAT (B) | as EG25-G |
| Size | 88 x 28 x 11.5 mm | 88 x 28 x 11.5 mm, under 35 g | 65 x 32 mm board | module 30 x 42 mm; case size not published | 89.2 x 45.3 x 14.6 mm | 65.2 x 56.2 mm | HAT size |
| Antennas | 2 internal, fixed | internal, 2 external sockets | 3 IPEX (main, aux, GNSS); flex antennas fit | IPEX on the card, 4 SMA on the case | 1 external main + built-in flex aux | MAIN, AUX and GNSS sockets | SMA |
| Heat | not published | rated to +40 C | open board | aluminium heatsink case | in a case | open board | open board |
| eSIM | no | no | no | no | no | no | no |
| Price, stock | EUR 39.50 (about 295 kr) at Mediawinkel (NL), ships in 24 h | 386.54 kr ([helgec.dk](https://helgec.dk/huawei-e3372h320-cellulaer-netvaerksmodem/)), stock not shown | EUR 89.50 (about 668 kr) at [raspberrypi.dk](https://raspberrypi.dk/en/product/sim7600g-h-4g-hat-b-for-raspberry-pi/), 6 in stock; USD 111.99 at Waveshare | EM05-G about USD 75 (Techship) or EUR 76.66 ex VAT ([Top Electronics](https://www.top-electronics.com/en/lte-advanced-category-4-m2-module-g)); adapter USD 21.99 | USD 101.99 at Waveshare | EUR 89.50 at raspberrypi.dk, in stock | USD 140 at Sixfab |

## Comparison: 5G

| | Quectel RM520N-GL on the [Waveshare USB to M.2 adapter](https://www.waveshare.com/usb-to-m.2-b-key.htm) | [Waveshare USB 3.2 Gen1 5G Dongle](https://www.waveshare.com/usb-3.2-gen1-5g-dongle.htm?sku=30237) (RM520N-GL) | [Sixfab 5G Development Kit v2](https://shop.sixfab.com/products/raspberry-pi-5g-development-kit-5g-hat) | [Waveshare RM520N-GL 5G HAT](https://www.waveshare.com/rm520n-gl-5g-hat-with-case.htm), [SIM8262E-M2 5G HAT](https://openelab.io/products/waveshare-sim8262e-m2-5g-hat-for-raspberry-pi) | [Waveshare RM520N-GL 5G HAT+](https://www.waveshare.com/rm520n-gl-5g-hat-plus.htm) |
|---|---|---|---|---|---|
| Kind | M.2 card in a heatsink case, USB 3.1 | M.2 card on a carrier in an aluminium case, USB 3.2 | HAT + case + USB 3 bridge, also usable as a stand-alone USB modem | HAT, stacks on the header (USB 3 by cable) | HAT on the **PCIe** connector |
| 5G | NSA and SA | NSA and SA | NSA and SA (RM520N-GL) | RM520N-GL: NSA and SA; SIM8262E-M2: sold as NSA | NSA and SA |
| Danish bands | all (n1, n3, n7, n8, n20, n28, n78 and more; LTE incl. B20, B28, B32) | all (same module) | all | RM520N-GL: all; SIM8262E-M2: not checked | all |
| Linux on Pi OS | ModemManager (quectel); ECM, RNDIS, QMI, MBIM selectable by AT command | as left | as left | as left | PCIe driver |
| Power | about 6.7W peak; idle 51mA (USB 2) or 70mA (USB 3) at 3.7V | 5V 2A over USB-C, or 5-12V DC | own 5V 3A supply included | own 5V 3A supply needed (Waveshare) | - |
| Size | module 30 x 52 x 2.3 mm; case not published | case not published | HAT plus case | HAT plus case | HAT |
| Antennas | 4 SMA | 4 SMA | 4 | 4 | 4 |
| Heat | 6.2W to get rid of at peak; aluminium case is the heatsink | aluminium case | not published | fan on the RM520N-GL kit | heatsink |
| eSIM | no | a place for an eSIM chip (QFN-8) next to the SIM slot | no | no | no |
| Price, stock | adapter USD 21.99; RM520N-GL EUR 169.56 ex VAT (Lenovo-branded, in stock) at [Proshop.de](https://www.proshop.de/Modems-Mobile-WiFi/Lenovo-Quectel-RM520N-GL-5G-M2/3279841), USD 250 at [Sixfab](https://shop.sixfab.com/products/quectel-rm520n-gl-5g-module) | USD 300.99 with the module at Waveshare | USD 195 without a module | USD 307.99; SIM8262E-M2 EUR 325.45 (OpenELAB) | USD 263.99-364.99 |

Sources: the linked product pages; RM520N-GL bands, modes and the HAT's separate supply
from the [Waveshare wiki](https://www.waveshare.com/wiki/RM520N-GL_5G_HAT); idle current
from [Quectel's specification](https://www.t-mobile.com/content/dam/tfb/pdf/tfb-iot/Quectel_RM520N-GL_5G_Specification_V1.0.pdf);
peak and heat from Quectel's
[RM520N thermal design guide](https://www.scribd.com/document/734454662/Quectel-RM520N-Series-Thermal-Design-Guide-V1-0);
Cat 4 current from the [EG25-G hardware design](https://quectel.com/content/uploads/2024/04/Quectel_EG25-G_Hardware_Design_V1.5.pdf);
the SIM7600G-H HAT (B) current from its [wiki](https://www.waveshare.com/wiki/SIM7600G-H_4G_HAT_(B));
the E3372h-320 power and temperature from Huawei's
[product description](https://media.s-bol.com/qQ9Jpl85wRvr/original.pdf); the E3372-325
setup from [ProxySmart](https://blog.proxysmart.org/posts/huawei_e3372h-325_brovi_with_linux/)
and [modemmanager-e3372](https://github.com/trackIT-Systems/modemmanager-e3372); ZTE's
network-adapter modes from the
[kernel's cdc_ether notes](https://lore.kernel.org/lkml/1468844691-8222-1-git-send-email-kristian.evensen@gmail.com/);
the Sixfab 5G kit from [Sixfab](https://sixfab.com/product/raspberry-pi-5g-development-kit-5g-hat/).
USD prices are the maker's own shop, before shipping and import VAT. Small no-name 5G
USB sticks with the same RM520N-GL exist, but only on Alibaba-type marketplaces
([example](https://www.alibaba.com/product-detail/5G-USB-Dongle-AT-command-5G_1601269903129.html)),
not in EU shops.

## Power and the Pi's USB budget
Rough figures at 5V (module power divided by about 0.9 for the converter, an assumption):

| Load | at 5V |
|---|---|
| LTE Cat 4 modem sending at full power | about 0.6-0.7A (E3372h-320: under 3.5W, 0.7A) |
| LTE modem connected, light traffic | about 0.15A (SIM7600G-H HAT (B)) |
| 5G RM520N-GL at peak | about 1.5A (6.7W) |
| NVMe SSD on USB 3 | up to about 0.8A ([battery](battery.md)) |

- **On the 600mA limit** (a supply without 5V 5A) even an LTE modem alone can hit it while
  sending, and it can't share with the SSD. Cellular needs the **5V 5A** path from the
  battery doc (a UPS board with `PSU_MAX_CURRENT=5000`).
- **On the 1.6A limit** LTE plus SSD plus mic fit, with little margin at the worst moment.
- **5G does not fit** next to the SSD on the Pi's USB. Feed its 5V from the battery board
  directly: the Waveshare USB to M.2 adapter comes with a USB cable that has an extra power
  plug for exactly this, and the 5G Dongle takes 5-12V DC.

## Antennas and heat in a printed enclosure
- **How many**: LTE uses 2 (main and aux; main alone works, with weaker reception), 5G
  uses 4. A GNSS antenna is optional.
- **Flex antennas** fit any board with IPEX sockets. Example: Taoglas FXUB63, 96 x 21 x
  0.2 mm, 600-6000 MHz (LTE and 5G), peel and stick, 15 cm cable, a few EUR
  ([AntennaWorld24](https://www.antennaworld24.de/products/taoglas-fxub63-07-0150c-5g-4g-wifi-ism-flex-antenna-adhesive-mhf-i-ufl-15cm),
  [Taoglas](https://www.taoglas.com/product/fxub63-ultra-wide-band-flex-antenna/)).
- **Placement**: stick them on the inside of the plastic shell, at least 4 mm and ideally
  20 mm from metal and circuit boards (the HAT heatsink, the battery cells, the screen's
  metal back), with the cable led away from the antenna
  ([Taoglas application note](https://www.taoglas.com/assets/application-notes/APN-11-8-004.C.pdf)).
  Put the two (or four) far apart, for example on opposite side walls. Keep conductive
  filament (carbon-filled) away from them.
- **External SMA antennas** are bigger and stick out; the sticks' fixed internal antennas
  can't be moved away from the Pi at all.
- **Heat**: an LTE modem gives off about 3W only while sending. The 5G module gives off up
  to 6.2W and needs its aluminium case and an air path of its own, not the HAT's exhaust.
  The Huawei stick is rated to +40 C only, which a warm handheld can reach.

## eSIM
None of the practical modems downloads an eSIM by itself. Three ways:
- **Ask for a physical SIM** with the data plan (simplest).
- **A removable eSIM card** such as [9eSIM](https://www.9esim.com/en/shop/9esim-v3)
  (USD 24): load the operator's eSIM profile from a phone app, then put the card in the
  modem like a normal SIM. Check that the operator allows it.
- **A modem with an eSIM chip** (the Waveshare 5G Dongle's chip place) plus
  [lpac](https://github.com/estkme-group/lpac), an open-source tool that downloads profiles
  over QMI or MBIM. Most work, least tested.

## The plan
**Data Jarvis would use** (estimates, nothing measured):

| Traffic | per month |
|---|---|
| Telemetry and logs to the future observatory (a few MB a day) | about 0.1 GB |
| Tailscale and agent heartbeats | well under 0.1 GB |
| Agent and app deploys (only changed image layers download) | about 0.1-0.5 GB each |
| A model pull (the dev stack's models are about 1.2 GB together, [development](../development.md)) | 0.1-1.5 GB each |
| Audio sent to the home server for heavy inference (16 kHz mono is about 115 MB per hour of speech) | depends on use |

So **1-2 GB a month** if model pulls wait for Wi-Fi (as #213 asks), a few GB more per model
pull if not.

**Danish data-only plans**, no binding (as listed by
[mobilt-bredbaand.dk](https://mobilt-bredbaand.dk/billigste), 2026-11-18): Oister 10 GB
for 59 kr (3's network), Telmore 6 GB for 59 kr (TDC NET), CBB 7 GB for 59 kr and dukaTALE
40 GB for 79 kr (both TT-Netværket). Pick the network that covers where Jarvis goes.

**IoT plans** are too small for Jarvis: [1NCE](https://www.1nce.com/en-eu/1nce-connect/features/sim-cards/iot-sim-europe)
sells 500 MB for 10 years ([data volume](https://www.1nce.com/en-us/1nce-connect/features/500-mb-data-volume)),
one model pull. Sixfab's 4G kit comes with a SuperSIM and USD 25 of credit; a Danish plan is
cheaper per GB.

## Wi-Fi, cellular and Tailscale together
- **Route metric** decides which link carries traffic: lower wins. NetworkManager's
  defaults are 100 for Ethernet, 600 for Wi-Fi and 700 for a modem
  ([source](https://gitlab.freedesktop.org/NetworkManager/NetworkManager/-/blob/main/src/core/devices/nm-device.c)),
  so a modem through ModemManager is **a fallback out of the box**. Override per connection
  with `ipv4.route-metric` and `ipv6.route-metric`
  ([nmcli settings](https://networkmanager.dev/docs/api/latest/nm-settings-nmcli.html)).
- **Trap: a stick in network-adapter mode counts as Ethernet (100) and wins over Wi-Fi.**
  Set its metric to 700 by hand.
- **Cellular first** (Wi-Fi only as a fallback) is just a lower metric on the modem, for
  example 500. Worth it while the mesh Wi-Fi drops (#232), at the cost of data.
- **A Wi-Fi that is up but has no internet** keeps winning on metric alone. NetworkManager's
  connectivity check fixes that: a device without internet gets +20000 on its metric, so
  cellular takes over until Wi-Fi works again
  ([NetworkManager.conf](https://networkmanager.dev/docs/api/latest/NetworkManager.conf.html)).
  It needs a check URL set; the default interval is 300 s.
- **Metered**: NetworkManager guesses a modem connection is metered and exposes it
  (`connection.metered`, and a global `Metered` state)
  ([NMMetered](https://networkmanager.dev/docs/libnm/latest/libnm-nm-dbus-interface.html)).
  The deploy and `models pull` can read it to wait for Wi-Fi. Set it to `yes` by hand on a
  stick in network-adapter mode.
- **Tailscale** needs no open ports and works behind CGNAT, falling back to its DERP relays
  when a direct path fails ([Tailscale](https://tailscale.com/kb/1082/firewall-ports)).
  Its own addresses are in `100.64.0.0/10`, the range carriers use for CGNAT
  ([Tailscale](https://tailscale.com/kb/1015/100.x-addresses)): check the modem's address
  is outside it.
- **The network watchdog** (#207, #212) should keep watching only the Wi-Fi.

## Recommendation per use case
- **Cheapest working fallback: ZTE MF833U1** (EUR 39.50). All Danish LTE bands, no driver,
  plug in and it's a network adapter. Weak spots: fixed internal antennas right next to the
  Pi, no signal or SIM details on the Pi, a second NAT, and the metric and metered settings
  by hand. Fine for proving cellular works and for the desk; a poor fit inside the body.
- **Best handheld fit: Waveshare SIM7600G-H 4G HAT (B)** (EUR 89.50, in stock in Denmark).
  A 65 x 32 mm board that screws to the shell beside the Pi on a short micro-USB cable,
  IPEX sockets for two flex antennas on the shell's inside, all Danish bands, and a real
  modem: ModemManager brings it up as a fallback with the metered flag set. Cat 4 is ample.
  Order a right-angle micro-USB cable and two flex antennas with it.
- **Same idea, more DIY: Quectel EM05-G on the Waveshare USB to M.2 adapter.** Similar
  price, a heatsink case, but SMA sockets and an undocumented case size.
- **5G option: Quectel RM520N-GL on the Waveshare USB to M.2 adapter**, powered from the
  battery board's 5V, with four flex antennas. SA and NSA, all Danish 5G bands, ModemManager
  support. It costs about EUR 250-300 all in (the cheap Lenovo-branded module may carry laptop
  firmware: ask the shop first), up to 6.7W, a heat path and four antennas.
  **Sparring note:** 5G buys bandwidth Jarvis doesn't use (its traffic is text, small audio
  and occasional pulls); LTE is the better trade in a battery handheld unless the home
  server's inference latency proves to need it.
- **Not recommended:**
  - Anything that stacks on the 40-pin header: Waveshare SIM7600 4G HAT, Sixfab 4G/LTE kit,
    Waveshare RM520N-GL and SIM8262E-M2 5G HATs. The AI HAT+ 2 is there.
  - Waveshare RM520N-GL 5G HAT+: needs the PCIe connector, which the AI HAT+ 2 owns.
  - Huawei E3372h-320: works like the ZTE but rated to +40 C, and shops now often ship the
    E3372-325, which Pi OS can't drive without extra packages.
  - Waveshare SIM7600G-H 4G Dongle and Sixfab 5G kit: fine modems, but their cases and
    external antennas fight the enclosure.
  - IoT plans: too little data.

## Trade-offs in short
| You gain | You give up |
|---|---|
| Stick: cheapest, no setup | antennas fixed next to the Pi, no modem details, manual metric |
| Board + flex antennas: fits the shell, real modem | a cable, antennas to place, a little more money |
| LTE: about 3W peak, two antennas | top speed (irrelevant for Jarvis) |
| 5G: speed, SA | up to 6.7W, heat, four antennas, its own power feed, price |
| Cellular first | data on the plan |

## Check before buying and on the Pi
- The board's outline against the enclosure sketch, and where the two antennas go.
- Coverage at home and where Jarvis travels on [tjekditnet.dk](https://tjekditnet.dk), and
  pick the plan's network from that.
- On the Pi once bought: `mmcli -L` sees the modem, `mmcli -m 0` shows registration and
  signal, `nmcli` brings up the connection with metric 700 and metered; current with a
  USB-C meter while uploading, with the SSD busy, and `vcgencmd get_throttled`; the SSD
  stays connected; `tailscale netcheck` and a deploy over cellular only; the modem's
  address is outside `100.64.0.0/10`; Wi-Fi without internet fails over to cellular; the
  modem's temperature in the closed body.
